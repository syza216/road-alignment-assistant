"""Bounded rule-driven retrieval policy experiment; never edits numeric rules."""
from copy import deepcopy
from pathlib import Path
import json
from hashlib import sha256
from design_schema import digest,normalize_design
from rule_check import check_design
from workflow_store import STORE
from runtime_paths import RUNTIME

VERSION='m7-bounded-evidence-policy-1'
BASE={'top_k':5,'expand_dependencies':False}
DEFAULT={'top_k':5,'expand_dependencies':True}

def validate_policy(policy):
    if set(policy)!={'top_k','expand_dependencies'} or type(policy['top_k']) is not int or not 1<=policy['top_k']<=5 or type(policy['expand_dependencies']) is not bool:
        raise ValueError('策略仅允许top_k(1～5)与显式依赖补充开关，不能修改规则。')
    return policy

def apply_policy(result,policy):
    validate_policy(policy)
    hits=result['hits'][:policy['top_k']];seed={h['entry_id'] for h in hits}
    if policy['expand_dependencies']:
        evidence=[p for p in result['evidence'] if any(r['seed_entry_id'] in seed for r in p['retrieved_by'])]
    else:evidence=[p for p in result['evidence'] if p['entry_id'] in seed]
    return {'hits':hits,'evidence':evidence,'status':result['status'],'cloud_calls':0}

def load_dataset(store=STORE):
    registration=store.setting('dataset')
    if not registration:raise ValueError('尚未登记外部评价集。')
    path=Path(registration['path']);raw=path.read_bytes()
    if sha256(raw).hexdigest()!=registration['sha256']:raise ValueError('评价集内容已变化，拒绝沿用旧冻结记录。')
    data=json.loads(raw);groups={};questions=set()
    for row in data['questions']:
        if row['question'] in questions:raise ValueError('评价集问题重复。')
        questions.add(row['question']);groups.setdefault(row['split'],set()).add(row['group'])
    for a in groups:
        for b in groups:
            if a!=b and groups[a]&groups[b]:raise ValueError('评价集条款组跨集合泄漏。')
    if not {'development','validation','final'}.issubset(groups):raise ValueError('缺少开发/验证/最终集合。')
    return data,registration['sha256']

def evaluate_row(row,result,policy):
    selected=apply_policy(result,policy);found={p['entry_id'] for p in selected['evidence']};hits={p['entry_id'] for p in selected['hits']}
    required=set(row['required_ids']);missing=sorted(required-found)
    status_ok=result['status']==row.get('status','RETRIEVED')
    return {'id':row['id'],'split':row['split'],'group':row['group'],'question':row['question'],
        'run_id':result['run_id'],'required_ids':sorted(required),'found_ids':sorted(found),'missing_ids':missing,
        'recall_at_5':len(required&hits)/len(required) if required else None,
        'evidence_recall':len(required&found)/len(required) if required else None,
        'complete':not missing and status_ok,'status_ok':status_ok,'status':result['status'],
        'engine':result['engine'],'elapsed_ms':result['elapsed_ms'],'cloud_calls':result['cloud_calls']}

def summarize(rows):
    def mean(key):
        values=[r[key] for r in rows if r[key] is not None]
        return sum(values)/len(values) if values else None
    return {'count':len(rows),'complete':sum(r['complete'] for r in rows),
        'complete_rate':sum(r['complete'] for r in rows)/len(rows) if rows else None,
        'recall_at_5':mean('recall_at_5'),'evidence_recall':mean('evidence_recall')}

def propose(development):
    """No validation/final input accepted by this finite proposer."""
    if any(r['split']!='development' for r in development):raise ValueError('提案器只能读取开发集。')
    misses=[r for r in development if r['missing_ids']]
    return {'policy':{'top_k':5,'expand_dependencies':bool(misses)},
        'diagnosis':'检索前五项未包含全部条件证据，启用已登记的条款依赖补充。' if misses else '没有开发集证据缺失，保持基线。',
        'feedback_ids':[r['id'] for r in misses],'mechanism':'DETERMINISTIC_WHITELIST_PROPOSER','cloud_calls':0}

def numeric_regression(dataset,bundle,snapshot):
    rows=[]
    for case in dataset['numeric_cases']:
        result=check_design(normalize_design(case['input']),bundle,snapshot)
        actual={r['id']:r['outcome'] for r in result['results']}
        rows.append({'id':case['id'],'actual':actual,'expected':case['expected'],'passed':actual==case['expected'],
            'formal_results':[r['formal_result'] for r in result['results']]})
    return {'count':len(rows),'passed':sum(r['passed'] for r in rows),'details':rows,
        'authorship':'ASSISTANT_DERIVED_MECHANICAL_BOUNDARIES','independent_human_review':False}

