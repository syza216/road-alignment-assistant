"""Local, evidence-based annotation readers. No case names, handles or fixed coordinates.

Drawing coordinates locate annotations only. Engineering values come from labels,
attribute groups and dimension overrides, never from the plotting scale.
"""
from collections import defaultdict, Counter
import math
import re
import unicodedata
from ezdxf.math import Vec3

from cad_geometry import load, walk, text_angle
from section_rules import normal_sections
from profile_layout import COMBINED, GRADE_HEADER, GRADE_VALUE, LENGTH_HEADER, declared_pairs, headings, localize, table_values
from design_schema import normalize_design

VERSION = 'drawing-semantics-4'
NUM = r'[+-]?\d+(?:\.\d+)?'
STATION = re.compile(r'(?P<route>[A-Z0-9]*?)K(?P<km>\d+)\+(?P<m>\d+(?:\.\d+)?)', re.I)


def clean(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).replace('−', '-').replace('～', '~')


def station(text):
    m = STATION.fullmatch(re.sub(r'^(?:桩号|里程|station)[=:]?', '', clean(text), flags=re.I))
    return (m['route'].upper(), int(m['km'])*1000+float(m['m'])) if m else None


def pos(t): return t.get('table_xy', t['insert_wcs'][:2])
def height(t): return max(t['height_raw'], 1e-8)
def evidence(t):
    return {k: t[k] for k in ('text', 'source_path', 'layer', 'insert_wcs')}


def classify(inv):
    strings = [clean(t.get('tag',''))+' '+clean(t['text']) for t in inv['texts'] if t['visible']]
    joined = '\n'.join(strings)
    if re.search('|'.join(FIELDS[k] for k in ('left_width','right_width','cut_area','fill_area')), joined, re.I):
        return 'SECTIONS'
    if re.search(r'坡度.*坡长|纵断面|竖曲线|纵坡|grade.*length', joined, re.I): return 'PROFILE'
    if (any(GRADE_HEADER.fullmatch(v.strip()) for v in strings) and any(LENGTH_HEADER.fullmatch(v.strip()) for v in strings)) or any(GRADE_VALUE.match(v.strip()) for v in strings):
        return 'PROFILE'
    if re.search(r'标准横断面|横断面|行车道|硬路肩|(?:typical|standard|road)cross[-‐]?section', joined, re.I): return 'STANDARD'
    return 'UNKNOWN'


def check(kind, label, actual, expected, tolerance, refs):
    ok = abs(actual-expected) <= tolerance
    return {'kind':kind, 'label':label, 'actual':round(actual, 6),
            'expected':round(expected, 6), 'tolerance':tolerance,
            'status':'PASS' if ok else 'FAIL', 'evidence':refs}


