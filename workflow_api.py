"""Local report center, policy experiments and durable task controls."""
from typing import Literal
from fastapi import Request,HTTPException
from app_ui import render_page,redirect_page,report_navigation
from fastapi.responses import JSONResponse,HTMLResponse
from pydantic import Field
from html import escape
import json
from design_schema import StrictModel
from project_api import payload,safe_action,STORE as PROJECTS,project_status,RemoveRecord,RemoveBatch
from rule_store import STORE as RULES
from workflow_store import STORE
from audit_service import replay
from course_assessment import assess
from policy_lab import load_dataset,apply_policy,DEFAULT
from workflow_worker import enqueue,notify,start,stop,cancel_task
from evaluation_dataset import register as register_dataset, summary as dataset_summary, export as export_evaluation, MAX_BYTES

class Empty(StrictModel):pass
class DatasetImport(StrictModel):
    filename:str=Field(min_length=1,max_length=180)
    content:str=Field(min_length=1,max_length=MAX_BYTES)
class ExperimentRequest(StrictModel):
    include_lightrag:bool=False
class Activation(StrictModel):
    candidate_id:str=Field(min_length=1,max_length=40)
    expected_id:str=Field(min_length=1,max_length=40)
    actor:str=Field(min_length=1,max_length=80)
    note:str=Field(min_length=1,max_length=1200)
    human_attestation:bool=False
    rollback:bool=False
class IndexTask(StrictModel):
    document_id:str=Field(pattern=r'^doc-[a-f0-9]{24}$')
    kind:Literal['EMBEDDING','GRAPH']
class Feedback(StrictModel):
    query_run_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    type:Literal['MISSING_EVIDENCE','WRONG_METRIC','MISSING_CONDITION','VERSION_MIX','CITATION_ERROR','TABLE_COLUMN','THRESHOLD_ERROR','CAD_OBJECT_ERROR']
    expected_ids:list[str]=Field(default_factory=list,max_length=35)
    actor:str=Field(min_length=1,max_length=80)
    note:str=Field(min_length=1,max_length=1200)
class PolicyQuery(StrictModel):
    document_id:str=Field(pattern=r'^doc-[a-f0-9]{24}$')
    question:str=Field(min_length=1,max_length=600)

