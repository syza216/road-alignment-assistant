"""Project/data workspace with bounded imports and M4 source-bound checks."""
from hashlib import sha256
from html import escape
import csv
import json
import re
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, JSONResponse
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from runtime_paths import RUNTIME, SOURCE, REPORTS
from design_schema import StrictModel, DesignData, DesignConditions, METRICS
from design_import import (import_json, import_csv, preview_csv, csv_template, CSV_FIELDS,
                           adapt_main_case, adapt_drawing, change_conditions, filename, export_csv)
from project_store import ProjectStore, ProjectConflict, now
from record_lists import ListConflict
from course_api import render_lab_report
from review_api import same_origin
from source_audit import load_source_audit
from rule_store import STORE as RULES
from rule_check import check_design
from audit_service import audit, seal
from course_assessment import assess
from project_assistant import ANSWERS, answer_report, provider as ai_provider, panel_html

STORE = ProjectStore(RUNTIME / 'projects')
MAX_FILE = 256 * 1024


class CreateProject(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=1200)


class ExpectedRevision(StrictModel):
    expected_revision: int = Field(ge=0)


class RemoveRecord(StrictModel):
    expected_group: str = Field(pattern=r'^[0-9a-f]{64}$')


class RemoveItem(RemoveRecord):
    id: str = Field(pattern=r'^[0-9a-f]{32}$')


class RemoveBatch(StrictModel):
    items: list[RemoveItem] = Field(min_length=1, max_length=1000)


class ImportFile(ExpectedRevision):
    format: Literal['json', 'csv']
    filename: str = Field(min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=MAX_FILE)
    mapping: dict[str, str] = Field(default_factory=dict)
    csv_mode: Literal['SIMULATION', 'ACTUAL'] = 'SIMULATION'


class ImportCad(ExpectedRevision):
    drawing_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    selected_handles: list[str] = Field(default_factory=list, max_length=200)


class ConditionsUpdate(ExpectedRevision):
    mode: Literal['SIMULATION', 'ACTUAL']
    conditions: DesignConditions
    evidence_note: str = Field(default='', max_length=1200)


class ProjectQuestion(StrictModel):
    kind: Literal['OVERVIEW', 'QUESTION'] = 'QUESTION'
    question: str = Field(default='', max_length=300)
    item_id: str | None = Field(default=None, max_length=160)
    expected_report_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


def clean_error(error):
    if isinstance(error, ValidationError):
        return '；'.join('.'.join(map(str, e['loc'])) + '：' + e['msg'] for e in error.errors()[:5])
    return str(error)[:1400]


async def bounded_body(request, limit):
    same_origin(request)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, '输入超过大小限制；设计文件最大256KB。')
    return bytes(data)


async def payload(request, model):
    body = await bounded_body(request, 1024 * 1024)
    try:
        return model.model_validate(json.loads(body))
    except (ValueError, UnicodeError, csv.Error) as error:
        raise HTTPException(422, clean_error(error)) from error


def safe_action(action):
    try:
        return action()
    except (ProjectConflict, ListConflict) as error:
        raise HTTPException(409, str(error)) from error
    except KeyError:
        raise HTTPException(404, '没有找到项目、数据版本或报告。') from None
    except (ValueError, UnicodeError, csv.Error) as error:
        raise HTTPException(422, clean_error(error)) from error


def project_status(project, store):
    try:
        library=RULES.bundle()
        catalog_hash=library['catalog_sha256']
        original_ok=not library['summary']['stale']
    except (OSError, ValueError, KeyError):
        catalog_hash, original_ok = None, False
    for check in project['checks']:
        check['current'] = (check['revision'] == project['head_revision']
                            and check['content_sha256'] == project['current']['content_sha256']
                            and check['catalog_sha256'] == catalog_hash and original_ok)
    project['latest_check_state'] = ('NONE' if not project['checks'] else
                                     'CURRENT' if project['checks'][0]['current'] else 'STALE')
    project['rule_notice'] = '规则值绑定规范原表；只有当前版本已复核、已激活且设计条件充分时，才生成范围内单项结论。'
    return project


