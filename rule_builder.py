"""Extract all seven candidate rows from source-bound M2 table cells."""
from copy import deepcopy
from rule_schema import RuleBody

SPECS={
 'horizontal_radius':('table-7.3.2',1,2,'GENERAL',['clause-7.3.1','clause-7.3.2','note-7.3.2','clause-9.2.3']),
 'horizontal_curve_length':('table-7.8.1',1,2,'GENERAL',['clause-7.1.1','clause-7.8.1','note-7.8.1','clause-7.8.2','note-7.8.2','clause-9.2.3']),
 'max_grade':('table-8.2.1',1,1,'BASIC',['clause-8.2.1','clause-8.2.2','table-8.2.2','clause-8.2.4','clause-8.2.5','clause-8.2.6','clause-9.3.2']),
 'min_grade_length':('table-8.3.1',1,1,'MINIMUM',['clause-8.3.1','clause-8.3.3']),
 'crest_radius':('table-8.6.1',1,2,'GENERAL',['clause-8.6.1','note-8.6.1']),
 'sag_radius':('table-8.6.1',3,2,'GENERAL',['clause-8.6.1','note-8.6.1']),
 'vertical_curve_length':('table-8.6.1',5,2,'GENERAL',['clause-8.6.1','note-8.6.1'])}
TITLES={'horizontal_radius':'圆曲线半径一般值','horizontal_curve_length':'平曲线最小长度一般值','max_grade':'最大纵坡基础表值',
 'min_grade_length':'普通独立坡段最小坡长','crest_radius':'凸形竖曲线半径一般值','sag_radius':'凹形竖曲线半径一般值','vertical_curve_length':'竖曲线最小长度一般值'}
SCOPES={
 'horizontal_radius':'正常条件下已明确用途的路线中心线圆曲线，核对一般值；低于一般值需另核极限值、超高和采用条件。',
 'horizontal_curve_length':'正常条件、交点转角大于7°的完整平曲线长度，包含两端缓和曲线，核对一般值。',
 'max_grade':'海拔低于2000m、非积雪冰冻、普通明线路段、未采用论证例外的正常条件，按坡度绝对值核基础上限。2000m为本工具保守范围；8.2.2高原折减条款本身使用3000m条件。',
 'min_grade_length':'正常条件下普通独立坡段的基础最小坡长；连续上坡的缓和坡段按8.3.3需严格大于表值，未并入此规则。',
 'crest_radius':'正常条件下已明确为凸形的竖曲线半径，核对一般值。',
 'sag_radius':'正常条件下已明确为凹形的竖曲线半径，核对一般值。',
 'vertical_curve_length':'正常条件下完整竖曲线长度，核对一般值；不以平面圆弧长度代替。'}

def cell(parent,row,col):
    value=next(c for c in parent['cells'] if c['row']==row and c['col']==col)
    return {'entry_id':parent['entry_id'],**deepcopy(value)}

def atom(field,op,value,reason,entries,kind='CONSERVATIVE_SCOPE'):
    return {'field':field,'op':op,'value':value,'reason':reason,'source_entry_ids':entries,'kind':kind}

def build_rules(snapshot):
    parents={p['entry_id']:p for p in snapshot['parents']};rules=[]
    example=all(p.get('quality_state')=='GENERATED_EXAMPLE' for p in parents.values())
    for metric,(table,row,start,level,related) in SPECS.items():
        parent=parents[table];entries=[table]+related
        normal_source='note-7.3.2' if metric=='horizontal_radius' else 'note-7.8.1' if metric=='horizontal_curve_length' else 'note-8.6.1' if metric in ('crest_radius','sag_radius','vertical_curve_length') else related[0]
        atoms=[atom('conditions.normal_conditions','eq',True,'正常条件尚未确认；本规则只覆盖登记的一般/基础范围。',[normal_source])]
        if metric=='horizontal_curve_length':atoms.extend([
            atom('measurement.deflection_angle_deg','gt',7,'转角未知或不大于7°，应另核7.8.2。',['clause-7.8.2'],'NORMATIVE'),
            atom('measurement.includes_transitions','eq',True,'完整平曲线长度应包括两端缓和曲线。',['clause-7.1.1'])])
        if metric=='max_grade':atoms.extend([
            atom('conditions.elevation_m','lt',2000,'海拔未知或达到2000m工具边界，需另核四级公路限制及高原折减。',['clause-8.2.1','clause-8.2.2']),
            atom('conditions.icy_snow_region','eq',False,'积雪冰冻地区尚未排除。',['clause-8.2.1','clause-8.2.4']),
            atom('conditions.segment_context','eq','OPEN_ROAD','桥梁、隧道或未知路段需另核专门规定。',['clause-8.2.4','clause-8.2.5']),
            atom('conditions.approved_exception','eq',False,'是否采用经论证的例外尚未确认。',['clause-8.2.1'])])
        if metric=='min_grade_length':atoms.append(atom('measurement.grade_segment_kind','eq','ORDINARY',
            '未记录普通独立坡段类别；连续上坡缓和坡段需按8.3.3严格大于表值。',['clause-8.3.3']))
        thresholds=[]
        for col in range(start,len(parent['table_grid'][0])):
            speed=cell(parent,0,col);value=cell(parent,row,col)
            thresholds.append({'speed_kmh':int(speed['resolved_value']),'value':float(value['resolved_value']),
                'value_cell':value,'speed_cell':speed,'label_cells':[cell(parent,row,c) for c in range(start)]})
        body={'schema_version':1,'rule_id':('demo-road-001.' if example else 'jtg-d20-2017.')+metric,'metric':metric,'title':('示例 · ' if example else '')+TITLES[metric],
            'level':level,'comparator':'<=' if metric=='max_grade' else '>=','unit':'%' if metric=='max_grade' else 'm',
            'scope':SCOPES[metric],'limitations':['仅核对本规则列明的单项范围，不代表整条路线完成合规审查。',
                '极限值、特殊路段、完整组合线形及其他未实现分支须另行核实。'],
            'applicability':{'all':atoms,'any':[]},
            'required_conditions':sorted({a['field'] for a in atoms}|{'conditions.design_speed_kmh','measurement.value','measurement.unit'}),
            'document_id':snapshot['document_id'],'document_sha256':snapshot['document_version'],'chunks_revision':snapshot['revision'],
            'table_entry_id':table,'table_parent_id':parent['parent_id'],'source_entry_ids':entries,
            'source_chunk_ids':[c['chunk_id'] for c in snapshot['chunks'] if c['entry_id'] in entries],
            'source_locations':[{'entry_id':entry,**deepcopy(src)} for entry in entries for src in parents[entry]['source_locations']],
            'thresholds':thresholds,'revision_note':''}
        rules.append(RuleBody.model_validate(body).model_dump())
    return rules

def validate_binding(body,snapshot):
    """Exact source/row/level/condition binding, including merged headers and all 7 columns."""
    fresh=RuleBody.model_validate(body).model_dump()
    if fresh!=body:raise ValueError('规则须使用规范化字段类型。')
    expected=next(b for b in build_rules(snapshot) if b['metric']==body['metric'])
    # The initial supported profiles are source-audited; a new logical profile needs code and tests.
    for key in expected:
        if key in ('revision_note',):continue
        if body[key]!=expected[key]:raise ValueError('规则与当前规范片段/表格/采用范围不一致：'+key)
    return True