def profile(texts, unit):
    """Find labelled grade/length bands, including split-sheet total annotations."""
    length_tolerance = .03 / {'m':1.,'cm':.01,'mm':.001}[unit]
    texts = localize(texts, clean)
    if texts is None:
        return {'grades': [], 'vertical_curves': [], 'checks': [], 'issues': ['同一张图有多种纵坡表头方向。请把各方向的图幅分开读取，以便对应坡度与坡长。']}
    headers = headings(texts, clean, pos, height)
    portions = []; issues = []; checks = []; bands = []
    for band_id, header in enumerate(headers):
        x, y = pos(header); h = height(header)
        next_x = min([pos(t)[0] for t in headers if pos(t)[0]>x+h and abs(pos(t)[1]-y)<2*h] or [float('inf')])
        bands.append({'id':band_id,'x_min':x,'x_max':next_x,'y':y,'h':h})
        grades, lengths = table_values(header, texts, next_x, clean, pos, height)
        if not grades or not lengths:
            issues.append('坡度与坡长表头已找到，但数据行未能对应。请核对该图幅的两行标注。')
        used = set()
        for g in sorted(grades, key=lambda t:pos(t)[0]):
            candidates = sorted((t for t in lengths if tuple(t['source_path']) not in used), key=lambda t:abs(pos(t)[0]-pos(g)[0]))
            if not candidates or abs(pos(candidates[0])[0]-pos(g)[0])>12*h:
                issues.append('坡度 '+g['text']+' 未找到对应坡长。'); continue
            length = candidates[0]
            distance = abs(pos(length)[0]-pos(g)[0])
            if (len(candidates)>1 and abs(pos(candidates[1])[0]-pos(g)[0])-distance < .25*h
                    or any(other is not g and abs(pos(length)[0]-pos(other)[0]) < distance+.25*h for other in grades)):
                issues.append('坡度 '+g['text']+' 对应多个可能的标注，未采用这组数据。')
                continue
            used.add(tuple(length['source_path']))
            nums = re.findall(NUM, clean(length['text'])); part = float(nums[0]); total = float(nums[-1])
            if not (0<part<=total and abs(float(clean(g['text']).rstrip('%')))<=100): continue
            portions.append({'grade_pct':float(clean(g['text']).rstrip('%')), 'part':part, 'length':total,
                             'split':len(nums)>1, 'x':pos(g)[0], 'y':y, 'h':h,
                             'evidence':[evidence(g),evidence(length),evidence(header)]+([evidence(header['length_heading'])] if 'length_heading' in header else []),'_bands':[band_id]})
    # Group page rows top-to-bottom, then left-to-right. Never depend on entity order.
    portions.sort(key=lambda p:(-round(p['y']/max(p['h']*4,1e-8)), p['x']))
    grades=[]
    for p in portions:
        if (grades and p['split'] and grades[-1]['split'] and p['grade_pct']==grades[-1]['grade_pct']
                and p['length']==grades[-1]['length'] and grades[-1]['part_sum']<p['length']-length_tolerance):
            grades[-1]['part_sum']+=p['part']; grades[-1]['evidence']+=p['evidence']; grades[-1]['xs'].append(p['x'])
            grades[-1]['_bands']=sorted(set(grades[-1]['_bands']+p['_bands']))
        else:
            grades.append({**p, 'part_sum':p['part'], 'xs':[p['x']]})
    for i,g in enumerate(grades):
        g['id']='G'+str(i+1)
        if g['split']:
            checks.append(check('ANNOTATION',g['id']+' 跨页坡长分段之和',g['part_sum'],g['length'],length_tolerance,g['evidence']))
    # Explicit labelled records support other exporters without the grade/length table layout.
    pairs,unpaired = declared_pairs(texts,clean,pos,height)
    if unpaired:
        issues.append(f'{unpaired} 个纵坡标注未能唯一对应坡长，请对照所在图幅。')
    if pairs and grades:
        issues.append('同图另有单独标注的坡段，可能与表格重复。本次采用表格坡段，请对照单独标注。')
    elif pairs:
        explicit=[]
        for t,percent,l,length in pairs:
            refs=[evidence(t)]
            if t is not l:
                refs.append(evidence(l))
            explicit.append({'id':'G'+str(len(grades)+len(explicit)+1),'grade_pct':percent,'length':length,
                             'xs':[pos(t)[0]],'x':pos(t)[0],'y':pos(t)[1],'h':height(t),'evidence':refs})
        # Explicit grade/length labels have no table heading. Keep each drawing
        # row separate so a stacked sheet cannot supply the neighbouring grades.
        explicit_bands=[]
        for g in explicit:
            nearby=[b for b in explicit_bands if abs(b['y']-g['y'])<=2*max(b['h'],g['h'])]
            if not nearby:
                nearby=[{'id':len(bands)+len(explicit_bands),'x_min':float('-inf'),'x_max':float('inf'),'y':g['y'],'h':g['h']}]
                explicit_bands+=nearby
            g['_bands']=[nearby[0]['id']]
        bands.extend(explicit_bands)
        grades.extend(explicit)
    curves=[]
    for t in texts:
        s=clean(t['text'])
        horizontal_words=r'平曲线|圆曲线|缓和曲线|horizontal'
        vertical_words=r'(?:凸形?|凹形?)?竖曲线|凸形?|凹形?|crest|sag|vertical'
        if re.search(horizontal_words,s,re.I):
            # R/T also occur in horizontal-curve labels. In a combined text
            # entity, use only the uniquely labelled vertical-curve segment.
            markers=list(re.finditer(horizontal_words+'|'+vertical_words,s,re.I))
            candidates=[]
            for i,marker in enumerate(markers):
                if not re.fullmatch(vertical_words,marker[0],re.I):continue
                part=s[marker.start():markers[i+1].start() if i+1<len(markers) else len(s)]
                if re.search(r'(?:R|半径)[=:\-]'+NUM,part,re.I):candidates.append(part)
            if len(candidates)!=1:
                if candidates:issues.append('同一标注含多条竖曲线，未自动拆分：'+t['text'])
                continue
            s=candidates[0]
        # Require R and T (or explicit vertical-curve wording); horizontal R/Ls is excluded.
        r=re.search(r'(?:R|半径)[=:\-]('+NUM+r')',s,re.I)
        tangent=re.search(r'(?:T|切线长)[=:\-]('+NUM+r')',s,re.I)
        explicit_length=re.search(r'(?:L|曲线长)[=:\-]('+NUM+r')',s,re.I)
        vertical_label=bool(re.search(r'竖曲线|凸|凹|crest|sag|vertical',s,re.I))
        if not r or float(r[1])<=0:continue
        if tangent:tv=float(tangent[1])
        elif vertical_label and explicit_length:tv=float(explicit_length[1])/2
        else:continue
        if tv<=0:continue
        radius=float(r[1]); x,y=pos(t)
        below=[b for b in bands if b['x_min']<=x<b['x_max'] and b['y']<=y+height(t)]
        nearest_y=max((b['y'] for b in below),default=None)
        local=[b for b in below if abs(b['y']-nearest_y)<=max(b['h'],height(t))] if below else []
        band_id=local[0]['id'] if len(local)==1 else None
        pairs=[]
        for a,b in zip(grades,grades[1:]):
            if band_id is None or band_id not in a['_bands'] or band_id not in b['_bands']:
                continue
            # A PVI annotation lies between the centres of its adjacent slope labels.
            left=max(a['xs']); right=min(b['xs']); pad=8*height(t)
            if left-pad<=x<=right+pad:
                pairs.append((abs(x-(left+right)/2),a,b))
        pairs.sort(key=lambda p:p[0]); shape=None; refs=[evidence(t)]; delta=None
        if '凸' in s or re.search('crest',s,re.I):shape='crest_radius'
        if '凹' in s or re.search('sag',s,re.I):shape='sag_radius'
        if pairs and (len(pairs)==1 or pairs[1][0]-pairs[0][0]>2*height(t)):
            _,a,b=pairs[0];delta=b['grade_pct']-a['grade_pct']
            inferred='sag_radius' if delta>0 else 'crest_radius' if delta<0 else None
            if shape and inferred!=shape:issues.append('竖曲线类型标注与相邻坡度变化矛盾：'+t['text']);shape=None
            else:shape=inferred
            refs+=a['evidence'][:2]+b['evidence'][:2]
        length=2*tv
        row={'id':'V'+str(len(curves)+1),'radius':radius,'tangent':tv,'length':length,'metric':shape,'evidence':refs}
        if tangent and explicit_length:
            row['annotated_length']=float(explicit_length[1])
            consistency=check('ANNOTATION',row['id']+' 竖曲线显式L与2T',row['annotated_length'],length,length_tolerance,[evidence(t)])
            checks.append(consistency)
            if consistency['status']=='FAIL':
                issues.append(row['id']+' 的显式L与2T不一致，本条竖曲线参数未送入规范比较，请对照原标注核实。')
        if delta is not None:
            checks.append(check('GEOMETRIC_IDENTITY',row['id']+' L=R×纵坡差（小坡度抛物线近似）',length,radius*abs(delta)/100,
                                max(length_tolerance,radius*.00011),refs))
        if shape is None:issues.append(row['id']+' 已提取R/T，但不能唯一确定凸形或凹形。')
        curves.append(row)
    for g in grades:
        g.pop('_bands',None)
    return {'grades':grades,'vertical_curves':curves,'checks':checks,'issues':issues}


