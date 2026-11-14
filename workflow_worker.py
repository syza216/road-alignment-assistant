"""One local worker; checkpoints persist, recovery never silently starts jobs."""
import threading
from workflow_store import STORE

_wake=threading.Event();_stop=threading.Event();_thread=None

def notify():_wake.set()

def enqueue(kind,payload):
    task=STORE.submit(kind,payload);notify();return task

def execute(task,store=STORE):
    kind=task['kind'];data=task['input'];identity=task['id']
    if kind=='EXPERIMENT':
        from policy_lab import run_experiment
        from document_api import STORE as documents
        from knowledge_store import ChunkStore
        from rag_service import RetrievalService
        from rule_store import STORE as rules
        return run_experiment(task,RetrievalService(ChunkStore(documents)),rules,store)
    if kind in ('EMBEDDING','GRAPH'):
        from document_api import STORE as documents
        from knowledge_store import ChunkStore
        from semantic_index import SemanticIndex,model_info
        from lightrag_adapter import LightRAGAdapter
        chunks=ChunkStore(documents);snapshot=chunks.load(data['document_id'])
        if snapshot['revision']!=data['chunks_revision']:raise ValueError('切片版本变化，请创建新任务。')
        store.progress(identity,kind,0,1)
        result=(SemanticIndex(chunks).build(data['document_id'],progress=lambda d,t:store.progress(identity,kind,d,t))
            if kind=='EMBEDDING' else LightRAGAdapter().build(snapshot,model_info()))
        return {'index_id':result['index_id'],'cloud_calls':0}
    if kind=='PDF_PARSE':
        from document_store import DocumentStore
        from document_worker import execute as parse
        documents=DocumentStore(data['root']);job=documents.run(data['run_id'])
        if documents.get(job['document_id'])['sha256']!=data['source_sha256']:raise ValueError('PDF版本已变化。')
        parse(documents,data['run_id'],progress=lambda d,t:store.progress(identity,'PDF_PAGE',d,t))
        result=documents.run(data['run_id'])
        if result['status']!='COMPLETED':raise RuntimeError('PDF部分页面解析失败；已完成页保留，请在规范页重试失败页。')
        return {'run_id':data['run_id'],'done':result['done'],'cloud_calls':0}
    if kind in ('CAD_PREPARE','CAD_EXTRACT'):
        from cad_store import CadStore
        from cad_worker import prepare,geometry
        cad=CadStore(data['root']);store.progress(identity,kind,0,1)
        drawing=cad.get(data['id'] if kind=='CAD_PREPARE' else cad.geometry_job(data['id'])['drawing_id'])
        if drawing['source_sha256']!=data['source_sha256']:raise ValueError('CAD来源版本变化。')
        (prepare if kind=='CAD_PREPARE' else geometry)(cad,data['id'])
        record=cad.get(data['id']) if kind=='CAD_PREPARE' else cad.geometry_job(data['id'])
        if record['status'] in ('FAILED','INTERRUPTED'):raise RuntimeError(record.get('error') or 'CAD任务失败。')
        # Cancellation is observed after atomic conversion/extraction, never mid-file.
        store.progress(identity,kind,1,1,{'id':data['id'],'cloud_calls':0})
        return {'id':data['id'],'cloud_calls':0}
    raise ValueError('不支持的后台任务类型。')

def loop():
    while not _stop.is_set():
        task=STORE.claim()
        if task is None:_wake.wait(1);_wake.clear();continue
        try:STORE.finish(task['id'],'COMPLETED',execute(task))
        except InterruptedError as error:STORE.finish(task['id'],'CANCELLED',error=str(error))
        except Exception as error:STORE.finish(task['id'],'ERROR',error=f'{type(error).__name__}: {error}'[:1600])

def start():
    global _thread
    if _thread and _thread.is_alive():return
    STORE.recover();_stop.clear();_thread=threading.Thread(target=loop,daemon=True,name='cad-local-worker');_thread.start()

def stop():_stop.set();_wake.set()

def cancel_task(identity):
    task=STORE.task(identity);result=STORE.cancel(identity)
    if task['status']=='QUEUED':
        data=task['input']
        if task['kind']=='PDF_PARSE':
            from document_store import DocumentStore
            DocumentStore(data['root']).process(data['run_id'],status='INTERRUPTED',error='排队任务已取消。')
        elif task['kind'] in ('CAD_PREPARE','CAD_EXTRACT'):
            from cad_store import CadStore
            cad=CadStore(data['root'])
            if task['kind']=='CAD_PREPARE':cad.process(data['id'],status='INTERRUPTED',error='排队任务已取消。')
            else:cad.geometry_process(data['id'],status='INTERRUPTED',error='排队任务已取消。')
    return result
