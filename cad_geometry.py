"""Layer-scoped CAD geometry in WCS, with original instance paths and explicit limits."""
from collections import Counter,defaultdict
from hashlib import sha256
import math
from pathlib import Path

import ezdxf
from ezdxf.math import Matrix44,OCS,Vec3
from ezdxf.colors import aci2rgb
from ezdxf.xclip import XClip

from retrieval_common import fingerprint

VERSION='m5-wcs-v1'
MAX_TOP=50_000;MAX_EXPANDED=150_000;MAX_SEGMENTS=50_000;MAX_DEPTH=8
UNITS={0:('未声明','UNKNOWN',None),1:('英寸','in',.0254),2:('英尺','ft',.3048),
       4:('毫米','mm',.001),5:('厘米','cm',.01),6:('米','m',1.)}
GEOMETRY={'LINE','ARC','LWPOLYLINE','POLYLINE'}
TEXT={'TEXT','MTEXT','ATTRIB'}

class CadError(ValueError):pass
def finite(value):
    value=float(value)
    if not math.isfinite(value):raise ValueError('非有限数值')
    return value
def xyz(value):return [finite(v) for v in value]
def load(path):
    try:return ezdxf.readfile(path)
    except (OSError,ezdxf.DXFError,UnicodeError,ValueError,IndexError) as error:raise CadError('DXF无法读取；请核对文件，或用CAD另存为DXF。') from error
def unit_record(doc):
    try:code=int(doc.header.get('$INSUNITS',0))
    except (TypeError,ValueError):code=0
    name,symbol,factor=UNITS.get(code,('未支持的单位','UNKNOWN',None))
    return {'insunits':code,'name':name,'symbol':symbol,'meters_per_drawing_unit':factor,
            'basis':'$INSUNITS文件声明' if factor else '文件未提供受支持的长度单位','user_confirmed':False}

def walk(doc):
    """No virtual handle substitution. Child definitions keep their real source handles."""
    expanded=0;top=0
    def visit(entity,matrix,path,parent_layer='0',parent_color=7,parent_visible=True,stack=(),depth=0,parent_rgb=None):
        nonlocal expanded
        expanded+=1
        if expanded>MAX_EXPANDED:raise CadError('块展开对象超过150000个；请导出局部图纸。')
        kind=entity.dxftype();layer=str(entity.dxf.get('layer','0'))
        if layer=='0' and len(path)>2:layer=parent_layer
        try:layer_obj=doc.layers.get(layer);layer_color=abs(int(layer_obj.dxf.color));visible=not(layer_obj.is_off() or layer_obj.is_frozen())
        except Exception:layer_color=7;visible=True
        visible=visible and parent_visible and not bool(entity.dxf.get('invisible',0))
        color=int(entity.dxf.get('color',256));effective=parent_color if color==0 else layer_color if color==256 else abs(color)
        rgb=entity.dxf.get('true_color',None)
        if rgb is None and color==0:rgb=parent_rgb
        if rgb is None and color==256:
            try:rgb=layer_obj.dxf.get('true_color',None)
            except UnboundLocalError:pass
        if rgb is None:
            try:rgb_tuple=aci2rgb(effective);rgb=(rgb_tuple[0]<<16)+(rgb_tuple[1]<<8)+rgb_tuple[2]
            except (ValueError,IndexError):rgb=0xffffff
        item={'entity':entity,'matrix':matrix,'path':path,'layer':layer,'visible':visible,
              'color_aci':color,'color_hex':'#'+format(int(rgb)&0xffffff,'06x'),'blocked_reason':None}
        block=None;child_matrix=None
        if kind=='INSERT':
            try:
                block=entity.block();name=str(entity.dxf.name)
                if depth>=MAX_DEPTH:item['blocked_reason']='块嵌套超过8层'
                elif name.casefold() in stack:item['blocked_reason']='块引用存在循环'
                elif block is None:item['blocked_reason']='块定义缺失'
                elif int(block.block.dxf.get('flags',0))&12:item['blocked_reason']='外部参照未展开，不读取外部文件'
                elif entity.mcount>1:item['blocked_reason']='阵列块MINSERT尚不支持，请在副本中分解后使用'
                elif XClip(entity).has_clipping_path and XClip(entity).is_clipping_enabled:item['blocked_reason']='带XCLIP裁剪的块尚不支持'
                else:child_matrix=entity.matrix44()@matrix
            except (ValueError,TypeError,AttributeError,ezdxf.DXFError,ZeroDivisionError):item['blocked_reason']='块变换或定义无效'
        yield item
        if kind=='INSERT' and not item['blocked_reason']:
            # ATTRIB insertion is already in the owning layout coordinates.
            for i,attr in enumerate(entity.attribs):
                handle=attr.dxf.get('handle')
                yield from visit(attr,matrix,path+['ATTRIB',str(handle) if handle else 'index:'+str(i)],layer,effective,visible,stack,depth,rgb)
            for i,child in enumerate(block):
                if child.dxftype()=='ATTDEF':continue
                handle=child.dxf.get('handle')
                yield from visit(child,child_matrix,path+[str(handle) if handle else 'index:'+str(i)],layer,effective,visible,
                                 stack+(str(entity.dxf.name).casefold(),),depth+1,rgb)
    for index,entity in enumerate(doc.modelspace()):
        top+=1
        if top>MAX_TOP:raise CadError('模型空间超过50000个对象；请导出局部图纸。')
        handle=entity.dxf.get('handle')
        yield from visit(entity,Matrix44(),['MODELSPACE',str(handle) if handle else 'index:'+str(index)])