FIELDS={
 'left_width':r'(?:左(?:侧)?路基宽(?:度)?|左幅宽(?:度)?|leftwidth)',
 'right_width':r'(?:右(?:侧)?路基宽(?:度)?|右幅宽(?:度)?|rightwidth)',
 'total_width':r'(?:路基总宽|路基宽度|总宽|totalwidth)',
 'design_elevation':r'(?:设计高程|设计标高|designelevation)',
 'ground_elevation':r'(?:地面高程|地面标高|groundelevation)',
 'cut_area':r'(?:挖方面积|挖方断面积|cutarea)',
 'fill_area':r'(?:填方面积|填方断面积|fillarea)',
 'fill_height':r'(?:填方高|填高|fillheight)',
 'cut_depth':r'(?:挖方深|挖深|cutdepth)',
 'left_crossfall':r'(?:左横坡|左侧横坡|leftcrossfall)',
 'right_crossfall':r'(?:右横坡|右侧横坡|rightcrossfall)',
}


def field_value(t):
    # Attributes may encode the name in TAG and only the number in TEXT.
    for s in [clean(t['text']),clean(t.get('tag',''))+'='+clean(t['text'])]:
        for key,pattern in FIELDS.items():
            m=re.fullmatch(pattern+r'(?:\([^)]*\))?[=:]?('+NUM+r')(m2|m²|cm|mm|m|%)?',s,re.I)
            if m:return key,float(m[1]),m[2]
    return None


