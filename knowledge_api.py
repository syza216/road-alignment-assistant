"""Read-only index status, bounded local queries and immutable run exports."""
from fastapi import HTTPException,Request
from app_ui import redirect_page
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from document_api import STORE,act,model
from knowledge_store import ChunkStore
from rag_service import RetrievalService
from runtime_paths import RUNTIME
from reference_library import ReferenceChunks
from issue_library import IssueChunks

class Query(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    question:str=Field(min_length=1,max_length=600)
    engine:Literal['HYBRID','LEXICAL','VECTOR','LIGHTRAG']='HYBRID'
    scope:Literal['CORE','SUPPLEMENT','CASES']='CORE'

def install_knowledge_routes(app):
    service=RetrievalService(ChunkStore(STORE))
    reference=RetrievalService(ReferenceChunks(STORE),reference=True)
    issues=RetrievalService(IssueChunks(STORE),root=RUNTIME/'knowledge/issues',reference=True)
    services={'CORE':service,'SUPPLEMENT':reference,'CASES':issues}
    @app.get('/knowledge')
    def page(request:Request):return redirect_page(request,'/documents',tab='search')
    @app.get('/api/knowledge/{document_id}/status')
    def status(document_id:str,scope:Literal['CORE','SUPPLEMENT','CASES']='CORE'):
        return act(lambda:services[scope].status(document_id))
    @app.get('/api/knowledge/{document_id}/history')
    def history(document_id:str,scope:Literal['CORE','SUPPLEMENT','CASES']='CORE'):
        return act(lambda:{'runs':services[scope].history(document_id)})
    @app.post('/api/knowledge/{document_id}/query')
    async def query(document_id:str,request:Request):
        data=await model(request,Query)
        try:return await run_in_threadpool(lambda:act(lambda:services[data.scope].query(document_id,data.question,data.engine)))
        except (RuntimeError,TimeoutError) as error:raise HTTPException(503,str(error)[:1200]) from error
    @app.get('/api/knowledge-runs/{run_id}')
    def run(run_id:str):
        if len(run_id)!=32 or any(c not in '0123456789abcdef' for c in run_id):raise HTTPException(404,'检索记录不存在。')
        for reader in (service,issues):
            if not reader.database.is_file():continue
            try:return reader.run(run_id)
            except KeyError:pass
        raise HTTPException(404,'检索记录不存在。')
    @app.get('/api/knowledge-runs/{run_id}/export')
    def export(run_id:str):
        return JSONResponse(run(run_id),headers={'Content-Disposition':'attachment; filename="retrieval-evidence.json"'})
