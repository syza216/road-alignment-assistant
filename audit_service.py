"""M6 deterministic orchestration and snapshot replay. No model in decision path."""
from copy import deepcopy
from design_schema import digest, normalize_design
from rule_check import check_design
from detail_checks import catalog as detail_catalog, evaluate_details

LEGACY_ENGINE_VERSION='m6-decimal-three-state-1'
ENGINE_VERSION='m6-decimal-details-2'

def audit(normalized, bundle, snapshot, *, with_details=True, detail_pack=None):
    if normalize_design(normalized['design']) != normalized:
        raise ValueError('输入版本、单位换算或内容摘要不一致。')
    pack = (detail_pack if detail_pack is not None else detail_catalog()) if with_details else None
    # Reviewed page transcriptions travel with their module and the report snapshot.
    # Only attach them to the exact registered document, never to another standard.
    if pack and any(m.get('page_source') for m in pack['modules']):
        snapshot = deepcopy(snapshot)
        documents = {(p['document_id'], p['document_version']) for p in snapshot['parents']}
        ids = {p['entry_id'] for p in snapshot['parents']}
        for module in pack['modules']:
            page = module.get('page_source')
            if page and (page['document_id'],page['document_version']) in documents and page['entry_id'] not in ids:
                snapshot['parents'].append(deepcopy(page))
                ids.add(page['entry_id'])
    report=check_design(normalized,bundle,snapshot)
    evidence={p['entry_id']:p for p in report['evidence_snapshot']}
    for row in report['results']:
        binding=row.get('rule_binding')
        row['evidence_ids']=binding['source_entry_ids'] if binding else []
        missing=set(row['evidence_ids'])-set(evidence)
        if missing:raise ValueError('缺少规则证据快照：'+','.join(sorted(missing)))
        row['evidence_sha256']=digest([evidence[e] for e in row['evidence_ids']])
    report['engine_version']=ENGINE_VERSION if with_details else LEGACY_ENGINE_VERSION
    report['trace']=[{'step':s,'status':'COMPLETED'} for s in
        ('VALIDATE_INPUT','BIND_VERSIONED_RULES','EVALUATE_THREE_STATE_CONDITIONS',
         'DECIMAL_COMPARE','ATTACH_SOURCE_SNAPSHOTS','SEPARATE_FORMAL_DECISION')]
    report['replay_input']={'normalized':deepcopy(normalized),
        'bundle':{k:deepcopy(bundle[k]) for k in ('rules','library_version','catalog_sha256')},
        'snapshot':{'parents':deepcopy(snapshot['parents'])}}
    if with_details:
        report['detail_checks'] = evaluate_details(normalized, snapshot, pack)
        report['replay_input']['detail_pack'] = deepcopy(pack)
        report['computation_sha256'] = digest({'results': report['results'], 'details': report['detail_checks']})
    else:
        report['computation_sha256']=digest(report['results'])
    return report

def seal(report):
    report.pop('report_sha256',None)
    report['report_sha256']=digest(report)
    return report

def replay(report):
    if 'replay_input' not in report:
        return {'status':'LEGACY_REPORT','notice':'旧报告保留原始内容，没有M6重放输入。','cloud_calls':0}
    body={k:v for k,v in report.items() if k!='report_sha256'}
    if digest(body)!=report.get('report_sha256'):raise ValueError('报告完整性校验失败。')
    if report['engine_version'] not in (ENGINE_VERSION, LEGACY_ENGINE_VERSION):raise ValueError('报告引擎版本不同，不能用当前算法宣称复现成功。')
    data=report['replay_input']
    fresh=normalize_design(data['normalized']['design'])
    if fresh!=data['normalized'] or fresh['content_sha256']!=report['data_sha256']:raise ValueError('重放输入版本不一致。')
    detailed = report['engine_version'] == ENGINE_VERSION
    if detailed and 'detail_pack' not in data:raise ValueError('缺少细则模块历史快照。')
    replayed=audit(fresh,data['bundle'],data['snapshot'],with_details=detailed,detail_pack=data.get('detail_pack'))
    equal=replayed['results']==report['results'] and replayed['computation_sha256']==report['computation_sha256']
    return {'status':'REPRODUCED' if equal else 'MISMATCH','engine_version':report['engine_version'],
        'report_id':report['id'],'rows':len(replayed['results']),'computation_sha256':replayed['computation_sha256'],
        'uses_historical_snapshot':True,'checks_current_source':False,'cloud_calls':0,
        'notice':'验证历史输入能否重现原计算；不等于重新核实当前规范或独立确认规范数值。'}