def sections(texts, length_unit, targets, max_gap):
    groups=defaultdict(list); loose=[]; anchors=[]
    for t in texts:
        if t['type']=='ATTRIB' and 'ATTRIB' in t['source_path']:
            groups[tuple(t['source_path'][:t['source_path'].index('ATTRIB')])].append(t)
        else:loose.append(t)
    # Exploded copies and alternate CAD exporters: cluster by nearby station label.
    for t in loose:
        if station(t['text']):anchors.append(t)
    for t in loose:
        if not field_value(t):continue
        near=sorted(anchors,key=lambda a:math.dist(pos(a),pos(t)))
        if near and math.dist(pos(near[0]),pos(t))<=35*max(height(t),height(near[0])):
            if len(near)>1 and math.dist(pos(near[1]),pos(t))<1.15*math.dist(pos(near[0]),pos(t)):continue
            key=tuple(near[0]['source_path']);groups[key].append(t)
            if near[0] not in groups[key]:groups[key].append(near[0])
    factor={'m':1.,'cm':.01,'mm':.001}[length_unit]; rows=[]; issues=[]; checks=[]
    for group in groups.values():
        ss=[(t,station(t['text'])) for t in group if station(t['text'])]
        if len(ss)!=1:continue
        st,(route,chainage)=ss[0]; values={}; refs=[evidence(st)];conflicts=[]
        for t in group:
            fv=field_value(t)
            if not fv:continue
            key,value,explicit=fv
            f={'m':1.,'cm':.01,'mm':.001,'m2':1.,'m²':1.}.get(explicit,factor)
            if key.endswith('area'):f=1. if explicit in ('m2','m²') else factor**2
            if key.endswith('crossfall'):f=1.
            value*=f
            if key in values and abs(values[key]-value)>1e-8:conflicts.append(key)
            values[key]=value;refs.append(evidence(t))
        if not values:continue
        for key in conflicts:values.pop(key,None);issues.append(st['text']+' 的 '+key+' 有冲突标注，未采用。')
        row={'station':st['text'],'route':route,'chainage':chainage,'values':values,'evidence':refs}
        if 'left_width' in values and 'right_width' in values:
            summed=values['left_width']+values['right_width'];row['width_sum']=summed
            checks.append({'kind':'DATA_VALIDITY','label':st['text']+' 左右路基宽为正',
                'actual':min(values['left_width'],values['right_width']),'expected':'>0',
                'status':'PASS' if min(values['left_width'],values['right_width'])>0 else 'FAIL','evidence':refs})
            if 'total_width' in values:checks.append(check('ANNOTATION',st['text']+' 左右宽度之和',summed,values['total_width'],.02,refs))
            if targets.get('width') is not None:checks.append(check('PROJECT_TARGET',st['text']+' 路基总宽',summed,targets['width'],.02,refs))
        for side in ('left','right'):
            key=side+'_crossfall'
            if key in values and targets.get('crossfall') is not None:
                checks.append(check('PROJECT_TARGET',st['text']+' '+('左' if side=='left' else '右')+'横坡',abs(values[key]),targets['crossfall'],.05,refs))
        for key,value in values.items():
            if key.endswith(('width','area','height','depth')) and value<0:
                checks.append({'kind':'DATA_VALIDITY','label':st['text']+' '+key+' 非负检查','actual':value,'expected':'>=0','status':'FAIL','evidence':refs})
        if all(k in values for k in ('design_elevation','ground_elevation')):
            signed=values.get('fill_height',0)-values.get('cut_depth',0)
            if 'fill_height' in values or 'cut_depth' in values:
                checks.append(check('ANNOTATION',st['text']+' 高程差与填挖高度',values['design_elevation']-values['ground_elevation'],signed,.03,refs))
        rows.append(row)
    rows.sort(key=lambda r:(r['route'],r['chainage']))
    # Side-slope labels are useful evidence, but do not imply soil type or side.
    slope_labels=[]
    for t in texts:
        s=clean(t['text']);ratio=re.fullmatch(r'1:('+NUM+r')',s)
        if not ratio or float(ratio[1])<=0 or not rows:continue
        ordered=sorted(rows,key=lambda r:math.dist(r['evidence'][0]['insert_wcs'][:2],pos(t)))
        distance=lambda r:math.dist(r['evidence'][0]['insert_wcs'][:2],pos(t))
        if distance(ordered[0])>40*height(t):continue
        if len(ordered)>1 and distance(ordered[1])<=1.2*distance(ordered[0]):continue
        slope_labels.append({'station':ordered[0]['station'],'ratio':float(ratio[1]),'evidence':[evidence(t)],
                             'association':'按唯一近邻桩号关联，未判定左右侧或土质'})
    counts=Counter((r['route'],r['chainage']) for r in rows)
    duplicates={key for key,n in counts.items() if n>1}
    if duplicates:issues.append('存在重复桩号；相关区间不计入土方估算，请区分路线或重复图幅。')
    intervals=[]; skipped=[]
    for a,b in zip(rows,rows[1:]):
        gap=b['chainage']-a['chainage']
        if a['route']!=b['route']:continue
        if gap<=0 or gap>max_gap or (a['route'],a['chainage']) in duplicates or (b['route'],b['chainage']) in duplicates:
            skipped.append({'from':a['station'],'to':b['station'],'reason':'重复桩号、非递增或间隔超过设置上限'});continue
        volumes={}
        for k in ('cut_area','fill_area'):
            if k in a['values'] and k in b['values'] and min(a['values'][k],b['values'][k])>=0:
                volumes[k.replace('area','volume')]=(a['values'][k]+b['values'][k])/2*gap
        if volumes:intervals.append({'from':a['station'],'to':b['station'],'length_m':gap,**volumes})
    return {'sections':rows,'side_slopes':slope_labels,'checks':checks,'issues':issues,'earthwork':{'method':'相邻断面平均面积法；仅对已标注面积估算，未重算图形面积、扣除构造物或处理断链。',
            'intervals':intervals,'skipped':skipped,'cut_m3':sum(x.get('cut_volume',0) for x in intervals),
            'fill_m3':sum(x.get('fill_volume',0) for x in intervals),'max_gap_m':max_gap}}


