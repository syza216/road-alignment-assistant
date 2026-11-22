"""Endpoint topology, explicit unit sources and annotation cross-checks."""
from collections import defaultdict,deque
import math,re
from retrieval_common import fingerprint
from cad_geometry import CadError

VERSION='m5-endpoints-v1'
FACTORS={'m':1.,'mm':.001,'cm':.01,'in':.0254,'ft':.3048}

def resolve_units(declared,choice='FILE',basis='',acknowledge=False,station=None):
    file_factor=declared['meters_per_drawing_unit'];factor=None;kind='UNKNOWN';symbol='UNKNOWN'
    conflict=False;resolved=False;explanation='图纸长度单位未知，保留原坐标。'
    if choice=='FILE':
        factor=file_factor;symbol=declared['symbol'];kind='FILE_DECLARED' if factor else 'UNKNOWN';explanation=declared['basis']
        if declared['insunits'] == 0 and factor is None and station and station['meter_consistency_candidate']:
            factor=1.;symbol='m';kind='INFERRED'
            explanation='图纸未声明单位。连续路线的几何长度与两端桩号差一致，按米推断。'
    elif choice=='INFERRED_METERS':
        if not station or not station.get('meter_consistency_candidate'):raise CadError('端点桩号与长度证据不足，不能采用米制推断。')
        factor=1.;symbol='m';kind='INFERRED';explanation='连续开链与端点桩号长度一致的米制推断；仍需复核。'
        if file_factor is not None and not math.isclose(file_factor,1.,rel_tol=0,abs_tol=1e-15):
            raise CadError('文件声明与米制推断冲突，需明确记录单位及冲突处理，不能自动采用推断。')
    elif choice=='UNKNOWN':pass
    elif choice in FACTORS:
        factor=FACTORS[choice];symbol=choice
        if file_factor is not None and math.isclose(file_factor,factor,rel_tol=0,abs_tol=1e-15):kind='FILE_DECLARED';explanation=declared['basis']
        else:
            basis = basis.strip() or '使用者选择 '+choice+' 作为本次图纸单位；未附外部资料。'
            conflict=file_factor is not None
            if conflict and not acknowledge:raise CadError('选择的单位与$INSUNITS冲突，请明确勾选冲突处理并填写依据。')
            resolved=conflict;kind='USER_RECORDED';explanation=basis.strip()
    else:raise CadError('不支持的单位选择。')
    return {'choice':choice,'symbol':symbol,'factor_to_m':factor,'kind':kind,'basis':explanation,
        'file_declaration':declared,'conflict':conflict,'conflict_explicitly_resolved':resolved,
        'user_basis':basis.strip() if kind=='USER_RECORDED' else None}

def station_evidence(endpoints,texts,length_raw,topology_ok):
    found=[];issues=[]
    for t in texts:
        if not t.get('visible',True):continue
        if re.search('断链|长链|短链',t['text']):issues.append('图纸文字含断链/长短链提示，停止自动长度推断。')
        match=re.fullmatch(r'\s*([A-Za-z]?K)(\d+)\+(\d+(?:\.\d+)?)\s*',t['text'],re.I)
        if match:
            found.append({'text':t['text'],'station_m':int(match[2])*1000+float(match[3]),'prefix':match[1].upper(),
                'point':t['insert_wcs'][:2],'height':max(t.get('height_raw',1.),1e-9),'source_path':t['source_path']})
    # Repeated chainage at different positions may be a broken/duplicated alignment.
    groups=defaultdict(list)
    for f in found:groups[(f['prefix'],f['station_m'])].append(f)
    for copies in groups.values():
        if len(copies)>1 and any(math.dist(copies[0]['point'],f['point'])>max(copies[0]['height'],f['height'])*10 for f in copies[1:]):
            issues.append('同一桩号出现在相距较远的位置，不能可靠关联。')
    matches=[]
    for endpoint in endpoints:
        near=sorted((f|{'distance_raw':math.dist(endpoint['coordinate_raw'][:2],f['point'])} for f in found),key=lambda f:f['distance_raw'])
        near=[f for f in near if f['distance_raw']<=10*f['height']]
        if not near:matches.append(None);continue
        first=near[0]
        ambiguous=any((f['prefix'],f['station_m'])!=(first['prefix'],first['station_m']) and
                      f['distance_raw']-first['distance_raw']<=max(first['height'],f['height'])*.5 for f in near[1:])
        if ambiguous:issues.append('端点附近有多个难以区分的桩号。');matches.append(None)
        else:matches.append(first)
    station_length=None;delta=None
    if len(matches)==2 and all(matches) and matches[0]['prefix']==matches[1]['prefix']:
        station_length=abs(matches[1]['station_m']-matches[0]['station_m']);delta=abs(length_raw-station_length)
    candidate=bool(topology_ok and not issues and station_length is not None and station_length>0 and delta<=.01)
    return {'endpoint_matches':matches,'station_length_m':station_length,'difference_if_m':delta,
        'meter_consistency_candidate':candidate,'comparison_tolerance_m':.01,'issues':list(dict.fromkeys(issues)),
        'association_method':'端点附近10倍文字高度内的唯一最近桩号；不取整图桩号最小最大值',
        'interpretation':'仅作长度和米制交叉证据，不确认单位、路线用途或工程方向。'}

