"""M5 route radii to the existing design v2 contract, with CAD evidence retained."""
import re
from design_schema import normalize_design
from cad_geometry import CadError

def fact(kind,reference=None):return {'kind':kind,'evidence_ref':reference if kind!='UNKNOWN' else None}

def bend_locations(analysis):
    """Index project measurements by their original workbench curve and CAD station text."""
    curves = {c['segment_id']: c['curve_id'] for c in analysis['route']['curves']}
    locations = {}
    for detail in analysis.get('curve_details', {}).get('curves', []):
        segment = detail['segment_id']
        evidence = detail['evidence']
        stations = {label['text'].strip().upper(): station['text'].strip()
                    for label, station in zip(evidence[::2], evidence[1::2])}
        locations['CAD.' + segment.removeprefix('seg-') + '.length'] = {
            'curve_id': curves[segment], 'stations': stations}
    return locations


def design_bends(design, locations=None):
    """Use the selected route order, even when a station group is missing or the route is reversed."""
    items = design.get('measurements', [])
    lengths = {m['id']: m for m in items if m['metric'] == 'horizontal_curve_length'}
    radii = [m for m in items if m['metric'] == 'horizontal_radius' and (m.get('source') or {}).get('kind') == 'CAD'
             and re.fullmatch(r'CAD\.[0-9a-f]+', m['id'], re.I)]
    # Radius-only projects predate the station fields. Use the very same saved workbench selection.
    case_id = design.get('case_id', '')
    if radii and not lengths and not locations and re.fullmatch(r'cad-m5-[a-f0-9]{32}', case_id):
        from cad_store import STORE
        try:
            original = STORE.analysis(case_id.removeprefix('cad-m5-'), workbench=True)
            if all(r['source'].get('sha256') == original['source']['source_sha256'] for r in radii):
                locations = bend_locations(original)
        except (KeyError, OSError, CadError):
            pass  # An exported project can be opened on a machine without the original CAD files.
    objects = [(lengths.get(r['id'] + '.length', r), f'C{i}') for i, r in enumerate(radii, 1)]
    paired = {m['id'] for m, _ in objects}
    # A partial design import may retain a full curve length without its radius row.
    objects.extend((m, None) for key, m in lengths.items() if key not in paired
                   and (m.get('source') or {}).get('kind') == 'CAD' and re.fullmatch(r'CAD\.[0-9a-f]+\.length', key, re.I))
    bends = {}
    for item, route_number in objects:
        identity = item['id']
        saved = (locations or {}).get(identity.removesuffix('.length') + '.length', {})
        curve = saved.get('curve_id', route_number)
        stations = saved.get('stations', {})
        if not stations and identity in lengths:
            # Earlier imports kept the verbatim label/station pairs with the length measurement.
            evidence = (item['source'].get('role_basis') or {}).get('evidence_ref') or ''
            pairs = re.findall(r'(?:^|；)\s*(ZH|HY|YH|HZ)\s*；\s*([a-z]?K\d+\+\d+(?:\.\d+)?)\s*(?=；|$)', evidence, re.I)
            stations = {tag.upper(): text for tag, text in pairs}
        span = (stations['ZH'] + ' 至 ' + stations['HZ']
                if stations.get('ZH') and stations.get('HZ') else '桩号未配齐')
        title = f'第 {curve[1:]} 弯（{curve}）' if curve else '平曲线（弯号未记录）'
        bends[identity] = {'curve_id': curve, 'stations': stations, 'label': f'{title} · {span}'}
    return bends


def bend_result_labels(design, locations=None):
    labels = {}
    for identity, bend in design_bends(design, locations).items():
        labels[identity] = labels[identity.removesuffix('.length')] = bend['label']
    return labels