WIDTH_NAMES = {'sealwidth':'铺装宽度','carriagewaywidth':'行车道宽度','lanewidth':'车道宽度',
               'shoulder':'路肩','shoulderwidth':'路肩宽度','verge':'路侧带','vergewidth':'路侧带宽度',
               **{name:name for name in ('路基宽度','行车道宽度','车道宽度','路肩宽度','硬路肩','土路肩','中央分隔带宽度')}}

def named_width(override):
    # DXF uses backslash-X to place a qualifier below the dimension line.
    text=clean(re.sub(r'\\[XP]', ' ', override, flags=re.I)).lower().strip(':=')
    for label,name in WIDTH_NAMES.items():
        if text.endswith(label):raw=text[:-len(label)]
        elif text.startswith(label):raw=text[len(label):]
        else:continue
        m=re.fullmatch('('+NUM+r')(mm|cm|m)?',raw.strip(':='))
        if m:return float(m[1]),name,m[2]
    return None

def standard(path,texts,unit,targets):
    """Use DIMENSION text override/linear factor, not its raw plotted length."""
    rows=[];checks=[];issues=[];dimensions=[]
    notes=[t for t in texts if re.search(r'(?:以|为)(cm|mm|m|厘米|毫米|米)(?:为)?单位',clean(t['text']))]
    units=[]
    for t in notes:
        u=re.search(r'(?:以|为)(cm|mm|m|厘米|毫米|米)(?:为)?单位',clean(t['text']))[1]
        units.append({'厘米':'cm','毫米':'mm','米':'m'}.get(u,u))
    actual=units[0] if units and len(set(units))==1 else unit
    if len(set(units))>1:issues.append('图中有多种尺寸单位说明，未统一推定；使用界面选择的标注单位。')
    factor={'m':1.,'cm':.01,'mm':.001}[actual]
    labels=[t for t in texts if clean(t['text']) in ('行车道','车道','硬路肩','土路肩','路基','中央分隔带','边沟')]
    for t in texts:
        value=clean(t['text'])
        m=re.fullmatch('('+NUM+r')%',value)
        role=None
        limits=re.fullmatch('('+NUM+r')%MIN(?:IMUM)?[,/~-]?('+NUM+r')%MAX(?:IMUM)?CROSSFALL',value,re.I)
        if limits and 0<=float(limits[1])<=float(limits[2])<=100:
            for index,label in [(1,'横坡下限'),(2,'横坡上限')]:
                rows.append({'kind':'CROSSFALL_LIMIT','label':label,'value':float(limits[index]),'unit':'%','evidence':[evidence(t)]})
            continue
        if not m:
            m=re.fullmatch(r'(?:REFERTOCROSSSECTIONSFOR)?(?:路面横坡|横坡|CROSSFALL)[,:，]?(?:NOMINAL|名义)?('+NUM+r')%',value,re.I)
            if m:
                role='名义横坡（设计说明）' if re.search('nominal|名义',value,re.I) else '横坡标注（部位见原文）'
            else:
                m=re.fullmatch('('+NUM+r')%FALL',value,re.I)
                if m:role='坡度标注（部位见原图）'
        if not m:continue
        near=sorted(labels,key=lambda p:math.dist(pos(p),pos(t)))
        label=role or (near[0]['text'] if near and math.dist(pos(near[0]),pos(t))<12*height(t) else '未关联部位')
        row={'kind':'SLOPE_NOTE' if role=='坡度标注（部位见原图）' else 'CROSSFALL','label':label,'value':float(m[1]),'unit':'%','evidence':[evidence(t)]}
        if not role and label!='未关联部位':row['evidence'].append(evidence(near[0]))
        rows.append(row)
        if targets.get('crossfall') is not None and label in ('行车道','车道'):
            checks.append(check('PROJECT_TARGET',label+'横坡',abs(float(m[1])),targets['crossfall'],.05,row['evidence']))
    for item in walk(load(path)):
        e=item['entity']
        if not item['visible'] or e.dxftype()!='DIMENSION' or (e.dxf.dimtype&15) not in (0,1):continue
        override=e.dxf.get('text','').strip();value=None;method='尺寸实体×DIMLFAC'
        label='尺寸标注';dimension_factor=factor
        if override and override!='<>':
            m=re.fullmatch(NUM,clean(override))
            if m:value=float(m[0])
            else:
                named=named_width(override)
                if not named:continue
                value,label,unit_tag=named
                if unit_tag:dimension_factor={'mm':.001,'cm':.01,'m':1.}[unit_tag]
            method='尺寸文字覆盖值'
        else:
            try:value=float(e.get_measurement())*float(e.override().get('dimlfac',1.))
            except (ValueError,TypeError,AttributeError):continue
        if not math.isfinite(value) or value<=0:continue
        p=list(item['matrix'].transform(e.dxf.defpoint))
        # A dimension can span several lanes/shoulders. Nearest text is not its role.
        refs=[{'text':override or str(value),'source_path':item['path'],'layer':item['layer'],'insert_wcs':list(p),'method':method}]
        row={'kind':'DIMENSION','label':label,'value':value*dimension_factor,'unit':'m','evidence':refs}
        rows.append(row)
        if e.dxf.hasattr('defpoint2') and e.dxf.hasattr('defpoint3'):
            a,b=[item['matrix'].transform(e.dxf.get(k)) for k in ('defpoint2','defpoint3')]
            direction = (item['matrix'].transform_direction(Vec3.from_deg_angle(e.dxf.get('angle', 0)))
                         if (e.dxf.dimtype & 15) == 0 else b-a)
            if abs(a.x-b.x)>0 and abs(direction.y)<=.02*abs(direction.x):
                q=item['matrix'].transform(e.dxf.get('text_midpoint', e.dxf.defpoint))
                dimensions.append(row|{'span':sorted((a.x,b.x)), 'row_y':q.y})
    normal=normal_sections(texts,dimensions,clean,evidence,actual) if len(set(units))<=1 else []
    return {'standard_parameters':rows,'checks':checks,'issues':issues,'dimension_unit':actual,
            'unit_evidence':[evidence(t) for t in notes], 'normal_sections':normal}