def text_angle(item):
    entity=item['entity']
    angle=entity.get_rotation() if entity.dxftype()=='MTEXT' else entity.dxf.get('rotation',0)
    direction=Vec3.from_deg_angle(angle)
    if entity.dxftype()!='MTEXT':
        direction=entity.ocs().to_wcs(direction)
    direction=item['matrix'].transform_direction(direction)
    return finite(math.degrees(math.atan2(direction.y,direction.x)))


def text_record(item):
    entity=item['entity'];kind=entity.dxftype();raw=entity.plain_text()
    insert=Vec3(entity.dxf.insert)
    if kind!='MTEXT':insert=entity.ocs().to_wcs(insert)
    height=entity.dxf.get('char_height' if kind=='MTEXT' else 'height',1.)
    scale=max(item['matrix'].transform_direction(Vec3(1,0,0)).magnitude,item['matrix'].transform_direction(Vec3(0,1,0)).magnitude)
    return {'source_path':item['path'],'handle':entity.dxf.get('handle'),'type':kind,'layer':item['layer'],
            'visible':item['visible'],'text':raw[:2000],'text_truncated':len(raw)>2000,
            'insert_wcs':xyz(item['matrix'].transform(insert)),'height_raw':finite(height*scale),'text_angle_deg':text_angle(item),
            **({'tag':str(entity.dxf.tag)} if kind=='ATTRIB' else {})}

def has_paper_drawing(doc):
    return any(e.dxftype()!='VIEWPORT' for layout in doc.layouts if not layout.is_modelspace for e in layout)

def inventory(path):
    doc=load(path);layers={};types=Counter(e.dxftype() for e in doc.modelspace());texts=[];problems=[];count=0
    native=defaultdict(Counter)
    for e in doc.modelspace():native[str(e.dxf.get('layer','0'))][e.dxftype()]+=1
    for item in walk(doc):
        e=item['entity'];kind=e.dxftype();count+=1
        row=layers.setdefault(item['layer'],{'name':item['layer'],'types':Counter(),'visible_objects':0,'hidden_objects':0,'polyline_vertices':0,'blocked_objects':0})
        row['types'][kind]+=1;row['visible_objects' if item['visible'] else 'hidden_objects']+=1
        if kind=='LWPOLYLINE':row['polyline_vertices']+=len(e)
        if kind=='POLYLINE':row['polyline_vertices']+=len(e.vertices)
        if item['blocked_reason']:
            row['blocked_objects']+=1;problems.append({'path':item['path'],'reason':item['blocked_reason']})
        if kind in TEXT:
            try:texts.append(text_record(item))
            except (ValueError,AttributeError,ezdxf.DXFError):problems.append({'path':item['path'],'reason':'文字位置或内容无法读取'})
    result=[]
    for layer in layers.values():
        layer['types']=dict(layer['types']);t=layer['types'];direct=native[layer['name']];layer['modelspace_types']=dict(direct)
        layer['candidate_score']=10*min(50,direct.get('ARC',0))+min(50,direct.get('LWPOLYLINE',0)+direct.get('POLYLINE',0)+direct.get('LINE',0))
        layer['candidate_reason']='原生ARC '+str(direct.get('ARC',0))+'个；展开后ARC '+str(t.get('ARC',0))+'个、多段线 '+str(t.get('LWPOLYLINE',0)+t.get('POLYLINE',0))+'个。数量仅供选择，不能确认道路用途'
        result.append(layer)
    result.sort(key=lambda v:(-v['candidate_score'],v['name']))
    return {'parser_version':VERSION,'ezdxf_version':ezdxf.__version__,'source':{'dxf_sha256':sha256(Path(path).read_bytes()).hexdigest(),
            'dxf_version':doc.dxfversion,'bytes':Path(path).stat().st_size},'units':unit_record(doc),
            'paper_only':not types and has_paper_drawing(doc),
            'modelspace_total':sum(types.values()),'modelspace_types':dict(types),'expanded_objects':count,
            'layers':result,'texts':texts,'issues':problems,'role_state':'UNCONFIRMED'}