def checked_report(normalized, project_id, revision, rule_store=RULES):
    library=rule_store.bundle()
    report=audit(normalized,library,rule_store.snapshot())
    design=normalized['design']
    report.update(id=uuid4().hex, project_id=project_id, data_revision=revision,
                  data_sha256=normalized['content_sha256'], created_at=now(),
                  report_type='STANDARDIZED_DESIGN_CHECK', input=design, mode=design['mode'],
                  normalized_measurements=normalized['normalized_measurements'],
                  normalization_issues=normalized['issues'], normalizer_version=normalized['normalizer_version'],
                  cloud_calls=0)
    if rule_store.bundle()['catalog_sha256'] != report['catalog_sha256']:
        raise ProjectConflict('检查期间规则目录已变化，请重新检查。')
    return seal(report)


def render_project_report(report, state, interactive=True):
    html = render_lab_report(report)
    course = assess(report)
    headline = '<h2>参数检查结果</h2><div class="assessment-counts">' + ''.join(
        '<span class="result-badge ' + x['tone'] + '">' + escape(x['label']) + ' ' + str(x['count']) + ' 项</span>'
        for x in course['summary_items']) + '</div><p>' + escape(course['notice']) + '</p>'
    headline += '<p class="notice">' + escape(course['condition_notice']) + '</p>'
    headline += '<details><summary>结果含义</summary><ul>' + ''.join('<li>' + escape(x) + '</li>' for x in course['legend']) + '</ul></details>'
    headline += '<div class="scroll"><table class="assessment-table"><thead><tr><th>指标 / 对象</th><th>输入值</th><th>规范值</th><th>结果与原因</th><th>规范依据</th></tr></thead><tbody>'
    raw_rows = {r['id']: r for r in report['results']}
    for row in sorted(course['results'], key=lambda r: r['status'] == 'MEETS_REQUIREMENT'):
        raw = raw_rows[row['id']]
        source = raw.get('source')
        source_html = '<a href="/documents?document='+escape(source['document_id'],quote=True)+'&amp;page='+str(source['pdf_page'])+'">'+escape(row['basis_text'])+'</a>' if source else escape(row['basis_text'])
        explanation = '<p>' + escape(row['explanation']) + '</p>'
        if row['reasons']:
            explanation = '<p class="condition-reason">' + escape('；'.join(row['reasons'])) + '</p>' + ('<p>按所填条件比较：' + escape(row['comparison_label']) + '</p>' if row['comparison_status'] else '') + explanation
        explanation += '<p class="result-advice">' + escape(row['advice']) + '</p>'
        if row['status'] == 'MEETS_REQUIREMENT':
            explanation = '<details><summary>查看比较过程</summary>' + explanation + '</details>'
        trace = '<details><summary>定位与原始标注</summary><p>' + escape(row['location']) + '</p><p>' + escape(row['annotation']) + '</p><p>' + escape('；'.join(row['assumptions'])) + '</p></details>'
        source_html += ('<p class="source-note">' + escape(row['source_note']) + '</p>') if row['source_note'] and row['status'] != 'MEETS_REQUIREMENT' else ''
        headline += '<tr data-result-status="'+row['status']+'"><td>' + escape(raw['title']) + '<small><br>' + escape(row['id']) + '</small>' + trace + '</td><td>' + escape(str(raw['input_value']) + ' ' + raw['input_unit']) + '</td><td>' + escape(row['threshold_text']) + '</td><td><span class="result-badge '+row['tone']+'">' + escape(row['label']) + '</span>' + explanation + '</td><td>' + source_html + '</td></tr>'
    headline += '</tbody></table></div>'
    # Keep the report frame, and present one result table. Full audit facts remain
    # in the immutable JSON export rather than duplicated legacy workflow prose.
    html = html.split('<h2>设计条件</h2>', 1)[0] + headline + '</main></body></html>'
    html = html.replace('</style>', (SOURCE / 'static/assessment.css').read_text(encoding='utf-8') + '</style>', 1)
    mode = '模拟条件' if report['mode'] == 'SIMULATION' else '实际数据 · 条件来源见记录'
    html = html.replace('模拟条件核对 · 规则待复核 · 单项结果', mode + ' · 参数检查')
    html = html.replace('href="/course"', 'href="/projects?project=' + report['project_id'] + '"')
    text = '数据版本 v' + str(report['data_revision']) + ' · ' + ('与当前项目一致' if state else '历史快照：当前数据或规则已变化，需重新检查')
    extra = '<details><summary>版本与来源追踪</summary><p class="notice">' + escape(text) + '</p>'
    if report.get('engine_version'):
        extra += '<p>计算引擎：'+escape(report['engine_version'])+' · 十进制比较，无隐式容差。报告摘要：'+escape(report['report_sha256'])+'</p>'
        extra += '<details><summary>逐项条件与精确差值</summary><pre>'+escape(json.dumps([
            {'id':r['id'],'applicability':r.get('applicability'), 'comparison':r.get('reference_comparison'),
             'evidence_ids':r.get('evidence_ids')} for r in report['results']],ensure_ascii=False,indent=2))+'</pre></details>'
    extra += '<details><summary>数据来源与单位换算</summary><div class="scroll"><table><tr><th>对象</th><th>原值</th><th>标准值</th><th>来源</th></tr>'
    for row in report['normalized_measurements']:
        source = row['source']
        ref = source['role_basis']['evidence_ref'] or ''
        extra += '<tr><td>' + escape(row['id']) + '</td><td>' + escape(str(row['raw_value']) + ' ' + row['raw_unit']) + '</td><td>' + escape(str(row['value']) + ' ' + row['unit']) + '</td><td>' + escape(source['kind'] + ' / ' + source['file_name']) + '<br><small>' + escape(ref) + '</small></td></tr>'
    extra += '</table></div><pre>' + escape(json.dumps(report['input']['provenance'], ensure_ascii=False, indent=2)) + '</pre></details>'
    if report.get('rule_snapshot'):
        extra+='<h2>本次规则与来源快照</h2><div class="scroll"><table><tr><th>规则</th><th>版本 / 状态</th><th>内容摘要</th></tr>'
        for rule in report['rule_snapshot']:
            if not any(r.get('rule_binding', {}).get('rule_id') == rule['rule_id'] for r in report['results'] if r.get('rule_binding')):
                continue
            extra+='<tr><td>'+escape(rule['body']['title'])+'</td><td>v'+str(rule['version'])+' / '+escape(rule['effective_state'])+(' / 已激活' if rule['active'] else ' / 未激活')+'</td><td>'+escape(rule['content_sha256'])+'</td></tr>'
        extra+='</table></div><details><summary>逐项原表坐标与来源片段</summary><pre>'+escape(json.dumps([
            {'id':r['id'],'binding':r.get('rule_binding')}
            for r in report['results']],ensure_ascii=False,indent=2))+'</pre></details>'
    if report.get('evidence_snapshot'):
        extra+='<h2>本次引用原文快照</h2><p>以下文本随报告保存，离线也能阅读；查看PDF原页需要本机服务运行。</p>'
        for parent in report['evidence_snapshot']:
            if parent['entry_id'] not in {e for r in report['results'] for e in (r.get('evidence_ids') or (r.get('rule_binding') or {}).get('source_entry_ids', []))}:
                continue
            locations=' / '.join('PDF '+str(l['pdf_page'])+'，印刷页 '+str(l['printed_page']) for l in parent['source_locations'])
            extra+='<details><summary>'+escape(parent['title']+' · '+locations)+'</summary><pre>'+escape(parent.get('curated_text',''))+'</pre></details>'
    html = html.replace('</style>', (SOURCE / 'static/project-ai.css').read_text(encoding='utf-8') + '</style>', 1)
    return html.replace('</main>', panel_html(report['id'], interactive) + extra + '</details></main>')


