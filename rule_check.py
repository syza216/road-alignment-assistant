"""Unified M4 numeric comparison, applicability and scope-bound review decisions."""
from copy import deepcopy
from decimal import Decimal
from rule_builder import SPECS

FACT_NAMES={'conditions.design_speed_kmh':'设计速度','conditions.normal_conditions':'正常条件',
    'conditions.elevation_m':'海拔','conditions.icy_snow_region':'冰雪地区情况',
    'conditions.segment_context':'路段类型','conditions.approved_exception':'例外采用情况'}

def evaluate_atom(atom,context):
    group,name=atom['field'].split('.',1);value=context[group].get(name)
    if value is None or value=='UNKNOWN':return None
    expected=atom['value'];op=atom['op']
    if op=='eq':return type(value)==type(expected) and value==expected if isinstance(expected,bool) else value==expected
    if op=='in':return any(type(value)==type(e) and value==e for e in expected)
    if isinstance(value,bool) or not isinstance(value,(int,float)):return False
    if op=='gt':return value>expected
    if op=='gte':return value>=expected
    if op=='lt':return value<expected
    if op=='lte':return value<=expected
    raise ValueError('未知采用条件操作。')

def check_design(normalized,bundle,snapshot):
    metrics=[r['body']['metric'] for r in bundle['rules']]
    if len(metrics)!=len(set(metrics)):raise ValueError('同一指标存在冲突规则，停止检查。')
    design=normalized['design'];conditions=design['conditions'];raw={m['id']:m for m in design['measurements']}
    rules={r['body']['metric']:r for r in bundle['rules']};results=[]
    for item in normalized['normalized_measurements']:
        original=raw[item['id']];record=rules.get(item['metric']);pending=list(item['pending']);formal_pending=[]
        row={'id':item['id'],'metric':item['metric'],'input_value':original['value'],'input_unit':original['unit'],
             'design_source':original['source'],'unit_basis':original['unit_basis'],'calculation':None,
             'candidate_rule':None,'reference_comparison':None,'rule_binding':None,'formal_result':'NEEDS_REVIEW'}
        reference=None;source=None;outcome='NEEDS_REVIEW'
        if record:
            body=record['body'];table=SPECS[item['metric']][0];parent=next(p for p in snapshot['parents'] if p['entry_id']==table)
            loc=parent['source_locations'][0]
            source={'standard':'合成示例 DEMO-ROAD-001' if body['rule_id'].startswith('demo-road-001.') else 'JTG D20—2017','table':table.removeprefix('table-'),'clause':table.removeprefix('table-'),
                    'document_id':body['document_id'],'sha256':body['document_sha256'],'pdf_page':loc['pdf_page'],
                    'printed_page':loc['printed_page'],'evidence_url':f'/documents?document={body["document_id"]}&page={loc["pdf_page"]}'}
            choices=[t for t in body['thresholds'] if t['speed_kmh']==conditions['design_speed_kmh']]
            if len(choices)>1:raise ValueError('同一速度存在冲突阈值。')
            selected=choices[0] if choices else None
            if not record['source_current']:pending.append('规则与当前规范来源不一致，停止使用阈值。')
            if selected is None:pending.append('设计速度未知或未收录对应速度列。')
            context={'conditions':conditions,'measurement':original}
            atom_results=[]
            for atom in body['applicability']['all']:
                answer=evaluate_atom(atom,context)
                atom_results.append({'group':'all',**atom,'result':tri_label(answer)})
                if answer is not True:pending.append(('条件未知：' if answer is None else '条件不满足：')+atom['reason'])
            optional=body['applicability']['any']
            answers=[evaluate_atom(a,context) for a in optional]
            atom_results.extend({'group':'any',**a,'result':tri_label(v)} for a,v in zip(optional,answers))
            if optional and tri_any(answers) is not True:pending.append('可替代条件不满足或未知：'+'；'.join(a['reason'] for a in optional))
            applicable=tri_all([evaluate_atom(a,context) for a in body['applicability']['all']]+([tri_any(answers)] if optional else []))
            row['applicability']={'result':tri_label(applicable),'atoms':atom_results}
            value=item['value'];value=abs(value) if value is not None and item['metric']=='max_grade' else value
            valid_number=value is not None and item['unit']==body['unit'] and (item['metric']=='max_grade' or value>0)
            if not valid_number:pending.append('设计值或单位缺失/无效。')
            if selected and record['source_current']:
                if body['comparator'] not in ('>=','<='):raise ValueError('未知规则比较运算符。')
                threshold=selected['value'];exact_value=None;exact_threshold=Decimal(str(threshold))
                if valid_number:
                    exact_value=Decimal(str(item['raw_value']))*Decimal(str(item['factor']))
                    if item['metric']=='max_grade':exact_value=abs(exact_value)
                meets=(exact_value>=exact_threshold if body['comparator']=='>=' else exact_value<=exact_threshold) if valid_number else None
                row['candidate_rule']={'threshold':threshold,'comparator':body['comparator'],'unit':body['unit'],
                    'state':record['effective_state'],'scope':body['scope'],'applicability_confirmed':not pending,'is_formal_conclusion':False}
                row['rule_binding']={'rule_id':record['rule_id'],'version':record['version'],'content_sha256':record['content_sha256'],
                    'review_state':record['effective_state'],'active':record['active'],'threshold_binding':deepcopy(selected),
                    'source_chunk_ids':body['source_chunk_ids'],'source_entry_ids':body['source_entry_ids'],
                    'document_sha256':body['document_sha256'],'chunks_revision':body['chunks_revision'],
                    'rule_url':f'/rules?rule={record["rule_id"]}&version={record["version"]}'}
                if meets is not None:
                    reference={'value':value,'threshold':threshold,'comparator':body['comparator'],'unit':body['unit'],
                        'difference':float(exact_value-exact_threshold),'meets_base_value':meets,'is_formal_conclusion':False,
                        'decimal':{'value':str(exact_value),'threshold':str(exact_threshold),'difference':str(exact_value-exact_threshold),'epsilon':'0'}}
                    if not pending:
                        outcome='MEETS' if meets else 'BELOW_MIN' if body['comparator']=='>=' else 'ABOVE_MAX'
                        row['calculation']=reference|{'outcome':outcome}
            if not record['active'] or record['effective_state']!='VERIFIED':formal_pending.append('本规则版本已停用' if record['effective_state']=='RETIRED' else '本规则版本尚未激活' if record['effective_state']=='VERIFIED' else '本规则版本待本人复核，尚未激活')
            if design['mode']!='ACTUAL':formal_pending.append('本数据为课程模拟，保留条件比较结果')
            if original['unit_basis']['kind'] not in ('FILE_DECLARED','USER_RECORDED'):
                formal_pending.append('设计单位尚无明确文件或使用者依据')
            for field in body['required_conditions']:
                if field.startswith('conditions.'):
                    fact=design['provenance'].get(field,{})
                    if fact.get('kind') not in ('FILE_DECLARED','USER_RECORDED'):formal_pending.append(FACT_NAMES.get(field,'所需条件')+'尚无明确文件/使用者记录')
            if not pending and not formal_pending and reference is not None:row['formal_result']='PASS' if reference['meets_base_value'] else 'FAIL'
            row.update(title=body['title'],rule_state=record['effective_state'],scope=body['scope'])
        else:
            pending.append('本指标没有已构建规则。');row.update(title=item['metric'],rule_state='UNVERIFIED',scope='未覆盖')
        row.update(source=source,pending=list(dict.fromkeys(pending)),formal_pending=list(dict.fromkeys(formal_pending)),
                   outcome=outcome,reference_comparison=reference)
        results.append(row)
    comparisons=[r['reference_comparison'] for r in results if r['reference_comparison']]
    entries={e for r in rules.values() for e in r['body']['source_entry_ids']}
    return {'report_type':'M4_SOURCE_BOUND_DESIGN_CHECK','schema_version':2,'title':design['title'],'input':deepcopy(design),
        'catalog_sha256':bundle['catalog_sha256'],'source_integrity':all(r['source_current'] for r in rules.values()),
        'rule_library_version':bundle['library_version'],'rule_snapshot':deepcopy(bundle['rules']),
        'evidence_snapshot':[deepcopy(p) for p in snapshot['parents'] if p['entry_id'] in entries],
        'formal_result':'NEEDS_REVIEW','scope_notice':'规则与原表逐格绑定；单项结果限于所列采用范围，完整路线及未覆盖分支另行核实。',
        'results':results,'summary':{'total':len(results),'meets':sum(r['outcome']=='MEETS' for r in results),
            'outside':sum(r['outcome'] in ('BELOW_MIN','ABOVE_MAX') for r in results),
            'needs_review':sum(r['outcome']=='NEEDS_REVIEW' for r in results)},
        'formal_summary':{state:sum(r['formal_result']==state for r in results) for state in ('PASS','FAIL','NEEDS_REVIEW')},
        'reference_summary':{'compared':len(comparisons),'meets_base_value':sum(c['meets_base_value'] for c in comparisons),
            'outside_base_value':sum(not c['meets_base_value'] for c in comparisons)},'cloud_calls':0}

def tri_label(value):return 'UNKNOWN' if value is None else 'TRUE' if value else 'FALSE'

def tri_all(values):
    return False if any(v is False for v in values) else None if any(v is None for v in values) else True

def tri_any(values):
    return True if any(v is True for v in values) else None if any(v is None for v in values) else False