def analyze(path,inv,filename,source_sha,kind='AUTO',annotation_unit='m',targets=None,max_gap=100.):
    detected=classify(inv);kind=detected if kind=='AUTO' else kind
    texts=[t for t in inv['texts'] if t['visible'] and not t.get('text_truncated')]
    result={'version':VERSION,'kind':kind,'detected':detected,'filename':filename,'source_sha256':source_sha,
            'dxf_sha256':inv['source']['dxf_sha256'],'annotation_unit':annotation_unit,'cloud_calls':0,
            'checks':[],'issues':[],'measurements':[]}
    targets=targets or {}
    if kind=='PROFILE':
        # Previous inventories did not store text direction. Read it from the verified
        # DXF when reinterpreting. Historic saved results retain their original paths.
        old_headers={tuple(t['source_path']) for t in texts if 'text_angle_deg' not in t and
                     (COMBINED.fullmatch(clean(t['text'])) or GRADE_HEADER.fullmatch(clean(t['text'])) or GRADE_VALUE.match(clean(t['text'])))}
        if old_headers and path:
            angles={tuple(i['path']):text_angle(i) for i in walk(load(path)) if tuple(i['path']) in old_headers}
            texts=[t | {'text_angle_deg':angles[tuple(t['source_path'])]} if tuple(t['source_path']) in angles else t for t in texts]
        parsed=profile(texts,annotation_unit);result.update(parsed)
        if not parsed['grades'] and not parsed['issues']:
            result['issues'].append('未识别到成对的纵坡和坡长。请查看图中坡度与坡长的原始标注。')
        factor={'m':1.,'cm':.01,'mm':.001}[annotation_unit]
        def measure(identity,metric,value,refs,unit='m',**extra):
            return {'id':identity,'metric':metric,'value':value,'unit':unit,'evidence':refs,**extra}
        for g in parsed['grades']:
            result['measurements'] += [measure(g['id']+'.grade','max_grade',g['grade_pct'],g['evidence'],'%'),
                measure(g['id']+'.length','min_grade_length',g['length']*factor,([g['evidence'][1],g['evidence'][0],*g['evidence'][2:]] if len(g['evidence'])>1 else g['evidence']))]
        for c in parsed['vertical_curves']:
            if c['metric']:result['measurements'].append(measure(c['id']+'.radius',c['metric'],c['radius']*factor,c['evidence']))
            result['measurements'].append(measure(c['id']+'.length','vertical_curve_length',c['length']*factor,c['evidence']))
        # A failed internal identity must be visible before normative checking.
        failed={c['label'].split()[0] for c in parsed['checks'] if c['status']=='FAIL'}
        result['measurements']=[m for m in result['measurements'] if m['id'].split('.')[0] not in failed]
    elif kind=='SECTIONS':result.update(sections(texts,annotation_unit,targets,max_gap))
    elif kind=='STANDARD':result.update(standard(path,texts,annotation_unit,targets))
    else:result['issues'].append('未找到支持的断面标注结构。平面路线请使用几何选择；扫描图或已炸成线条的文字不能按文字属性读取。')
    result['targets']=targets
    if kind=='SECTIONS' and result.get('sections'):
        coverage={k:sum(k in row['values'] for row in result['sections']) for k in FIELDS}
        result['field_coverage']=coverage
        if not coverage['left_crossfall'] and not coverage['right_crossfall']:
            result['issues'].append('未找到逐桩横坡标注，当前不从无用途标识的折线猜测路面横坡；标准横断面可单独读取百分比标注。')
        if len({round(s['width_sum'],3) for s in result['sections'] if 'width_sum' in s})>1:
            result['issues'].append('各桩号路基宽度不同，可能包含加宽或变宽段。统一宽度目标仅用于找出差异，不据此认定变宽段不合规。')
    result['summary']={'measurements':len(result['measurements']),'sections':len(result.get('sections',[])),
        'standard_parameters':len(result.get('standard_parameters',[])),
        'checks':dict(Counter(c['status'] for c in result['checks']))}
    return result