def run_experiment(task,service,rules,store=STORE):
    # Experimental comparisons must never inherit a previously activated policy.
    service.policy_enabled=False
    dataset,ds_hash=load_dataset(store);doc=dataset['document_id'];snapshot=service.chunks.load(doc);bundle=rules.bundle()
    if snapshot['revision']!=dataset['chunks_revision']:raise ValueError('评价集与切片版本不同。')
    if task['input']['dataset_sha256']!=ds_hash or task['input']['catalog_sha256']!=bundle['catalog_sha256']:raise ValueError('任务排队后评价集或规则版本变化。')
    checkpoint=deepcopy(task.get('output') or {})
    if checkpoint and checkpoint.get('checkpoint_sha256')!=digest({k:v for k,v in checkpoint.items() if k!='checkpoint_sha256'}):
        raise ValueError('实验恢复检查点摘要不一致。')
    checkpoint.setdefault('runs',{});checkpoint.setdefault('trace',[])
    rows=sorted(dataset['questions'],key=lambda r:('development','validation','final').index(r['split']))
    total=len(rows)*3;done=len(checkpoint['runs'])
    def save(stage):
        checkpoint['checkpoint_sha256']=digest({k:v for k,v in checkpoint.items() if k!='checkpoint_sha256'})
        store.progress(task['id'],stage,done,total,checkpoint)
    for split in ('development','validation','final'):
        if split!='development' and 'frozen' not in checkpoint:raise ValueError('必须先冻结候选策略。')
        for row in [r for r in rows if r['split']==split]:
            for engine in ('LEXICAL','HYBRID','LIGHTRAG'):
                key=row['id']+':'+engine
                if key in checkpoint['runs']:continue
                save('EVALUATE_'+split.upper())
                result=service.query(doc,row['question'],engine)
                if result['requested_engine']!=engine or (result['status']=='RETRIEVED' and result['engine']!=engine):raise ValueError('请求引擎发生降级，本次不能冒充原引擎评价。')
                checkpoint['runs'][key]=result;done+=1;save('EVALUATE_'+split.upper())
        if split=='development' and 'frozen' not in checkpoint:
            development=[evaluate_row(r,checkpoint['runs'][r['id']+':HYBRID'],BASE) for r in rows if r['split']=='development']
            proposal=propose(development)
            feedback=[]
            for row in development:
                if row['missing_ids']:
                    feedback.append(store.put('FEEDBACK',{'type':'MISSING_EVIDENCE','actor':'ASSISTANT_BENCHMARK',
                        'independent_human_review':False,'query_run_id':row['run_id'],'question':row['question'],
                        'actual_ids':row['found_ids'],'expected_ids':row['required_ids'],'source':'external frozen benchmark',
                        'dataset_sha256':ds_hash,'evidence_ids':row['missing_ids']})['id'])
            frozen=store.put('FROZEN_POLICY',{'proposal':proposal,'feedback_artifact_ids':feedback,
                'dataset_sha256':ds_hash,'chunks_revision':snapshot['revision'],'catalog_sha256':bundle['catalog_sha256'],
                'version':VERSION,'proposer_received':'DEVELOPMENT_ONLY'})
            checkpoint['frozen']=frozen
            checkpoint['trace'].extend(['OBSERVE','DIAGNOSE','PROPOSE','VALIDATE_WHITELIST','FREEZE'])
            save('FROZEN')
    frozen=checkpoint['frozen'];stored=store.artifact(frozen['id'])
    if stored['sha256']!=frozen['sha256']:raise ValueError('冻结策略内容变化。')
    policy=validate_policy(stored['body']['proposal']['policy']);evaluations={}
    for label,engine,p in [('BM25_RAW','LEXICAL',BASE),('HYBRID_EXPANDED','HYBRID',DEFAULT),
                           ('LIGHTRAG_EXPANDED','LIGHTRAG',DEFAULT),('CANDIDATE_POLICY','HYBRID',policy),('ABLATION_BASELINE','HYBRID',BASE)]:
        details=[evaluate_row(r,checkpoint['runs'][r['id']+':'+engine],p) for r in rows]
        evaluations[label]={'summary':summarize(details),'splits':{s:summarize([r for r in details if r['split']==s]) for s in ('development','validation','final')},'details':details}
    save('NUMERIC_REGRESSION')
    numeric=numeric_regression(dataset,bundle,rules.snapshot())
    before=evaluations['ABLATION_BASELINE'];after=evaluations['CANDIDATE_POLICY']
    nonregression=all(a['complete'] or not b['complete'] for a,b in zip(after['details'],before['details']))
    improved=all(after['splits'][s]['complete']>before['splits'][s]['complete'] for s in ('development','final'))
    heldout_ok=all(after['splits'][s]['complete_rate']>=.9 for s in ('validation','final'))
    gate=improved and nonregression and heldout_ok and numeric['count']>0 and numeric['count']==numeric['passed']
    if rules.bundle()['catalog_sha256']!=bundle['catalog_sha256'] or service.chunks.load(doc)['revision']!=snapshot['revision']:raise ValueError('实验期间来源版本变化。')
    prior=[r for r in store.artifacts('EXPERIMENT') if r['body']['dataset_sha256']==ds_hash]
    result={'version':VERSION,'task_id':task['id'],'policy':policy,'frozen_policy_id':frozen['id'],
        'frozen_sha256':frozen['sha256'],'dataset_sha256':ds_hash,'document_id':doc,'chunks_revision':snapshot['revision'],
        'catalog_sha256':bundle['catalog_sha256'],'evaluations':evaluations,'numeric_regression':numeric,
        'gate_passed':gate,'checks':{'new_group_improvement':improved,'no_regression':nonregression,'heldout_90pct':heldout_ok},
        'final_set_usage':'REPLAY' if prior else 'FIRST_EVALUATION_AFTER_FREEZE',
        'trace':checkpoint['trace']+['EVALUATE','REQUEST_ACTIVATION' if gate else 'REJECT'],
        'authorship':dataset['authorship'],'independent_human_review':False,'cloud_calls':0,
        'notice':'受控消融实验：现有主检索已支持依赖补充；本实验从关闭补充的基线学习重新开启，不代表超越现有完整系统，也不是LLM自主学习。'}
    artifact=store.put('EXPERIMENT',result)
    return {'experiment_id':artifact['id'],'gate_passed':gate,'cloud_calls':0}