def segment_line(start,end,matrix):
    a=xyz(matrix.transform(Vec3(start)));b=xyz(matrix.transform(Vec3(end)));length=finite(math.dist(a,b))
    if length<=0:raise ValueError('零长度线段')
    return {'type':'LINE','start_wcs':a,'end_wcs':b,'length_raw':length,'radius_raw':None,
            'preview_points':[a[:2],b[:2]],'horizontal':abs(a[2]-b[2])<=1e-8*max(1.,length)}

def segment_arc(center,radius,start,sweep,ocs,matrix):
    radius=finite(radius);sweep=finite(sweep)
    if radius<=0 or not 0<abs(sweep)<2*math.pi:raise ValueError('圆弧半径/扫角无效，整圆和零角圆弧不作路线段')
    c=matrix.transform(ocs.to_wcs(Vec3(center)))
    a=matrix.transform_direction(ocs.to_wcs(Vec3(1,0,0)));b=matrix.transform_direction(ocs.to_wcs(Vec3(0,1,0)))
    an,bn=a.magnitude,b.magnitude
    if an<=0 or bn<=0 or abs(an-bn)>1e-9*max(an,bn) or abs(a.dot(b))>1e-9*an*bn:
        raise ValueError('非均匀变换使圆弧不再是圆，未输出半径')
    def at(angle):return xyz(c+a*(radius*math.cos(angle))+b*(radius*math.sin(angle)))
    points=[at(start+sweep*i/64) for i in range(65)];r=finite(radius*an)
    horizontal=abs(a.z)<=1e-9*an and abs(b.z)<=1e-9*bn
    return {'type':'ARC','center_wcs':xyz(c),'normal_wcs':xyz(a.cross(b).normalize()),'radius_raw':r,
            'source_radius':radius,'start_wcs':points[0],'end_wcs':points[-1],
            'length_raw':finite(r*abs(sweep)),'sweep_rad':sweep,
            'sweep_xy_rad':sweep*(1 if a.cross(b).z>0 else -1) if horizontal else None,
            'preview_points':[p[:2] for p in points],'horizontal':horizontal}

def primitives(entity,matrix):
    kind=entity.dxftype()
    if kind=='LINE':yield 0,segment_line(entity.dxf.start,entity.dxf.end,matrix);return
    if kind=='ARC':
        start=math.radians(finite(entity.dxf.start_angle));sweep=math.radians((finite(entity.dxf.end_angle)-finite(entity.dxf.start_angle))%360)
        yield 0,segment_arc(entity.dxf.center,entity.dxf.radius,start,sweep,entity.ocs(),matrix);return
    if kind not in ('LWPOLYLINE','POLYLINE'):return
    if kind=='POLYLINE' and not entity.is_2d_polyline:raise ValueError('三维、网格或多面POLYLINE未作为平面路线读取')
    if kind=='LWPOLYLINE':vertices=[(finite(x),finite(y),finite(b)) for x,y,b in entity.get_points('xyb')];z=finite(entity.dxf.elevation);closed=entity.closed
    else:
        vertices=[(finite(v.dxf.location.x),finite(v.dxf.location.y),finite(v.dxf.get('bulge',0))) for v in entity.vertices]
        z=finite(entity.dxf.elevation.z);closed=entity.is_closed
        if z==0:
            heights=[finite(v.dxf.location.z) for v in entity.vertices]
            if heights and max(heights)-min(heights)>1e-9:raise ValueError('二维POLYLINE的顶点高程不一致，未压平成路线')
            if heights:z=heights[0]
    if len(vertices)<2:raise ValueError('多段线顶点不足')
    if len(vertices)>MAX_SEGMENTS:raise CadError('所选图层的多段线过长，请导出局部路线。')
    pairs=list(zip(vertices,vertices[1:]+vertices[:1])) if closed else list(zip(vertices,vertices[1:]))
    ocs=entity.ocs()
    for index,(p,q) in enumerate(pairs):
        x,y,bulge=p;dx=q[0]-x;dy=q[1]-y
        if bulge==0:
            yield index,segment_line(ocs.to_wcs(Vec3(x,y,z)),ocs.to_wcs(Vec3(q[0],q[1],z)),matrix)
        else:
            chord=math.hypot(dx,dy)
            if chord<=0:raise ValueError('bulge圆弧的弦长为零')
            offset=chord*(1-bulge*bulge)/(4*bulge)
            center=((x+q[0])/2-dy/chord*offset,(y+q[1])/2+dx/chord*offset,z)
            radius=chord*(1+bulge*bulge)/(4*abs(bulge));start=math.atan2(y-center[1],x-center[0]);sweep=4*math.atan(bulge)
            arc=segment_arc(center,radius,start,sweep,ocs,matrix);arc['bulge']=bulge
            yield index,arc

