"""M5 route radii to the existing design v2 contract, with CAD evidence retained."""
from design_schema import normalize_design
from cad_geometry import CadError

def fact(kind,reference=None):return {'kind':kind,'evidence_ref':reference if kind!='UNKNOWN' else None}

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
