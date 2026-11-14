"""Measured, deterministic strategy-layer iterations on frozen retrieval runs.

State: selected bounded policy and measured missing evidence.
Action: increase retained top-k, then include registered dependencies.
Feedback: assistant-authored development labels; never normative authority.
Selection: development gain and no validation regression.
Rollback: rejected proposal restores the previous experimental policy.
No model weights, numeric rules or production strategy are modified.
"""
from copy import deepcopy
from policy_lab import evaluate_row,validate_policy
from retrieval_metrics import metrics
from design_schema import digest

VERSION='bounded-strategy-iterations-1'

def evaluate(questions,runs,policy):
    details=[evaluate_row(q,runs[q['id']],policy) for q in questions]
    return {'metrics':metrics(details),'direct_recall_k':policy['top_k'],'details':details}

def score(result):
    m=result['metrics']
    return (m['complete_evidence_rate'] or 0.,m['evidence_recall_macro'] or 0.)

def next_policy(current,development):
    if any(r['split']!='development' for r in development['details']):
        raise ValueError('提案器只接受开发集反馈。')
    if all(r['complete'] for r in development['details']):return None
    if current['top_k']<5:return current|{'top_k':min(5,current['top_k']+2)}
    if not current['expand_dependencies']:return current|{'expand_dependencies':True}
    return None

def run_rounds(questions,runs,store):
    if any(q['split'] not in ('development','validation') for q in questions):
        raise ValueError('策略选择不得读取最终留出集。')
    dev=[q for q in questions if q['split']=='development'];val=[q for q in questions if q['split']=='validation']
    if not dev or not val:raise ValueError('需要开发集与独立条款组验证集。')
    if {q['group'] for q in dev}&{q['group'] for q in val}:raise ValueError('开发和验证条款组重叠。')
    for q in questions:
        r=runs[q['id']]
        if r['question']!=q['question'] or r['engine']!='HYBRID':raise ValueError('冻结检索结果与问题或引擎不符。')
    current={'top_k':1,'expand_dependencies':False}
    state={'policy':current,'development':evaluate(dev,runs,current),'validation':evaluate(val,runs,current)}
    history=[{'round':0,'action':'BASELINE','selected':True,**deepcopy(state)}]
    records=[]
    for turn in range(1,4):
        proposal=next_policy(current,state['development'])
        if proposal is None:break
        validate_policy(proposal);before=deepcopy(state)
        candidate={'policy':proposal,'development':evaluate(dev,runs,proposal),'validation':evaluate(val,runs,proposal)}
        selected=score(candidate['development'])>score(before['development']) and score(candidate['validation'])>=score(before['validation'])
        feedback=[{'id':r['id'],'missing_ids':r['missing_ids']} for r in before['development']['details'] if r['missing_ids']]
        event={'round':turn,'action':'INCREASE_TOP_K' if proposal['top_k']!=current['top_k'] else 'EXPAND_DEPENDENCIES',
            'selected':selected,'prior_policy':current,'feedback':feedback,**deepcopy(candidate)}
        if selected:state=candidate;current=proposal
        event['selected_policy']=deepcopy(current)
        records.append(store.put('STRATEGY_ITERATION',event)['id']);history.append(event)
        if not selected:break
    freeze=store.put('ITERATED_POLICY_FREEZE',{'version':VERSION,'policy':current,'iteration_ids':records,
        'development_question_ids':[q['id'] for q in dev],'validation_question_ids':[q['id'] for q in val],
        'dataset_sha256':digest(questions),'runs_sha256':digest(runs),'scope':'EXPERIMENT_ONLY','cloud_calls':0})
    # Explicit fault-injection test: removing dependencies must not silently replace a better state.
    bad={'top_k':1,'expand_dependencies':False};bad_eval=evaluate(dev,runs,bad)
    rejected=score(bad_eval)<score(state['development'])
    rollback={'action':'ROLLBACK_REHEARSAL','injected_policy':bad,'injected_metrics':bad_eval['metrics'],
        'regression_detected':rejected,'restored_policy':current if rejected else bad,'production_changed':False,
        'reason':'故障注入：降低top-k并去掉附注；仅实验工作区，依据真实指标回退。'}
    rollback_id=store.put('STRATEGY_ROLLBACK_REHEARSAL',rollback)['id']
    result={'version':VERSION,'iterations':history,'iteration_count':len(history)-1,'frozen':freeze,
        'rollback':rollback,'rollback_id':rollback_id,'cloud_calls':0,'independent_human_review':False,
        'mechanism':'DETERMINISTIC_WHITELIST_PROPOSER','retrieval_mode':'FROZEN_RAW_RUN_REPLAY',
        'notice':'基于冻结混合检索结果的策略层实验；top-k表示保留前k项，附注来自已登记关系。基线人为从k=1开始，不代表超过现有k=5且已扩展的完整系统；不是LLM自主学习或权重训练。'}
    return result
