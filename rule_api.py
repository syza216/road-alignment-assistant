"""Bounded local rule library and explicitly human-submitted review actions."""
from typing import Literal
from fastapi import HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from document_api import model
from rule_schema import Strict,RuleBody
from rule_store import STORE,RuleConflict
from runtime_paths import SOURCE

class Event(Strict):
    expected_version:int=Field(ge=1)
    expected_content_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    action:Literal['VERIFY','ACTIVATE','DEACTIVATE','REVOKE','RETIRE']
    reviewer:str=Field(min_length=1,max_length=80)
    note:str=Field(min_length=3,max_length=1200)
    human_attestation:bool=False
    checked_cells:list[str]=Field(default_factory=list,max_length=20)
    checklist:dict[str,bool]=Field(default_factory=dict,max_length=4)

class Revision(Strict):
    expected_version:int=Field(ge=1)
    expected_content_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    revision_note:str=Field(min_length=3,max_length=1200)

class Empty(Strict):pass

def act(action):
    try:return action()
    except RuleConflict as error:raise HTTPException(409,str(error)) from error
    except KeyError:raise HTTPException(404,'规则或版本不存在。') from None
    except (ValueError,OSError) as error:raise HTTPException(422,str(error)[:1200]) from error

def install_rule_routes(app,store=STORE):
    @app.get('/rules')
    def page():return FileResponse(SOURCE/'static/rules.html')
    @app.get('/api/rules')
    def library():return act(store.bundle)
    @app.get('/api/rules/schema')
    def schema():return RuleBody.model_json_schema()
    @app.get('/api/rules/export')
    def export():return JSONResponse(act(store.bundle),headers={'Content-Disposition':'attachment; filename="source-bound-rules.json"'})
    @app.post('/api/rules/refresh-candidates')
    async def refresh(request:Request):
        await model(request,Empty)
        return await run_in_threadpool(lambda:act(lambda:{'published':store.build(),'summary':store.bundle()['summary'],'cloud_calls':0}))
    @app.get('/api/rules/{rule_id}')
    def detail(rule_id:str,version:int|None=None):return act(lambda:store.detail(rule_id,version))
    @app.get('/api/rules/{rule_id}/evidence')
    def evidence(rule_id:str,version:int|None=None):
        def read():
            record=store.detail(rule_id,version)
            return {'rule':record,'parents':store.evidence(record),
                    'same_source_version':record['source_current'],'cloud_calls':0}
        return act(read)
    @app.post('/api/rules/{rule_id}/events')
    async def event(rule_id:str,request:Request):
        data=await model(request,Event)
        return await run_in_threadpool(lambda:act(lambda:store.event(rule_id,data.model_dump())))
    @app.post('/api/rules/{rule_id}/revision')
    async def revise(rule_id:str,request:Request):
        data=await model(request,Revision)
        return await run_in_threadpool(lambda:act(lambda:store.revise_note(rule_id,data.expected_version,data.expected_content_sha256,data.revision_note)))
