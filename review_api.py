"""Human review and immutable stage-report endpoints for the local app."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from typing import Literal
import json
import re

from fastapi import HTTPException,Request
from fastapi.responses import FileResponse,HTMLResponse
from pydantic import BaseModel,ConfigDict,Field

from runtime_paths import RUNTIME,REPORTS
from evidence_search import fingerprint
from review_workflow import ReviewStore,ReviewError,ReviewConflict,review_state,formal_check
from review_report import render_review_report

STORE=ReviewStore(RUNTIME/'reviews')


class EmptyRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)


class ReviewAction(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    target: Literal['rule','drawing','conditions']
    action: Literal['CONFIRM','MARK_RECHECK']='CONFIRM'
    reviewer: str=Field(min_length=1,max_length=40)
    human_attestation: bool=False
    expected_revision: str=Field(min_length=64,max_length=64)
    expected_bindings: dict[str,str]
    checklist: dict[str,bool]=Field(default_factory=dict)
    actual_speed_kmh: int|None=None
    condition_basis: Literal['UNKNOWN','GENERAL_NORMAL','RESTRICTED']='UNKNOWN'
    source_kind: str=Field(default='',max_length=40)
    source_reference: str=Field(default='',max_length=1000)
    note: str=Field(default='',max_length=1000)


class ReviewDraft(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    reviewer: str=Field(default='',max_length=40)
    rule_note: str=Field(default='',max_length=1000)
    drawing_note: str=Field(default='',max_length=1000)
    condition_note: str=Field(default='',max_length=1000)
    actual_speed_kmh: int|None=None
    condition_basis: Literal['UNKNOWN','GENERAL_NORMAL','RESTRICTED']='UNKNOWN'
    source_kind: str=Field(default='',max_length=40)
    source_reference: str=Field(default='',max_length=1000)


def same_origin(request):
    origin=request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:9630','http://localhost:9630'):
        raise HTTPException(403,'仅接受本机工作台的操作。')


def source_integrity(card):
    try:
        record=json.loads((RUNTIME/'review-source.json').read_text(encoding='utf-8'))
        return sha256(Path(record['standard_source_file']).read_bytes()).hexdigest()==card['source']['sha256']
    except (OSError,ValueError,KeyError):return False


def install_review_routes(app,load_case,load_rule):
    def context():
        case,config=load_case();card=load_rule(config)
        return case,card,review_state(STORE,case,card,source_integrity(card))

    @app.get('/api/review/status')
    def get_review_status():
        case,card,state=context()
        return {'case_title':case['title'],'candidate_rule':card,'review':state,
                'formal_check':formal_check(case,card,state),
                'scope_notice':'人工记录只用于本原型的半径单项核对；未认证填写人的身份。'}

    @app.post('/api/review/draft')
    def save_review_draft(payload:ReviewDraft,request:Request):
        same_origin(request)
        return STORE.save_draft(payload.model_dump())

    @app.post('/api/review/events')
    def add_review_event(payload:ReviewAction,request:Request):
        same_origin(request)
        case,card,state=context()
        if payload.action=='CONFIRM' and not state['source_integrity']:
            raise HTTPException(409,'规范原件校核未通过，保留草稿后检查来源。')
        try:event=STORE.append(payload.model_dump(),case,card)
        except ReviewConflict as error:raise HTTPException(409,str(error)) from None
        except ReviewError as error:raise HTTPException(422,str(error)) from None
        return {'event':event,'review':context()[2]}

    @app.post('/api/review/check')
    def actual_condition_check(payload:EmptyRequest,request:Request):
        same_origin(request);case,card,state=context()
        return formal_check(case,card,state)

    @app.post('/api/review/reports')
    def create_review_report(payload:EmptyRequest,request:Request):
        same_origin(request);case,card,state=context()
        report={'report_id':uuid4().hex,'created_at':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
                'case':{k:v for k,v in case.items() if k not in ('route_segments','label_evidence')},
                'candidate_rule':card,'review':state,'formal_check':formal_check(case,card,state),
                'cloud_calls':0,'purpose':'Personal course stage report; single-parameter scope only.'}
        report['content_sha256']=fingerprint(report)
        folder=REPORTS/'review-stage';folder.mkdir(exist_ok=True)
        (folder/(report['report_id']+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        (folder/(report['report_id']+'.html')).write_text(render_review_report(report),encoding='utf-8')
        return {'report_id':report['report_id'],'result':report['formal_check']['result'],
                'view_url':'/api/review/reports/'+report['report_id'],
                'download_url':'/api/review/reports/'+report['report_id']+'/export',
                'data_url':'/api/review/reports/'+report['report_id']+'/data',
                'review_revision':state['revision']}

    def report_file(report_id,suffix):
        if not re.fullmatch(r'[0-9a-f]{32}',report_id):raise HTTPException(404,'没有找到报告。')
        path=REPORTS/'review-stage'/(report_id+suffix)
        if not path.is_file():raise HTTPException(404,'没有找到报告。')
        return path

    @app.get('/api/review/reports/{report_id}')
    def view_report(report_id:str):
        return HTMLResponse(render_review_report(report_snapshot(report_id)))

    def report_snapshot(report_id):
        try:
            report=json.loads(report_file(report_id,'.json').read_text(encoding='utf-8'))
            content={k:v for k,v in report.items() if k!='content_sha256'}
            if report['report_id']!=report_id or fingerprint(content)!=report['content_sha256']:
                raise ValueError('报告资料校验不通过。')
            return report
        except (OSError,ValueError,KeyError,TypeError) as error:
            raise HTTPException(409,'报告资料校验不通过。') from error

    @app.get('/api/review/reports/{report_id}/export')
    def download_report(report_id:str):
        return HTMLResponse(render_review_report(report_snapshot(report_id)),
                            headers={'Content-Disposition':'attachment; filename="CAD-review-'+report_id[:8]+'.html"'})

    @app.get('/api/review/reports/{report_id}/data')
    def report_data(report_id:str):
        return FileResponse(report_file(report_id,'.json'),media_type='application/json',filename='CAD-stage-review-'+report_id[:8]+'.json')
