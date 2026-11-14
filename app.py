"""Loopback-only attribute inspection API and local frontend."""
from pathlib import Path
from uuid import uuid4
import json
import re
from functools import lru_cache
from hashlib import sha256
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from cad_reader import DrawingError, read_drawing
from runtime_paths import SOURCE, RUNTIME, UPLOADS, REPORTS, prepare_runtime
from route_case import build_route_case
from rule_engine import evaluate_curve, validate_rule
from evidence_search import search, fingerprint, within_scope
from explanation import (provider_status, make_payload, call_deepseek, validate_response,
                         local_summary, model_config, consent_valid, ExplanationError, POLICY)
from economy import answer_with_budget,BudgetError
from review_api import install_review_routes
from course_api import install_course_routes
from project_api import install_project_routes
from document_api import install_document_routes
from knowledge_api import install_knowledge_routes
from rule_api import install_rule_routes
from cad_api import install_cad_routes

prepare_runtime()
app = FastAPI(title='CAD 参数工作台', docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
MAX_BYTES = 32 * 1024 * 1024


@app.get('/')
def index():
    return RedirectResponse('/start', status_code=307)


@app.get('/start')
def fresh_start():
    return FileResponse(SOURCE / 'static/start.html')


@app.get('/legacy-case')
def legacy_case():
    return FileResponse(SOURCE / 'static/index.html')


@app.get('/guide')
def guide():
    return FileResponse(SOURCE / 'static/guide.html')


@app.get('/api/health')
def health():
    return {'status': 'ok', 'stage': 'CAD_ATTRIBUTE_INSPECTION', 'version': '0.16.0',
            'capabilities':['CAD_ATTRIBUTES','ROUTE_EVIDENCE','RADIUS_CONDITIONAL_DEMO','CANDIDATE_EVIDENCE_QA','HUMAN_REVIEW','READABLE_STAGE_REPORT','COURSE_MULTI_METRIC_SIMULATION','LOCAL_CONTROLLED_STRATEGY_ADAPTATION','VERSIONED_PROJECT_DATA','JSON_V1_V2_CSV_CAD_NORMALIZATION','PDF_REGISTRY','PAGE_BLOCKS','LOCAL_OCR','MINERU_BASIC_ADAPTER','PDF_CORRECTION_HISTORY','SOURCE_PINNED_COURSE_CORPUS','SEMANTIC_CHUNKS','DEPENDENCY_EVIDENCE_PACKS'],
            'compliance_implemented': False, 'conditional_comparison_implemented':True,
            'formal_check_implemented':True,'formal_conclusions_require_human_records':True,
            'knowledge_retrieval':['BGE_M3_COSINE','BM25','RRF_60','LIGHTRAG_1_5_8_CUSTOM_KG'],
            'reference_supplement':'SOURCE_PINNED_SUPERELEVATION_REFERENCE',
            'rule_library':'M4_SOURCE_BOUND_VERSIONED_RULES',
            'cad_workbench':['DWG_COPY_CONVERSION','WCS_LINE_ARC_BULGE','LIMITED_BLOCK_PATHS','ENDPOINT_GRAPH','VERSIONED_SELECTION_IMPORT'],
            'external_model_required': False}


@app.post('/api/drawings')
async def upload(request: Request, filename: str = 'drawing.dxf'):
    origin = request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:9630', 'http://localhost:9630'):
        raise HTTPException(403, '仅接受本机工作台的上传。')
    # Content-Type is intentionally not multipart: bounded streaming avoids temp
    # files in the Windows profile and avoids an extra upload dependency.
    if not filename.lower().endswith('.dxf'):
        raise HTTPException(415, '当前支持 DXF。DWG 请先在 CAD 软件中另存为 DXF。')
    safe_name = Path(filename.replace('\\', '/')).name[:160]
    size = 0
    chunks = []
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BYTES:
            raise HTTPException(413, '文件超过 32 MB，请导出局部 DXF 后重试。')
        chunks.append(chunk)
    if size == 0:
        raise HTTPException(400, '文件是空的，请选择一份 DXF。')
    drawing_id = uuid4().hex
    target = UPLOADS / (drawing_id + '.dxf')
    target.write_bytes(b''.join(chunks))
    try:
        result = await run_in_threadpool(read_drawing, target, safe_name)
    except DrawingError as error:
        # Keep the upload for diagnosis; original data is never overwritten.
        raise HTTPException(422, str(error)) from error
    except Exception:
        raise HTTPException(422, '这份 DXF 含暂不支持或损坏的数据，请用 CAD 重新导出后重试。')
    result['drawing_id'] = drawing_id
    (REPORTS / (drawing_id + '.json')).write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    return JSONResponse(result)


@app.get('/api/drawings/{drawing_id}/export')
def export(drawing_id: str):
    if not re.fullmatch(r'[0-9a-f]{32}', drawing_id):
        raise HTTPException(404, '没有找到这次读取记录。')
    path = REPORTS / (drawing_id + '.json')
    if not path.is_file():
        raise HTTPException(404, '没有找到这次读取记录。')
    return FileResponse(path, media_type='application/json',
                        filename='CAD-attributes-' + drawing_id[:8] + '.json')


def configured_case():
    try:
        return json.loads((RUNTIME/'case-config.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        raise HTTPException(404, '尚未配置真实主案例，仍可使用下方 DXF 属性读取。')


@lru_cache(maxsize=2)
def cached_case(filename, expected_sha, layer, modified_ns):
    path = Path(filename)
    if sha256(path.read_bytes()).hexdigest() != expected_sha:
        raise HTTPException(409, '主案例副本已变化，需重新登记来源后再分析。')
    return build_route_case(path, layer)


def load_case():
    config = configured_case()
    path = Path(config['case_file'])
    try:
        result = cached_case(str(path),config['case_sha256'],config['route_layer'],path.stat().st_mtime_ns)
    except (OSError,ValueError) as error:
        raise HTTPException(422, '主案例读取失败，请核对本地案例副本。') from error
    return result, config


def load_rule(config):
    try:
        card = json.loads(Path(config['rule_file']).read_text(encoding='utf-8'))
        validate_rule(card)
        return card
    except (OSError,ValueError,KeyError,TypeError) as error:
        raise HTTPException(422, '候选规则不存在或记录不完整，暂不能核对。') from error


@app.get('/api/main-case')
def main_case():
    case, config = load_case()
    return {'case':case,'rule':load_rule(config),'mode':'SCENARIO_ONLY'}


@app.get('/api/evidence/{pdf_page}')
def evidence_page(pdf_page: int):
    if pdf_page not in (41,42,43):
        raise HTTPException(404, '本阶段仅整理了第 41～43 页的原文依据。')
    config = configured_case()
    path = Path(config['evidence_directory'])/f'pdf-{pdf_page:03d}.png'
    if not path.is_file():
        raise HTTPException(404, '本地原文页面暂不可用。')
    return FileResponse(path,media_type='image/png')


class ScenarioRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    design_speed_kmh: int | None = Field(default=None,strict=True)
    mode: Literal['scenario'] = 'scenario'


@app.post('/api/main-case/check')
def check_main_case(payload: ScenarioRequest, request: Request):
    origin = request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:9630', 'http://localhost:9630'):
        raise HTTPException(403, '仅接受本机工作台的核对请求。')
    case, config = load_case()
    card = load_rule(config)
    speed = payload.design_speed_kmh
    if speed is not None and str(speed) not in card['thresholds_m_by_speed_kmh']:
        raise HTTPException(422, '请选择规范表格中的设计速度。')
    results = [evaluate_curve(curve,card,speed) for curve in case['curves']]
    report_id = uuid4().hex
    report = {'schema_version':1,'report_id':report_id,'report_type':'CONDITIONAL_RADIUS_DEMO',
              'created_at':datetime.now().astimezone().isoformat(timespec='seconds'),
              'case_title':case['title'],'source':case['source'],
              'original_dwg':config.get('original_dwg'),
              'actual_design_conditions':{'design_speed_kmh':None,'normal_conditions_confirmed':False},
              'assumed_conditions':{'design_speed_kmh':speed,'radius_basis':'general_normal_conditions'},
              'unit_evidence':case['units'],'road_role_evidence':case['road_role'],
              'rule_snapshot':card, 'result':'NEEDS_REVIEW','results':results,
              'summary':{'total':len(results),
                         'meets_general_value':sum(r['conditional_calculation'] is not None and r['conditional_calculation']['outcome']=='MEETS_GENERAL_VALUE' for r in results),
                         'below_general_value':sum(r['conditional_calculation'] is not None and r['conditional_calculation']['outcome']=='BELOW_GENERAL_VALUE' for r in results)},
              'limitations':case['limitations']+card['limitations']}
    folder = REPORTS/'checks';folder.mkdir(exist_ok=True)
    (folder/(report_id+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return report


@app.get('/api/checks/{report_id}/export')
def export_check(report_id: str):
    if not re.fullmatch(r'[0-9a-f]{32}',report_id):
        raise HTTPException(404, '没有找到核对记录。')
    path = REPORTS/'checks'/(report_id+'.json')
    if not path.is_file():
        raise HTTPException(404, '没有找到核对记录。')
    return FileResponse(path,media_type='application/json',filename='CAD-radius-scenario-'+report_id[:8]+'.json')


app.mount('/static', StaticFiles(directory=SOURCE / 'static'), name='static')


@app.get('/api/assistant/status')
def assistant_status():
    config = configured_case()
    return provider_status(load_rule(config)['source']['sha256'])


class EvidenceQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=2,max_length=500)
    curve_handle: str = Field(default='6F8CB',max_length=32)
    report_id: str | None = Field(default=None,max_length=32)
    use_deepseek: bool = Field(default=False,strict=True)


@app.post('/api/assistant/ask')
def ask_assistant(payload: EvidenceQuestion, request: Request):
    origin = request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:9630','http://localhost:9630'):
        raise HTTPException(403,'仅接受本机工作台的问答请求。')
    case,config = load_case();card=load_rule(config)
    curve=next((c for c in case['curves'] if c['handle']==payload.curve_handle),None)
    if curve is None:raise HTTPException(422,'请选择本案例中的圆曲线。')
    report=None;speed=None
    if payload.report_id:
        if not re.fullmatch(r'[0-9a-f]{32}',payload.report_id):raise HTTPException(422,'核对记录编号无效。')
        try:report=json.loads((REPORTS/'checks'/(payload.report_id+'.json')).read_text(encoding='utf-8'))
        except (OSError,ValueError):raise HTTPException(404,'请先运行一次条件核对。')
        if report['source']['sha256'] != case['source']['sha256'] or fingerprint(report['rule_snapshot']) != fingerprint(card):
            raise HTTPException(409,'核对记录与当前图纸或规则不一致，请重新核对。')
        speed=report['assumed_conditions']['design_speed_kmh']
    check=evaluate_curve(curve,card,speed)
    calc=check['conditional_calculation']
    context={'curve_id':curve['curve_id'],'handle':curve['handle'],
             'radius_m':curve['radius_m_inferred'],'threshold_m':calc['threshold_m'] if calc else None,
             'assumed_speed_kmh':speed,'actual_design_speed_kmh':None,
             'result':check['result'],'rule_state':card['state'],'mode':'CONDITIONAL_DEMO',
             'unit_status':case['units']['assessment'],'human_confirmation_recorded':False,
             'route_length_raw':case['length_raw'],'station_length_m':case['station_length_m'],
             'length_difference_if_m':case['length_difference_if_m'],
             'review_reasons':check['review_reasons']}
    question=payload.question.strip()
    if re.search('单位|米制|桩号|中心线|红线',question):
        is_unit=bool(re.search('单位|米制|桩号',question))
        text=(f"文件单位声明为0；{case['segment_count']}段连续路线几何长度为{case['length_raw']:.6f}图纸单位，起终点桩号长度为{case['station_length_m']}m，差值约{case['length_difference_if_m']:.6f}。与米制一致，尚未人工确认。" if is_unit else
              f"本图zhix图层由{case['segment_count']}段几何组成连续路线，包含{len(case['curves'])}个圆弧，并有QD、JD、ZD、半径与桩号标注。证据支持设计路线中心线的解释；不是对任意同名图层的通用判断，也没有代替人工确认。")
        retrieved={'method':'LOCAL_CAD_EVIDENCE','status':'RETRIEVED','matches':[{
            'evidence_id':'CASE-UNIT' if is_unit else 'CASE-ROUTE','title':'本图的几何与标注证据',
            'text':text,'clause':'本案例提取记录','source_kind':'CAD_CASE',
            'source_sha256':case['source']['sha256'],'pdf_page':None,'printed_page':None,
            'evidence_url':'/#route-svg','review_state':'UNVERIFIED','score':None}]}
    elif re.search('纵坡|纵断|荷载|路面结构|桥梁验算',question):
        retrieved={'method':'SCOPE_GUARD','status':'INSUFFICIENT_EVIDENCE','matches':[]}
    else:
        try:retrieved=search(question,card['source']['sha256'])
        except (OSError,ValueError,KeyError):retrieved={'method':'UNAVAILABLE','status':'INSUFFICIENT_EVIDENCE','matches':[]}
    status='LOCAL_EVIDENCE_SUMMARY'
    base=local_summary(context,question)
    ai=None;notice='本地证据摘要；未调用云端对话模型。'
    sent=False
    if not retrieved['matches']:
        status='INSUFFICIENT_EVIDENCE'
        base='当前小知识库没有足够证据回答这个问题。它仅整理了规范第41～43页的少量候选片段和本图证据，不会补造条文。'
    elif payload.use_deepseek:
        if not consent_valid(card['source']['sha256']):
            status='TRANSMISSION_NOT_AUTHORIZED';notice='云端证据问答尚未取得明确的数据发送授权，本次保留本地摘要。'
        elif not model_config():
            status='PROVIDER_NOT_CONFIGURED';notice='DeepSeek 尚未配置，本次保留本地摘要。'
        else:
            try:
                ai=answer_with_budget(question,context,retrieved,model_config())
                sent=ai['cloud_request_attempted'];status='AI_CACHED' if ai['cache_hit'] else 'AI_CHECKED'
                notice=('复用已检查的说明，本次未调用云端。' if ai['cache_hit'] else 'DeepSeek 教学说明已通过字段、引用及数字检查。')+'语义和候选规范仍需人工复核。'
            except (BudgetError,ExplanationError) as error:
                sent=getattr(error,'attempted',False);status='AI_UNAVAILABLE_OR_REJECTED';notice=str(error)
    answer_id=uuid4().hex
    result={'answer_id':answer_id,'question':question,'report_id':payload.report_id,
            'created_at':datetime.now().astimezone().isoformat(timespec='seconds'),
            'status':status,'notice':notice,'immutable_calculation':context,
            'local_summary':base,'retrieval':retrieved,'ai_explanation':ai,
            'cloud_request_attempted':sent,'result_unchanged':True,
            'source_sha256':case['source']['sha256'],'policy':POLICY}
    folder=REPORTS/'answers';folder.mkdir(exist_ok=True)
    (folder/(answer_id+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return result


@app.get('/api/answers/{answer_id}/export')
def export_answer(answer_id: str):
    if not re.fullmatch(r'[0-9a-f]{32}',answer_id):raise HTTPException(404,'未找到问答记录。')
    path=REPORTS/'answers'/(answer_id+'.json')
    if not path.is_file():raise HTTPException(404,'未找到问答记录。')
    return FileResponse(path,media_type='application/json',filename='CAD-evidence-answer-'+answer_id[:8]+'.json')


@app.get('/api/assistant/example')
def saved_example():
    try:
        pointer=json.loads((RUNTIME/'saved-example.json').read_text(encoding='utf-8'))
        answer_id=pointer['answer_id']
        if not re.fullmatch(r'[0-9a-f]{32}',answer_id):raise ValueError()
        answer=json.loads((REPORTS/'answers'/(answer_id+'.json')).read_text(encoding='utf-8'))
        if answer['status']!='AI_CHECKED' or not answer.get('ai_explanation'):raise ValueError()
        case,config=load_case()
        if answer['source_sha256'] != case['source']['sha256']:raise ValueError()
        original_report=json.loads((REPORTS/'checks'/(answer['report_id']+'.json')).read_text(encoding='utf-8'))
        if fingerprint(original_report['rule_snapshot']) != fingerprint(load_rule(config)):raise ValueError()
        return answer
    except (OSError,ValueError,KeyError):raise HTTPException(404,'尚无可用的已验证问答示例。')


install_review_routes(app,load_case,load_rule)
install_course_routes(app)
install_project_routes(app,load_case)
install_document_routes(app)
install_knowledge_routes(app)
install_rule_routes(app)
install_cad_routes(app)
from cad_semantic_api import install_semantic_routes
install_semantic_routes(app)
from workflow_api import install_workflow_routes
install_workflow_routes(app)