def install_project_routes(app, load_case, store=STORE):
    @app.get('/api/projects/reports/{report_id}/assistant')
    def assistant_state(report_id: str):
        def read():
            report=store.report(report_id)
            p=project_status(store.get(report['project_id'],all_checks=True),store)
            current=any(c['id']==report_id and c['current'] for c in p['checks'])
            return {'report_id':report_id,'report_sha256':report['report_sha256'],
                    'data_revision':report['data_revision'],'current':current,
                    'items':[{'id':r['id'],'title':r['title']} for r in report['results']],
                    'provider':ai_provider(),'answers':ANSWERS.history(report_id)}
        return safe_action(read)

    @app.post('/api/projects/reports/{report_id}/assistant')
    async def ask_report(report_id: str, request: Request):
        data=await payload(request,ProjectQuestion)
        def action():
            report=store.report(report_id)
            if report['report_sha256']!=data.expected_report_sha256:
                raise ProjectConflict('报告版本已变化，请刷新后提问。')
            return answer_report(report,data.question,data.kind,data.item_id)
        return await run_in_threadpool(lambda:safe_action(action))

    @app.get('/api/projects/reports/{report_id}/view')
    def report_view(report_id: str, download: bool = False):
        def read():
            report = store.report(report_id)
            return {'report': report, 'assessment': assess(report), 'assistant_answers': ANSWERS.history(report_id)}
        data = safe_action(read)
        return JSONResponse(data, headers={'Content-Disposition': 'attachment; filename="course-check-result.json"'}) if download else data

    @app.get('/projects')
    def page():
        return FileResponse(SOURCE / 'static/projects.html')

    @app.get('/api/projects')
    def list_projects(selected: str | None = None):
        return {'projects': safe_action(lambda: store.list(selected)), 'schema_version': 2, 'cloud_calls': 0}

    @app.post('/api/projects/remove-batch')
    async def remove_projects(request: Request):
        data = await payload(request, RemoveBatch)
        return safe_action(lambda: store.remove_projects([item.model_dump() for item in data.items]))

    @app.post('/api/projects/{project_id}/remove')
    async def remove_project(project_id: str, request: Request):
        data = await payload(request, RemoveRecord)
        return safe_action(lambda: store.remove_project(project_id, data.expected_group))

    @app.post('/api/projects/removed/{batch}/restore')
    async def restore_project(batch: str, request: Request):
        same_origin(request)
        return safe_action(lambda: store.restore_list('project', batch))

    @app.post('/api/projects')
    async def create_project(request: Request):
        data = await payload(request, CreateProject)
        return safe_action(lambda: store.create(data.title, data.description))

    @app.get('/api/projects/schema')
    def schema():
        return {'schema': DesignData.model_json_schema(), 'metrics': METRICS, 'csv_fields': list(CSV_FIELDS)}

    @app.get('/api/projects/templates/{kind}')
    def template(kind: str):
        if kind == 'csv':
            return Response('\ufeff' + csv_template(), media_type='text/csv; charset=utf-8',
                            headers={'Content-Disposition': 'attachment; filename="design-template.csv"'})
        if kind == 'json':
            text = csv_template(); mapping = preview_csv(text)['suggested_mapping']
            design = import_csv(text, 'design-template.csv', mapping, 'SIMULATION')['design']
            for m in design['measurements']:
                m['source'].update(kind='JSON', file_name='design-template.json', row=None, sha256=None)
                m['unit_basis']['evidence_ref'] = 'design-template.json: ' + m['id'] + '.unit'
            return Response(json.dumps(design, ensure_ascii=False, indent=2), media_type='application/json',
                            headers={'Content-Disposition': 'attachment; filename="design-template.json"'})
        raise HTTPException(404, '模板不存在。')

    @app.post('/api/projects/csv/preview')
    async def csv_preview(request: Request):
        raw = await bounded_body(request, MAX_FILE)
        return safe_action(lambda: preview_csv(raw.decode('utf-8-sig')))

    @app.get('/api/projects/{project_id}')
    def get_project(project_id: str):
        return safe_action(lambda: project_status(store.get(project_id), store))

    @app.get('/api/projects/{project_id}/source-audit')
    def source_audit(project_id: str):
        def action():
            revision, current = store.revision(project_id)
            if not (RUNTIME / 'source-audits' / (current['content_sha256'] + '.json')).is_file():
                return {'revision': revision, 'audit': None, 'cloud_calls': 0}
            case, _ = load_case()
            return {'revision': revision, 'audit': load_source_audit(current, case['source']), 'cloud_calls': 0}
        return safe_action(action)

    @app.post('/api/projects/{project_id}/import')
    async def import_file(project_id: str, request: Request):
        data = await payload(request, ImportFile)
        def action():
            if len(data.content.encode('utf-8')) > MAX_FILE:
                raise ValueError('设计文件最大256KB。')
            name = filename(data.filename)
            if not name.lower().endswith('.' + data.format):
                raise ValueError('文件后缀与导入格式不一致。')
            normalized = (import_json(data.content, name) if data.format == 'json' else
                          import_csv(data.content, name, data.mapping, data.csv_mode))
            meta = {'format': data.format, 'filename': name, 'file_sha256': sha256(data.content.encode()).hexdigest(),
                    'mapping': data.mapping if data.format == 'csv' else {}, 'source_schema_version': '1->2' if normalized['design']['case_id'].startswith('legacy-') else '2'}
            saved = store.save_revision(project_id, data.expected_revision, normalized, meta, 'IMPORT_' + data.format.upper())
            return project_status(store.get(project_id), store) | {'save': saved}
        return await run_in_threadpool(lambda: safe_action(action))

    @app.post('/api/projects/{project_id}/import-cad')
    async def import_cad(project_id: str, request: Request):
        data = await payload(request, ImportCad)
        def action():
            if data.drawing_id:
                path = REPORTS / (data.drawing_id + '.json')
                if not path.is_file():
                    raise KeyError()
                drawing = json.loads(path.read_text(encoding='utf-8'))
                normalized = adapt_drawing(drawing, data.selected_handles)
            else:
                case, _ = load_case()
                normalized = adapt_main_case(case)
            saved = store.save_revision(project_id, data.expected_revision, normalized,
                {'format': 'CAD', 'drawing_id': data.drawing_id, 'selected_handles': data.selected_handles}, 'IMPORT_CAD')
            return project_status(store.get(project_id), store) | {'save': saved}
        return await run_in_threadpool(lambda: safe_action(action))

    @app.post('/api/projects/{project_id}/conditions')
    async def update_conditions(project_id: str, request: Request):
        data = await payload(request, ConditionsUpdate)
        def action():
            _, current = store.revision(project_id)
            normalized = change_conditions(current['design'], data.conditions.model_dump(), data.mode, data.evidence_note)
            saved = store.save_revision(project_id, data.expected_revision, normalized,
                {'format': 'CONDITIONS', 'evidence_note': data.evidence_note}, 'UPDATE_CONDITIONS')
            return project_status(store.get(project_id), store) | {'save': saved}
        return await run_in_threadpool(lambda: safe_action(action))

    @app.post('/api/projects/{project_id}/check')
    async def check_project(project_id: str, request: Request):
        data = await payload(request, ExpectedRevision)
        def action():
            revision, current = store.revision(project_id)
            if revision != data.expected_revision:
                raise ProjectConflict('数据已变化，请刷新后检查。')
            report = checked_report(current, project_id, revision)
            store.save_check(project_id, revision, report)
            return report
        return await run_in_threadpool(lambda: safe_action(action))

    @app.get('/api/projects/{project_id}/export')
    def export_data(project_id: str, revision: int | None = None, format: Literal['json', 'csv'] = 'json'):
        def action():
            n, current = store.revision(project_id, revision)
            if format == 'csv':
                return Response('\ufeff' + export_csv(current['design']), media_type='text/csv; charset=utf-8',
                                headers={'Content-Disposition': f'attachment; filename="design-v2-revision-{n}.csv"'})
            return Response(json.dumps(current['design'], ensure_ascii=False, indent=2), media_type='application/json',
                            headers={'Content-Disposition': f'attachment; filename="design-v2-revision-{n}.json"'})
        return safe_action(action)

    @app.get('/api/projects/reports/{report_id}')
    def report_html(report_id: str, download: bool = False):
        def action():
            report = store.report(report_id)
            p = project_status(store.get(report['project_id'], all_checks=True), store)
            valid = next(c['current'] for c in p['checks'] if c['id'] == report_id)
            headers = {'Content-Disposition': 'attachment; filename="project-check.html"'} if download else {}
            return HTMLResponse(render_project_report(report, valid, interactive=not download), headers=headers)
        return safe_action(action)

    @app.get('/api/projects/reports/{report_id}/data')
    def report_json(report_id: str):
        return safe_action(lambda: Response(json.dumps(store.report(report_id), ensure_ascii=False, indent=2), media_type='application/json',
            headers={'Content-Disposition': 'attachment; filename="project-check.json"'}))