def topology(segments,tolerance_raw,start_choice='A'):
    if not segments:raise CadError('没有选择可连接的二维线段或圆弧。')
    if len(segments)>10_000:raise CadError('一次最多连接10000个路线子段，请缩小对象范围。')
    if not math.isfinite(tolerance_raw) or tolerance_raw<=0:raise CadError('连接容差必须为有限正数。')
    if any(not s['horizontal'] for s in segments):raise CadError('选中对象包含非水平几何；没有自动投影为平面路线。')
    segments=sorted(segments,key=lambda s:s['segment_id'])
    points=[p for s in segments for p in [s['start_wcs'],s['end_wcs']]];parent=list(range(len(points)));grid=defaultdict(list);neighbors=0
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,p in enumerate(points):
        bucket=(math.floor(p[0]/tolerance_raw),math.floor(p[1]/tolerance_raw),math.floor(p[2]/tolerance_raw))
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                for dz in (-1,0,1):
                    for j in grid[(bucket[0]+dx,bucket[1]+dy,bucket[2]+dz)]:
                        neighbors+=1
                        if neighbors>2_000_000:raise CadError('端点过度重叠，无法可靠连接；请排除重复对象。')
                        if math.dist(p,points[j])<=tolerance_raw:parent[root(i)]=root(j)
        grid[bucket].append(i)
    clusters=defaultdict(list)
    for i,p in enumerate(points):clusters[root(i)].append((i,p))
    roots=sorted(clusters);nodes={r:i for i,r in enumerate(roots)};links=defaultdict(list);pairs=[];problems=[];max_gap=0.
    for group in clusters.values():
        if len(group)>200:problems.append({'code':'DENSE_ENDPOINTS','message':'同一连接点过度重叠。'});continue
        diameter=max((math.dist(a[1],b[1]) for j,a in enumerate(group) for b in group[j+1:]),default=0.)
        max_gap=max(max_gap,diameter)
        if diameter>tolerance_raw*(1+1e-12):problems.append({'code':'AMBIGUOUS_SNAP_CLUSTER','message':'端点传递合并后跨度超过容差，停止把它当成可靠连接。'})
    duplicates=defaultdict(list)
    for i,s in enumerate(segments):
        a,b=nodes[root(2*i)],nodes[root(2*i+1)];pairs.append((a,b));links[a].append(i);links[b].append(i)
        if a==b:problems.append({'code':'SELF_LOOP','message':'子段两端在容差内合为同一点。','segment_id':s['segment_id']})
        mid=s['preview_points'][len(s['preview_points'])//2] if s['type']=='ARC' else []
        key=(min(a,b),max(a,b),s['type'],*(round(v/tolerance_raw) for v in mid))
        duplicates[key].append(s['segment_id'])
    for ids in duplicates.values():
        if len(ids)>1:problems.append({'code':'DUPLICATE_SEGMENTS','message':'检测到重叠或重复子段，没有自动删去。','segment_ids':ids})
    seen=set();components=[]
    for node in links:
        if node in seen:continue
        pending=[node];component=set()
        while pending:
            x=pending.pop()
            if x in seen:continue
            seen.add(x);component.add(x)
            for edge in links[x]:pending.extend(v for v in pairs[edge] if v not in seen)
        components.append(component)
    ends=[node for node in links if len(links[node])==1];branches=[node for node in links if len(links[node])>2]
    if len(components)>1:problems.append({'code':'DISCONNECTED','message':'选中对象分成'+str(len(components))+'个不相连部分。'})
    if branches:problems.append({'code':'BRANCHED','message':'存在分叉点，不能唯一排列路线。'})
    if not ends and not branches:problems.append({'code':'CLOSED_LOOP','message':'选中对象形成闭环，当前开链流程不自动指定起点。'})
    if len(ends)!=2:problems.append({'code':'ENDPOINT_COUNT','message':'开链需要两个端点，当前为'+str(len(ends))+'个。'})
    ends.sort(key=lambda node:fingerprint(points[2*links[node][0]+(1 if pairs[links[node][0]][1]==node else 0)]))
    endpoint_records=[{'choice':chr(65+i),'node':node,'coordinate_raw':points[2*links[node][0]+(1 if pairs[links[node][0]][1]==node else 0)]} for i,node in enumerate(ends)]
    valid=not problems;ordered=[];curves=[];distance=0.
    if valid:
        start=ends[0 if start_choice=='A' else 1];current=start;used=set()
        while len(used)<len(segments):
            options=[i for i in links[current] if i not in used]
            if len(options)!=1:raise CadError('路线遍历遇到不唯一的后续子段。')
            i=options[0];s=segments[i];a,b=pairs[i];forward=a==current;next_node=b if forward else a
            row={'segment_id':s['segment_id'],'source_path':s['source_path'],'handle':s['handle'],'object_id':s['object_id'],
                 'type':s['type'],'forward':forward,'start_raw':s['start_wcs'] if forward else s['end_wcs'],
                 'end_raw':s['end_wcs'] if forward else s['start_wcs'],'length_raw':s['length_raw'],
                 'distance_start_raw':distance,'distance_end_raw':distance+s['length_raw']}
            ordered.append(row)
            if s['type']=='ARC':curves.append(row|{'curve_id':'C'+str(len(curves)+1),'radius_raw':s['radius_raw'],
                'label_kind':'ALONG_ROUTE_SEQUENCE_NOT_DESIGN_JD'})
            used.add(i);current=next_node;distance+=s['length_raw']
    length=math.fsum(s['length_raw'] for s in segments)
    return {'topology_version':VERSION,'connected_open_chain':valid,'component_count':len(components),
        'nodes':len(links),'edges':len(segments),'branch_count':len(branches),'endpoints':endpoint_records,
        'start_choice':start_choice,'ordered_segments':ordered,'curves':curves,'length_raw':length,
        'problems':problems,'max_endpoint_gap_raw':max_gap,'tolerance_raw':tolerance_raw,
        'connection_notice':'只连接端点；中途空间相交不自动连通。原坐标不移动，路线长度不暗补连接间隙。'}

def analyze(geometry,inventory,request):
    wanted=request.get('segment_ids',[])
    if len(wanted)!=len(set(wanted)):raise CadError('选择的子段编号重复。')
    all_segments={s['segment_id']:s for s in geometry['segments']}
    if not wanted:raise CadError('请明确选择路线子段；未选择时不会回退到主案例。')
    if not set(wanted)<=set(all_segments):raise CadError('有对象不属于本次图层提取结果，请刷新选择。')
    choice=request.get('unit_choice','FILE');basis=request.get('unit_basis','');ack=request.get('acknowledge_unit_conflict',False)
    # First build the topology for inference in raw coordinates; the tolerance unit is explicit.
    initial=resolve_units(geometry['units'],'UNKNOWN' if choice=='INFERRED_METERS' else choice,basis,ack)
    tolerance=request['tolerance'];mode=request['tolerance_unit']
    if mode=='m':
        may_infer = choice=='INFERRED_METERS' or (choice=='FILE' and geometry['units']['insunits']==0)
        factor=1. if may_infer else initial['factor_to_m']
        if factor is None:raise CadError('未知图纸单位时，连接容差请选择“图纸单位”。')
        raw_tolerance=tolerance/factor
    elif mode=='DRAWING_UNITS':raw_tolerance=tolerance
    else:raise CadError('连接容差单位无效。')
    route=topology([all_segments[s] for s in wanted],raw_tolerance,request.get('start_choice','A'))
    evidence=station_evidence(route['endpoints'],inventory['texts'],route['length_raw'],route['connected_open_chain'])
    units=resolve_units(geometry['units'],choice,basis,ack,evidence)
    factor=units['factor_to_m']
    if mode=='m' and factor is None:
        raise CadError('桩号未能确定米制，连接容差请选择“图纸单位”或指定已知的长度单位。')
    for curve in route['curves']:
        curve['radius_m']=curve['radius_raw']*factor if factor is not None else None
        curve['length_m']=curve['length_raw']*factor if factor is not None else None
        curve['distance_start_m']=curve['distance_start_raw']*factor if factor is not None else None
    from cad_curve_details import compositions
    curve_details = compositions(route, inventory, units, evidence, geometry['segments'])
    return {'geometry_sha256':fingerprint(geometry),'dxf_sha256':geometry['dxf_sha256'],'request':request,
        'route':route,'units':units,'station_evidence':evidence,'curve_details':curve_details,'length_m':route['length_raw']*factor if factor is not None else None,
        'selection':{'layers':geometry['layers'],'segment_ids':wanted,'objects':len({all_segments[s]['object_id'] for s in wanted}),
            'unsupported_objects_in_layers':geometry['summary']['review_objects']},
        'role':{'state':'USER_RECORDED' if request.get('role_confirmed') else 'UNCONFIRMED',
                'basis':(request.get('role_basis','').strip() or '使用者将所选对象标记为道路中心线；未附外部资料。') if request.get('role_confirmed') else '按所选CAD对象计算，未独立确认中心线用途。'},
        'formal_result':'NEEDS_REVIEW','cloud_calls':0,
        'notice':'曲线C编号是本次起点方向下的沿线序号；没有冒充图纸设计JD号。单段圆弧长度不作为完整平曲线长度。'}