def install_workflow_routes(app):
    app.router.add_event_handler('startup',start);app.router.add_event_handler('shutdown',stop)
    from document_api import STORE as documents
    from knowledge_store import ChunkStore
    from rag_service import RetrievalService
    service=RetrievalService(ChunkStore(documents))
    def require_chunks(document_id):
        try:snapshot=service.chunks.load(document_id)
        except OSError:raise ValueError('规范切片文件无法读取，请在规范资料页检查文件或重新导入。') from None
        if snapshot is None:raise ValueError('该规范还没有可用切片，请先在规范资料页完成整理和切片。')
        return snapshot
    @app.get('/experiments')
    @app.get('/reports')
    def page():return render_page('workflows.html')
    @app.get('/tasks')
    def tasks_page(request:Request):return redirect_page(request,'/experiments')
    @app.get('/api/workflows/status')
    def status():
        def action():
            events=STORE.events();registration=STORE.setting('dataset')
            dataset=None;dataset_error=None
            if registration:
                try:
                    data,fingerprint=load_dataset()
                    snapshot=service.chunks.load(data['document_id'])
                    from evaluation_dataset import validate_dataset
                    if snapshot is None:raise ValueError('请先导入评价集对应的规范切片。')
                    validate_dataset(data,snapshot)
                    dataset=dataset_summary(data,fingerprint,registration.get('filename','evaluation.json'))
                except (ValueError,KeyError,OSError) as error:dataset_error=str(error)
            return {'active':STORE.setting('active','BASELINE'),'tasks':STORE.tasks(),
                'experiments':[{'id':a['id'],'created':a['created'],'sha256':a['sha256'],
                    **{k:a['body'][k] for k in ('gate_passed','checks','final_set_usage','policy')}} for a in STORE.artifacts('EXPERIMENT')],
                'feedback_count':len(STORE.artifacts('FEEDBACK')),'events':events,'dataset':bool(dataset),
                'dataset_info':dataset,'dataset_error':dataset_error,
                'cloud_calls':0,'notice':'策略实验只影响证据补充，不修改数值规则；主规范检索默认保留依赖补充。'}
        return safe_action(action)
    @app.post('/api/workflows/dataset')
    async def import_dataset(request:Request):
        data=await payload(request,DatasetImport)
        return safe_action(lambda:register_dataset(data.content,data.filename,service.chunks,STORE))
    @app.get('/api/workflows/dataset/export')
    def export_dataset():
        data=safe_action(lambda:export_evaluation(STORE))
        return JSONResponse(data,headers={'Content-Disposition':'attachment; filename="retrieval-evaluation.json"'})
    @app.get('/api/workflows/artifacts/{identity}')
    def artifact(identity:str):return safe_action(lambda:STORE.artifact(identity))
    @app.post('/api/workflows/experiments')
    async def experiment(request:Request):
        request_data=await payload(request,ExperimentRequest)
        def action():
            from evaluation_dataset import validate_dataset
            data,hash_=load_dataset();snapshot=require_chunks(data['document_id'])
            validate_dataset(data,snapshot)
            from semantic_index import model_info
            try:
                info=model_info();service.index.load(data['document_id'],snapshot,info)
                if request_data.include_lightrag:service.adapter.load(snapshot)
            except (OSError,RuntimeError) as error:
                raise HTTPException(503,'本地向量服务或所选索引未就绪。请按安装说明启动向量服务并准备索引；已有实验结果仍可查看。') from error
            return enqueue('EXPERIMENT',{'dataset_sha256':hash_,'catalog_sha256':RULES.bundle()['catalog_sha256'],
                                        'include_lightrag':request_data.include_lightrag})
        return safe_action(action)
    @app.post('/api/workflows/index')
    async def index(request:Request):
        data=await payload(request,IndexTask)
        return safe_action(lambda:enqueue(data.kind,{'document_id':data.document_id,'chunks_revision':require_chunks(data.document_id)['revision']}))
    @app.post('/api/workflows/tasks/{identity}/{action}')
    async def task_action(identity:str,action:str,request:Request):
        await payload(request,Empty)
        if action not in ('cancel','resume'):raise HTTPException(404,'未知操作。')
        result=safe_action(lambda:cancel_task(identity) if action=='cancel' else STORE.resume(identity));notify();return result
    @app.post('/api/workflows/activate')
    async def activate(request:Request):
        data=await payload(request,Activation)
        def action():
            if not data.rollback and data.candidate_id!='BASELINE':
                candidate=STORE.artifact(data.candidate_id)['body']
                if candidate['catalog_sha256']!=RULES.bundle()['catalog_sha256'] or candidate['chunks_revision']!=require_chunks(candidate['document_id'])['revision']:
                    raise ValueError('策略评价对应来源已变化，需重新评价。')
            return STORE.activate(**data.model_dump(exclude={'human_attestation'}),attested=data.human_attestation)
        return safe_action(action)
    @app.post('/api/workflows/feedback')
    async def feedback(request:Request):
        data=await payload(request,Feedback)
        def action():
            result=service.run(data.query_run_id);snapshot=require_chunks(result['document_id'])
            if not set(data.expected_ids).issubset({p['entry_id'] for p in snapshot['parents']}):raise ValueError('反馈引用包含未知证据编号。')
            return STORE.put('FEEDBACK',data.model_dump()|{'question':result['question'],'chunks_revision':result['chunks_revision'],
                'actual_ids':[p['entry_id'] for p in result['evidence']], 'source_run_sha256':__import__('design_schema').digest(result),
                'handling':'仅登记；阈值/对象/来源错误必须回到原资料复核，策略实验不会自动修正规则。'})
        return safe_action(action)
    @app.post('/api/workflows/policy-query')
    async def policy_query(request:Request):
        from starlette.concurrency import run_in_threadpool
        data=await payload(request,PolicyQuery)
        def action():
            active=STORE.setting('active','BASELINE');policy=DEFAULT
            if active!='BASELINE':
                record=STORE.artifact(active)['body']
                if record['chunks_revision']!=require_chunks(data.document_id)['revision']:raise ValueError('活动策略来源过期。')
                policy=record['policy']
            result=service.query(data.document_id,data.question,'HYBRID')
            return STORE.put('POLICY_QUERY',{'query_run_id':result['run_id'],'question':data.question,'active':active,
                'policy':policy,'result':apply_policy(result,policy),'cloud_calls':0})
        return await run_in_threadpool(lambda:safe_action(action))
    @app.get('/api/report-center')
    def reports(project: str | None = None):
        def action():
            rows=[]
            projects={}
            for check in PROJECTS.report_list(project):
                pid=check['project_id']
                if pid not in projects:projects[pid]=project_status(PROJECTS.get(pid,all_checks=True),PROJECTS)
                p=projects[pid]
                report=PROJECTS.report(check['id'])
                current=next(c['current'] for c in p['checks'] if c['id']==check['id'])
                assessment = assess(report)
                rows.append(check|{'current':current,'summary':report['summary'],
                      'replayable':'replay_input' in report,'formal_summary':report.get('formal_summary'),
                      'reference_summary':report.get('reference_summary'),
                      'course_summary':assessment['summary'], 'assessment_summary':assessment['summary_items'],
                      'assessment_summary_text':assessment['summary_text']})
            return {'reports':sorted(rows,key=lambda r:r['created_at'],reverse=True),'cloud_calls':0}
        return safe_action(action)
    @app.post('/api/report-center/remove-batch')
    async def remove_reports(request:Request):
        data=await payload(request,RemoveBatch)
        return safe_action(lambda:PROJECTS.remove_reports([item.model_dump() for item in data.items]))
    @app.post('/api/report-center/{identity}/remove')
    async def remove_report(identity:str,request:Request):
        data=await payload(request,RemoveRecord)
        return safe_action(lambda:PROJECTS.remove_report(identity,data.expected_group))
    @app.post('/api/report-center/removed/{batch}/restore')
    async def restore_report(batch:str,request:Request):
        await payload(request,Empty)
        return safe_action(lambda:PROJECTS.restore_list('report',batch))
    @app.post('/api/report-center/{identity}/replay')
    async def replay_report(identity:str,request:Request):
        await payload(request,Empty)
        return safe_action(lambda:STORE.put('REPLAY',replay(PROJECTS.report(identity))))
    @app.get('/api/workflows/experiments/{identity}/report')
    def experiment_report(identity:str):
        from retrieval_metrics import metrics
        a=safe_action(lambda:STORE.artifact(identity))
        if a['kind']!='EXPERIMENT':raise HTTPException(404,'不是实验报告。')
        b=a['body'];rows=''
        for name,item in b['evaluations'].items():
            s=metrics(item['details'])
            percent=lambda x:'—' if x is None else f'{x:.1%}'
            complete=f"{s['complete_evidence_numerator']}/{s['complete_evidence_denominator']} ({percent(s['complete_evidence_rate'])})"
            refused=f"{s['refusal_numerator']}/{s['refusal_denominator']} ({percent(s['out_of_scope_refusal_rate'])})"
            rows+='<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in (name,s['total_questions'],percent(s['direct_recall_macro']),percent(s['evidence_recall_macro']),complete,refused))+'</tr>'
        return HTMLResponse(report_navigation('<!doctype html><meta charset="utf-8"><title>检索与策略实验报告</title><style>body{font:16px/1.65 sans-serif;max-width:1100px;margin:35px auto;padding:20px}td,th{padding:10px;border:1px solid #ccd}table{border-collapse:collapse}pre{white-space:pre-wrap;overflow-wrap:anywhere}@media print{button{display:none}}</style><div class="toolbar"><a href="/experiments">← 返回改进实验</a></div><h1>检索与策略实验报告</h1><p>'+escape(b['notice'])+'</p><p>标签：助手整理，未独立人工复核。冻结摘要：'+escape(b['frozen_sha256'])+'</p><table><tr><th>方法</th><th>问题数</th><th>Recall@5</th><th>证据召回</th><th>范围内证据完整</th><th>范围外拒答</th></tr>'+rows+'</table><p>直接召回与证据完整率只统计范围内问题；范围外拒答单列分母。候选从开发集反馈生成，验证与最终集分别评估。</p><p>启用门槛：'+str(b['gate_passed'])+'；数值边界通过 '+str(b['numeric_regression']['passed'])+'/'+str(b['numeric_regression']['count'])+'</p><details><summary>完整结果与追踪记录</summary><pre>'+escape(json.dumps(b,ensure_ascii=False,indent=2))+'</pre></details>'))