def design_from_analysis(analysis,mode='ACTUAL',scenario_speed_kmh=None):
    route=analysis['route'];units=analysis['units'];source=analysis['source']
    if not route['connected_open_chain']:raise CadError('路线未形成可靠开链，不能将当前选择作为连续路线导入；请修正对象集合。')
    if not route['curves']:raise CadError('本次路线没有可导出的圆曲线半径。')
    if len(route['curves'])>200:raise CadError('一次设计输入最多200项半径，请缩小范围。')
    if mode not in ('ACTUAL','SIMULATION'):raise CadError('数据模式无效。')
    if mode=='ACTUAL' and scenario_speed_kmh is not None:raise CadError('CAD读取未证明真实设计速度；演示速度只能放在模拟模式。')
    native=units['symbol'];target=native if native in ('m','mm') else 'm' if units['factor_to_m'] is not None else 'UNKNOWN'
    basis=fact(units['kind'],units['basis']+'；CAD路线选择 '+analysis['id']+'；DXF SHA256='+source['dxf_sha256'])
    conditions={'length_unit':target};provenance={'conditions.length_unit':basis}
    if mode=='SIMULATION':
        conditions.update(design_speed_kmh=scenario_speed_kmh,normal_conditions=True)
        provenance['conditions.normal_conditions']=fact('ASSUMED','M5界面明确选择条件演示：假设正常条件，不替代真实资料。')
        provenance['conditions.design_speed_kmh']=fact('ASSUMED','M5界面设定教学演示速度。') if scenario_speed_kmh is not None else fact('UNKNOWN')
    items=[]
    for curve in route['curves']:
        converted=target=='m' and native not in ('m','UNKNOWN')
        value=curve['radius_m'] if converted else curve['radius_raw']
        unit_basis=dict(basis)
        if converted:unit_basis['evidence_ref']+='；原半径'+str(curve['radius_raw'])+' '+native+' × '+str(units['factor_to_m'])+' → '+str(value)+' m'
        role_kind='USER_RECORDED' if analysis['role']['state']=='USER_RECORDED' else 'INFERRED'
        role_note=analysis['role']['basis'] if role_kind=='USER_RECORDED' else '所选对象组成连续开链，工程中心线用途仍待使用者确认。'
        items.append({'id':'CAD.'+curve['segment_id'].removeprefix('seg-'),'metric':'horizontal_radius','value':value,'unit':target,
            'unit_basis':unit_basis,'source':{'kind':'CAD','file_name':source['filename'],'sha256':source['source_sha256'],
            'entity_path':['DXF:'+source['dxf_sha256']]+curve['source_path'],
            'role_basis':fact(role_kind,role_note+'；选择记录 '+analysis['id'])}})
    detail_facts = {}
    for c in analysis.get('curve_details', {}).get('curves', []):
        identity = 'CAD.' + c['segment_id'].removeprefix('seg-') + '.length'
        reference = '；'.join(e['text'] for e in c['evidence'])
        detail_facts[identity] = {k:c[k] for k in ('spiral_in_m','circular_length_m','spiral_out_m','circular_radius_m')}
        detail_facts[identity].update(basic_spiral_pair=True, evidence_note='ZH/HY/YH/HZ桩号与所选圆弧位置一致；'+reference)
        if 'deflection_angle_deg' in c:
            detail_facts[identity]['deflection_angle_deg'] = c['deflection_angle_deg']
        angle_note = ('；交点转角取 ZH 前与 HZ 后两条相接直线的方向差，来源对象 '
                      + '、'.join('/'.join(path) for path in c['deflection_evidence'])
                      if 'deflection_evidence' in c else '')
        if 'has_next_curve' in c:
            detail_facts[identity]['has_next_curve']=c['has_next_curve']
        if c.get('has_next_curve') is False:
            lower,upper=c['adjacent_scope']['selected_station_range_m']
            detail_facts[identity]['evidence_note'] += ('；在所选连续路线桩号'+str(round(lower,3))+'～'+str(round(upper,3))+
                'm内，沿桩号增大方向本曲线后没有其它圆曲线；所选范围以外未检查。')
        if 'next_straight_length_m' in c and c.get('adjacent_turn') in ('SAME','OPPOSITE'):
            detail_facts[identity].update(next_straight_length_m=c['next_straight_length_m'],adjacent_turn=c['adjacent_turn'])
            detail_facts[identity]['evidence_note'] += ('；相邻曲线间HZ→下一ZH为'+str(c['next_straight_length_m'])+
                'm，与实际共线LINE段长度一致；下一曲线按所选路线桩号增大方向确定，转向按ARC的WCS扫角判定；来源选择记录 '+analysis['id'])
        items.append({'id':identity,'metric':'horizontal_curve_length','value':c['length_m'],'unit':'m',
            **({'deflection_angle_deg':c['deflection_angle_deg']} if 'deflection_angle_deg' in c else {}),
            'includes_transitions':True,'unit_basis':fact('FILE_DECLARED','K千米+米桩号差：HZ−ZH'),
            'source':{'kind':'CAD','file_name':source['filename'],'sha256':source['source_sha256'],
                      'entity_path':c['evidence'][0]['source_path'],
                      'role_basis':fact('INFERRED','根据四个要素桩号及所选几何关联完整平曲线；'+reference+angle_note)}})
    extra = {}
    if detail_facts:
        from detail_checks import catalog
        extra['detail_settings'] = {'enabled':[m['id'] for m in catalog()['modules']], 'facts':detail_facts}
    if len(items) > 200:
        raise CadError('半径与完整平曲线参数合计超过200项，请缩小路线选择范围。')
    return normalize_design({'schema_version':2,'case_id':'cad-m5-'+analysis['id'],
        'title':('CAD · '+source['filename'])[:120],'description':('读取圆曲线半径，并依据ZH/HY/YH/HZ桩号和所选几何提取完整平曲线与两端回旋线长度。' if detail_facts else '读取独立圆曲线半径；单段圆弧长度不作为完整平曲线长度。'),
        'mode':mode,'conditions':conditions,'provenance':provenance,'measurements':items,**extra})