def extract(path,layers,include_hidden=False):
    doc=load(path);digest=sha256(Path(path).read_bytes()).hexdigest();wanted=set(layers);objects=[];segments=[];issues=[];texts=[]
    if not wanted or len(wanted)>20:raise CadError('请选择1～20个图层。')
    for item in walk(doc):
        if item['layer'] not in wanted:continue
        entity=item['entity'];kind=entity.dxftype();identity='obj-'+fingerprint({'source':digest,'path':item['path']})[:24]
        record={'object_id':identity,'source_path':item['path'],'handle':entity.dxf.get('handle'),'type':kind,
            'layer':item['layer'],'visible':item['visible'],'color_aci':item['color_aci'],'color_hex':item['color_hex'],
            'segment_ids':[],'issues':[],'state':'READ','block_instance_path':item['path'][:-1],
            'transform_matrix':[finite(v) for v in item['matrix']],'raw':{}}
        try:
            if kind=='ARC':record['raw']={'radius':finite(entity.dxf.radius),'center_ocs':xyz(entity.dxf.center),
                'start_angle_deg':finite(entity.dxf.start_angle),'end_angle_deg':finite(entity.dxf.end_angle),'extrusion':xyz(entity.dxf.extrusion)}
            elif kind=='LINE':record['raw']={'start':xyz(entity.dxf.start),'end':xyz(entity.dxf.end)}
            elif kind in ('LWPOLYLINE','POLYLINE'):record['raw']={'vertices':len(entity) if kind=='LWPOLYLINE' else len(entity.vertices),
                'closed':bool(entity.closed if kind=='LWPOLYLINE' else entity.is_closed),'extrusion':xyz(entity.dxf.extrusion)}
        except (ValueError,TypeError,AttributeError):record['issues'].append('部分源属性无效')
        if item['blocked_reason']:record['issues'].append(item['blocked_reason'])
        elif not item['visible'] and not include_hidden:record.update(state='HIDDEN_EXCLUDED');record['issues'].append('隐藏或关闭/冻结图层对象未加入路线几何')
        elif kind in TEXT:
            try:texts.append(text_record(item))
            except (ValueError,AttributeError,ezdxf.DXFError):record['issues'].append('文字属性无法读取')
        elif kind in GEOMETRY:
            current=[]
            try:
                for index,geometry in primitives(entity,item['matrix']):
                    if len(segments)+len(current)>=MAX_SEGMENTS:raise CadError('所选图层展开超过50000个子段，请缩小到路线图层。')
                    sid='seg-'+fingerprint({'source':digest,'path':item['path'],'part':index})[:24]
                    current.append(geometry|{'segment_id':sid,'object_id':identity,'source_path':item['path']+['segment:'+str(index)],
                        'handle':record['handle'],'source_type':kind,'layer':item['layer'],'part':index,'color_hex':item['color_hex'],
                        'state':'READ' if geometry['horizontal'] else 'NON_HORIZONTAL','role_state':'UNCONFIRMED'})
                # A partly invalid polyline contributes no seemingly complete subset.
                segments.extend(current);record['segment_ids']=[s['segment_id'] for s in current]
                if any(not s['horizontal'] for s in current):record['issues'].append('几何不在水平面内，保留WCS属性，不自动投影为平面路线')
            except CadError:raise
            except (ValueError,ZeroDivisionError,OverflowError,AttributeError,ezdxf.DXFError) as error:record['issues'].append(str(error)[:500])
        elif kind!='INSERT':record['issues'].append('未支持的几何或代理对象：'+kind)
        if record['issues'] and record['state']!='HIDDEN_EXCLUDED':record['state']='NEEDS_REVIEW'
        if record['issues']:issues.append({'object_id':identity,'source_path':record['source_path'],'type':kind,'reasons':record['issues']})
        objects.append(record)
    if not objects:raise CadError('所选图层没有可读取对象。')
    return {'parser_version':VERSION,'ezdxf_version':ezdxf.__version__,'dxf_sha256':digest,'layers':list(layers),'include_hidden':include_hidden,
        'units':unit_record(doc),'objects':objects,'segments':segments,'texts':texts,'issues':issues,
        'summary':{'objects':len(objects),'segments':len(segments),'arcs':sum(s['type']=='ARC' for s in segments),
            'lines':sum(s['type']=='LINE' for s in segments),'horizontal_segments':sum(s['horizontal'] for s in segments),
            'review_objects':len(issues)},
        'notice':'WCS几何属性与原对象路径；采样只用于预览，长度/半径使用解析几何。完整平曲线与竖曲线参数未由本图臆造。'}
