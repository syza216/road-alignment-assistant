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
    return normalize_design({'schema_version':2,'case_id':'cad-m5-'+analysis['id'],
        'title':('CAD · '+source['filename'])[:120],'description':'M5提取的独立圆曲线半径；原始DWG/DXF、子段及选择记录可追溯。没有把圆弧长度当作完整平曲线长度，未推断纵断面指标。',
        'mode':mode,'conditions':conditions,'provenance':provenance,'measurements':items})
