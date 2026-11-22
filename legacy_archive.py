"""Read-only access to early snapshots. New work uses the project workflow."""
from html import escape
import json
import re
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from runtime_paths import RUNTIME, REPORTS, SOURCE
from app_ui import render_html, report_navigation
from report_layout import document


def retired(target='/start'):
    return JSONResponse({'detail':'此早期案例入口已归档，请使用当前项目流程。',
                         'next_url':target,'archive_url':'/archive'},status_code=410)


def snapshot(folder, identity):
    if not re.fullmatch(r'[0-9a-f]{32}',identity):raise HTTPException(404,'记录编号无效。')
    path=folder/(identity+'.json')
    if not path.is_file():raise HTTPException(404,'没有找到这份历史记录。')
    return path


def install_archive_routes(app):
    for old in ('/legacy-case','/course','/static/index.html','/static/course.html'):
        app.add_api_route(old,lambda:RedirectResponse('/start',status_code=307),methods=['GET'],include_in_schema=False)
    for old in ('/api/main-case','/api/assistant/status','/api/assistant/example','/api/review/status','/api/course/status'):
        app.add_api_route(old,lambda:retired('/projects'),methods=['GET'],include_in_schema=False)
    for old in ('/api/drawings','/api/main-case/check','/api/assistant/ask','/api/review/draft',
                '/api/review/events','/api/review/check','/api/review/reports','/api/course/check',
                '/api/course/ask','/api/course/experiment','/api/course/rollback',
                '/api/cad/main-example','/api/documents/register-known'):
        app.add_api_route(old,retired_write,methods=['POST'],include_in_schema=False)

    @app.get('/api/course/samples/{sample_id}')
    def samples(sample_id:str):return retired('/start')

    @app.get('/api/drawings/{identity}/export')
    def drawing(identity:str):return FileResponse(snapshot(REPORTS,identity),media_type='application/json',filename='legacy-drawing-'+identity+'.json')

    @app.get('/api/checks/{identity}/export')
    def check(identity:str):return FileResponse(snapshot(REPORTS/'checks',identity),media_type='application/json',filename='legacy-check-'+identity+'.json')

    @app.get('/api/answers/{identity}/export')
    def answer(identity:str):return FileResponse(snapshot(REPORTS/'answers',identity),media_type='application/json',filename='legacy-answer-'+identity+'.json')

    def stage_html(identity):
        from evidence_search import fingerprint
        from review_report import render_review_report
        data=json.loads(snapshot(REPORTS/'review-stage',identity).read_text(encoding='utf-8'))
        if data.get('report_id')!=identity or fingerprint({k:v for k,v in data.items() if k!='content_sha256'})!=data.get('content_sha256'):
            raise HTTPException(409,'历史报告摘要不一致。')
        return banner(render_review_report(data))

    @app.get('/api/review/reports/{identity}')
    def stage(identity:str):return HTMLResponse(report_navigation(stage_html(identity)))
    @app.get('/api/review/reports/{identity}/export')
    def stage_export(identity:str,request:Request):return HTMLResponse(report_navigation(stage_html(identity),interactive=False,export_base=request.base_url),headers={'Content-Disposition':'attachment; filename="legacy-review.html"'})
    @app.get('/api/review/reports/{identity}/data')
    def stage_data(identity:str):return FileResponse(snapshot(REPORTS/'review-stage',identity),media_type='application/json',filename='legacy-review.json')

    def course_path(identity):
        for folder in (RUNTIME/'course-lab/checks',RUNTIME/'course-lab/experiments'):
            try:return snapshot(folder,identity)
            except HTTPException as e:
                if e.status_code!=404:raise
        raise HTTPException(404,'没有找到历史课程报告。')
    def course_html(identity):
        from course_api import render_lab_report
        return banner(render_lab_report(json.loads(course_path(identity).read_text(encoding='utf-8'))))
    @app.get('/api/course/reports/{identity}')
    def course(identity:str):return HTMLResponse(report_navigation(course_html(identity)))
    @app.get('/api/course/reports/{identity}/html')
    def course_export(identity:str,request:Request):return HTMLResponse(report_navigation(course_html(identity),interactive=False,export_base=request.base_url),headers={'Content-Disposition':'attachment; filename="legacy-course.html"'})
    @app.get('/api/course/reports/{identity}/data')
    def course_data(identity:str):return FileResponse(course_path(identity),media_type='application/json',filename='legacy-course.json')

    @app.get('/api/evidence/{page}')
    def early_page(page:int):
        if page not in (41,42,43):raise HTTPException(404,'早期记录未保存这一页。')
        try:config=json.loads((RUNTIME/'case-config.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):raise HTTPException(404,'早期原页记录未随本机资料迁移。') from None
        path=Path(config['evidence_directory'])/f'pdf-{page:03d}.png'
        if not path.is_file():raise HTTPException(404,'早期原页图片未保存。')
        return FileResponse(path,media_type='image/png')

    @app.get('/api/course/evidence/{page}')
    def course_page(page:int):
        # Preserve old source identity; never substitute a different current PDF.
        from course_rules import load_catalog,source_intact,LAB
        try:
            catalog=load_catalog()
            if not source_intact(catalog):raise ValueError()
            if page not in {r['source']['pdf_page'] for r in catalog['rules'].values()}:raise ValueError()
            path=LAB/'evidence'/f'pdf-{page:03}.png'
            if not path.is_file():raise ValueError()
        except (ValueError,OSError,KeyError):raise HTTPException(404,'这份早期规范原页当前不可用。') from None
        return FileResponse(path,media_type='image/png')

    @app.get('/archive')
    def archive():
        rows=[]
        folders=[(REPORTS/'review-stage','早期复核报告','/api/review/reports/',''),
                 (RUNTIME/'course-lab/checks','早期课程检查','/api/course/reports/',''),
                 (RUNTIME/'course-lab/experiments','早期课程实验','/api/course/reports/',''),
                 (REPORTS/'checks','早期半径演示','/api/checks/','/export'),
                 (REPORTS/'answers','早期问答','/api/answers/','/export')]
        for folder,label,prefix,suffix in folders:
            for path in sorted(folder.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:30]:
                if not re.fullmatch(r'[0-9a-f]{32}',path.stem):continue
                try:data=json.loads(path.read_text(encoding='utf-8'))
                except (OSError,ValueError):continue
                rows.append('<tr><td>'+escape(label)+'</td><td>'+escape(data.get('created_at',''))+'</td><td><a href="'+prefix+path.stem+suffix+'">查看 '+path.stem[:12]+'</a></td></tr>')
        content='<p><a href="/start">导入新图纸</a> · <a href="/reports">当前项目报告</a></p><table><tr><th>类型</th><th>记录时间</th><th>操作</th></tr>'+(''.join(rows) or '<tr><td colspan="3">本机没有早期记录。</td></tr>')+'</table>'
        template=(SOURCE/'static/archive.html').read_text(encoding='utf-8')
        return render_html(template.replace('{{ archive_content }}',content))


async def retired_write():return retired()


def banner(html):
    return html.replace('href="/course">← 返回工作台','href="/archive">← 返回历史归档').replace('href="/">返回个人工具','href="/archive">← 返回历史归档').replace('<body>','<body><aside style="padding:12px;background:#fff3d8">历史记录 · 按生成时的条件阅读。<a href="/archive">查看归档</a> · <a href="/start">导入新图纸</a></aside>',1)