def to_design(result,ordinary_slopes=False):
    if not result['measurements']:raise ValueError('当前结果没有可送入线形规则检查的指标；横断面结果请在本页查看和导出。')
    if len(result['measurements'])>200:raise ValueError('本图超过200个规则指标，请按图幅拆分上传。')
    measurements=[]
    for row in result['measurements']:
        ref=row['evidence'][0];note='自动读取断面标注；标注长度单位按本次界面设置；'+ref['text']
        measurements.append({'id':row['id'],'metric':row['metric'],'value':row['value'],'unit':row['unit'],
            'unit_basis':{'kind':'USER_RECORDED','evidence_ref':note},
            'source':{'kind':'CAD','file_name':result['filename'],'sha256':result['source_sha256'],
                      'entity_path':ref['source_path'],'role_basis':{'kind':'INFERRED','evidence_ref':note}}})
        if row['metric']=='min_grade_length' and ordinary_slopes:
            measurements[-1]['grade_segment_kind']='ORDINARY'
            measurements[-1]['source']['role_basis']={'kind':'USER_RECORDED','evidence_ref':'本次导入选择按普通独立坡段检查；'+note}
    return normalize_design({'schema_version':2,'case_id':'sections-'+result['source_sha256'][:20],
        'title':result['filename'][:120],'description':'自动提取纵断面标注，详细推导与源对象保存在CAD读取记录。',
        'mode':'ACTUAL','conditions':{'length_unit':'m'},
        'provenance':{'conditions.length_unit':{'kind':'USER_RECORDED','evidence_ref':'本次标注单位设置并换算为米'}},
        'measurements':measurements})
