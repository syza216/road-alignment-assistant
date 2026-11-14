"""Separate, zero-cloud course laboratory and escaped experiment reports."""
from datetime import datetime
from html import escape
from pathlib import Path
from uuid import uuid4
import json
import re

from fastapi import Request, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from runtime_paths import SOURCE
from course_rules import LAB, DesignCase, load_catalog, source_intact, check_case
from course_evaluation import datasets
from course_retrieval import retrieve
from course_evolution import STORE, BASE, run_experiment, atomic_json
from evidence_search import fingerprint
from review_api import same_origin


class Empty(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Question(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    question: str = Field(min_length=2, max_length=400)


class Rollback(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_policy_id: str = Field(min_length=1, max_length=80)


def render_lab_report(report):
    e = lambda value: escape(str(value), quote=True)
    evaluation = report['report_type'] == 'COURSE_CONTROLLED_ADAPTATION'
    title = '检索策略评估报告' if evaluation else '路线参数检查报告'
    styles = """*{box-sizing:border-box}body{font:14px/1.8 'Microsoft YaHei',sans-serif;color:#213444;background:#f3f5f7;margin:0}main{max-width:1050px;padding:36px 42px;margin:24px auto;background:#fff;border:1px solid #dce4e9}h1{font-size:27px;margin:12px 0}h2{margin-top:28px;padding-bottom:8px;border-bottom:1px solid #e4eaee;font-size:17px}table{border-collapse:collapse;width:100%;font-size:12px}td,th{padding:10px;text-align:left;border-bottom:1px solid #dce4e9;overflow-wrap:anywhere}th{background:#f3f7f9;color:#607b8c;font-weight:500}.notice{border-left:3px solid #c4a260;background:#fff8ec;padding:10px 14px;font-size:12px;color:#88703d}.meta{color:#728796;font-size:11px}small{color:#7a8e9c}button{padding:8px 13px;cursor:pointer;border:1px solid #c7dce6;background:#edf5f9;color:#087eab}a{color:#087eab;text-underline-offset:3px}.scroll{overflow:auto}details{margin:20px 0}summary{cursor:pointer;color:#547184}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:11px/1.8 Consolas,monospace}footer{margin-top:28px;border-top:1px solid #e4eaee;padding-top:14px;color:#7a8e9c;font-size:11px}.toolbar{display:flex;align-items:center;justify-content:space-between;gap:14px;font-size:12px}.eyebrow{font:10px Consolas,monospace;color:#087eab;letter-spacing:1.7px;margin-top:26px}.good{color:#23745c}.bad{color:#ae5448}@media(max-width:650px){main{margin:0;padding:22px 16px;border:0}h1{font-size:23px}table{font-size:11px}td,th{padding:8px}}@media print{body{background:white}main{max-width:none;padding:0;border:0;margin:0}.screen{display:none}tr{break-inside:avoid}h2{break-after:avoid}}"""
    parts=['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>'+e(title)+'</title><style>'+styles+'</style></head><body><main>',
           '<div class="toolbar screen"><a href="/course">← 返回工作台</a><button onclick="window.print()">打印 / 保存PDF</button></div>',
           '<p class="eyebrow">ROAD ALIGNMENT / REPORT</p><h1>'+e(title)+'</h1>',
           '<p class="meta">时间：'+e(report.get('created_at',''))+' · 编号：'+e(report['id'][:12])+'</p>',
           '<p class="notice">'+('固定仿真集评价 · 规则与预期标签待独立复核' if evaluation else '模拟条件核对 · 规则待复核 · 单项结果')+'</p>']
    if evaluation:
        numeric=report['numeric'];before=report['holdout']['before'];after=report['holdout']['after']
        parts+=['<h2>评价汇总</h2><table><tr><th>项目</th><th>结果</th></tr>',
                '<tr><td>固定案例数值一致</td><td>'+e(numeric['matched_cases'])+' / '+e(numeric['case_count'])+'</td></tr>',
                '<tr><td>反馈记录</td><td>'+e(len(report['feedback']))+'</td></tr>',
                '<tr><td>回归检查</td><td>'+e(report['regression']['complete_evidence_count'])+' / '+e(report['regression']['count'])+'</td></tr>',
                '<tr><td>策略验收</td><td>'+('通过' if report['gates_passed'] else '未通过')+'</td></tr></table>',
                '<h2>证据完整性</h2><table><tr><th>评价集</th><th>调整前</th><th>调整后</th></tr>']
        for name,group in [('开发集',report['development']),('留出集',report['holdout'])]:
            parts.append('<tr><td>'+name+'</td><td>'+e(group['before']['complete_evidence_count'])+' / '+e(group['before']['count'])+'</td><td>'+e(group['after']['complete_evidence_count'])+' / '+e(group['after']['count'])+'</td></tr>')
        parts+=['</table><h2>策略启用与回退记录</h2><table><tr><th>时间</th><th>操作</th><th>策略</th></tr>']
        for event in report.get('strategy_history_snapshot',[]):
            parts.append('<tr><td>'+e(event['created_at'])+'</td><td>'+('启用' if event['action']=='PROMOTE' else '恢复')+'</td><td>'+('关联适用条件' if event['policy']['include_related_conditions'] else '基础检索')+'</td></tr>')
        parts+=['</table><details><summary>留出集评价明细</summary><div class="scroll"><table><tr><th>条款</th><th>评价项</th><th>调整前</th><th>调整后</th></tr>']
        for old,new in zip(before['details'],after['details']):
            parts.append('<tr><td>'+e(new['clause'])+'</td><td>'+e(new['question'])+'</td><td>'+('完整' if old['correct'] else '缺证据')+'</td><td>'+('完整' if new['correct'] else '缺证据')+'</td></tr>')
        parts+=['</table></div></details><details><summary>数值评价明细</summary><div class="scroll"><table><tr><th>案例</th><th>预期</th><th>实际</th><th>一致</th></tr>']
        for d in numeric['details']:
            parts.append('<tr><td>'+e(d['id'])+'</td><td>'+e(d['expected'])+'</td><td>'+e(d['actual'])+'</td><td>'+('是' if d['correct'] else '否')+'</td></tr>')
        parts+=['</table></div></details><details><summary>版本记录</summary><pre>规则目录：'+e(report['catalog_sha256'])+'\n评价集：'+e(report['benchmark_sha256'])+'\n策略版本：'+e(report['candidate_sha256'])+'</pre></details>',
                '<footer>评价范围：固定仿真案例的一致性与证据完整性。策略调整限于关联条件检索。</footer>']
    else:
        conditions=report['input']['conditions'];speed=conditions['design_speed_kmh']
        raw_title=report['title'];name=raw_title
        for letter,short in [('A','方案A'),('B','方案B'),('C','条件缺失示例'),('D','毫米单位示例'),('E','CAD半径示例')]:
            if raw_title.startswith('仿真'+letter):name=short;break
        parts+=['<h2>设计条件</h2><table><tr><th>方案</th><td>'+e(name)+'</td></tr>',
                '<tr><th>设计速度</th><td>'+('未提供' if speed is None else e(speed)+' km/h')+'</td></tr>',
                '<tr><th>一般条件</th><td>'+('已设定' if conditions['normal_conditions'] is True else '未确认')+'</td></tr>',
                '<tr><th>规范</th><td>JTG D20—2017</td></tr></table>',
                '<h2>指标核对结果</h2><div class="scroll"><table><tr><th>指标 / 对象</th><th>设计值</th><th>规则值</th><th>结果</th><th>依据</th></tr>']
        labels={'MEETS':'达到规则值','BELOW_MIN':'低于规则值','ABOVE_MAX':'高于上限','NEEDS_REVIEW':'待核'}
        for r in report['results']:
            calc=r['calculation'] or r.get('candidate_rule');source=r['source']
            url=('/documents?document='+source['document_id']+'&page='+str(int(source['pdf_page']))
                 if source and re.fullmatch(r'doc-[0-9a-f]{24}',source.get('document_id','')) else
                 '/api/course/evidence/'+str(int(source['pdf_page'])) if source else '')
            citation=('<a href="'+e(url)+'">表'+e(source['table'])+'<br>PDF '+e(source['pdf_page'])+' / 印刷 '+e(source['printed_page'])+'</a>') if source else '—'
            identity=r['title']+(' / '+r['id'] if r['id']!=r['metric'] else '')
            state=('<br><small>单项状态：'+e(r['formal_result'])+'；'+e('；'.join(r.get('formal_pending',[])))+'</small>') if r.get('rule_binding') else ''
            parts.append('<tr><td>'+e(identity)+'</td><td>'+e(r['input_value'] if r['input_value'] is not None else '缺失')+' '+e(r['input_unit'])+'</td><td>'+e(str(calc['comparator'])+' '+str(calc['threshold'])+' '+calc['unit'] if calc else '—')+'</td><td>'+labels[r['outcome']]+state+'</td><td>'+citation+'</td></tr>')
        parts+=['</table></div>']
        pending=[r['title']+'：'+'；'.join(r['pending']) for r in report['results'] if r['pending']]
        from issue_library import failure_guidance
        guidance=failure_guidance(report)
        if guidance:
            parts.append('<section id="failure-guidance"><h2>未通过项：问题定位与建议措施</h2>')
            for item in guidance:
                citations=[]
                for ref in item['source_references']:
                    label=ref['label'];page=ref['pdf_page']
                    if page:
                        url=('/documents?document='+ref['document_id']+'&page='+str(int(page))
                            if re.fullmatch(r'doc-[0-9a-f]{24}',ref.get('document_id') or '') else '/api/course/evidence/'+str(int(page)))
                        label+=' · PDF '+str(page)+' / 印刷 '+str(ref.get('printed_page') or '—')
                        citations.append('<a data-entry="'+e(ref['entry_id'])+'" href="'+e(url)+'">'+e(label)+'</a>')
                    else:citations.append(e(label+'（原页位置未记录）'))
                clause='；'.join(citations) or '未记录条款位置'
                compare=str(item['current'])+' '+str(item['input_unit'])+'；要求 '+str(item['comparator'])+' '+str(item['threshold'])+' '+str(item['rule_unit'])
                if item['normalized_value'] is not None:compare+='；参与比较值 '+str(item['normalized_value'])+' '+str(item['rule_unit'])
                parts.extend(['<article class="issue-guidance" data-measurement="'+e(item['id'])+'"><h3>'+e(item['title']+' / '+item['id'])+'</h3>',
                    '<p><strong>问题定位：</strong>'+e(item['location'])+'</p>',
                    '<p><strong>条款：</strong>'+clause+'</p>',
                    '<p><strong>当前值vs要求值：</strong>'+e(compare)+'。'+e(item['diagnosis'])+'</p>',
                    '<p><strong>建议措施：</strong>'+e('；'.join(item['measures']))+'。'+e(item['limits'])+'</p>',
                    '<small>关联教学案例 '+e(item['case_id'] or '—')+'；建议不会自动改动图纸或规则。</small></article>'])
            parts.append('</section>')
        if pending:parts+=['<h2>待核事项</h2><ul>']+['<li>'+e(p)+'</li>' for p in pending]+['</ul>']
        description=report['input'].get('description','')
        if description and not description.startswith('所有设计条件'):
            parts+=['<h2>数据备注</h2><p>'+e(description)+'</p>']
        parts+=['<footer>范围：已列出的指标与给定条件；不代表整条路线完成合规审查。</footer>']
    parts+=['</main></body></html>']
    return ''.join(parts)




def install_course_routes(app):
    def catalog(require_source=False):
        try:
            c=load_catalog()
            if require_source and not source_intact(c):
                raise ValueError('规范原件缺失或已变化，停止本次实验。')
            return c
        except (OSError,ValueError,KeyError) as error:
            raise HTTPException(409,str(error)) from error

    @app.get('/course')
    def course_page():
        return FileResponse(SOURCE/'static/course.html')

    @app.get('/api/course/status')
    def status():
        c=catalog()
        try:
            root,manifest=datasets(c); state=STORE.status()
            samples=[]
            for sid in manifest['sample_ids']:
                s=json.loads((root/'samples'/(sid+'.json')).read_text(encoding='utf-8'))
                samples.append({'id':sid,'title':s['title'],'description':s['description']})
            latest=None
            p=LAB/'latest-experiment.json'
            if p.is_file(): latest=json.loads(p.read_text(encoding='utf-8'))['id']
            return {'version':'0.6.0','mode':'COURSE_SIMULATION_ONLY','cloud_calls':0,
                    'rules':list(c['rules'].values()),'chunk_count':len(c['chunks']),
                    'source_integrity':source_intact(c),'samples':samples,'strategy':state,
                    'latest_experiment_id':latest,'notice':c['notice']}
        except (OSError,ValueError,KeyError) as error:
            raise HTTPException(409,str(error)) from error

    @app.get('/api/course/samples/{sample_id}')
    def sample(sample_id:str):
        c=catalog()
        root,manifest=datasets(c)
        if sample_id not in manifest['sample_ids']:
            raise HTTPException(404,'没有这份登记的仿真样例。')
        return FileResponse(root/'samples'/(sample_id+'.json'),media_type='application/json',filename=sample_id+'.json')

    @app.post('/api/course/check')
    async def check(request:Request):
        same_origin(request)
        chunks=[];size=0
        async for chunk in request.stream():
            size+=len(chunk)
            if size>256*1024:raise HTTPException(413,'设计数据请控制在256KB以内，每份最多200项。')
            chunks.append(chunk)
        try:
            data=json.loads(b''.join(chunks))
            if not isinstance(data,dict) or data.get('simulated') is not True:
                raise ValueError('此入口只接受 simulated:true 的明确仿真数据。')
            case=DesignCase.model_validate(data)
        except (ValueError,ValidationError,UnicodeError) as error:
            raise HTTPException(422,'数据格式无效：请使用下载的JSON示例结构，保持数字、单位和明确的仿真标记。') from error
        c=catalog()
        result=check_case(case,c,source_ok=source_intact(c))
        result.update(id=uuid4().hex,created_at=datetime.now().astimezone().isoformat(timespec='seconds'))
        atomic_json(LAB/'checks'/(result['id']+'.json'),result)
        return result

    @app.post('/api/course/ask')
    def ask(payload:Question,request:Request):
        same_origin(request);c=catalog(require_source=True)
        result=retrieve(payload.question,c,STORE.status()['policy'])
        return result|{'cloud_calls':0,'notice':result.get('notice','')+' 片段为助手转述候选，尚待独立复核。'}

    @app.post('/api/course/experiment')
    def experiment(payload:Empty,request:Request):
        same_origin(request)
        c=catalog(require_source=True)
        try:
            before=fingerprint(c)
            result=run_experiment(c)
            if fingerprint(load_catalog())!=before:raise ValueError('实验期间规则发生变化，结果需重核。')
            return result
        except (OSError,ValueError,KeyError) as error:
            raise HTTPException(409,str(error)) from error

    @app.post('/api/course/rollback')
    def rollback(payload:Rollback,request:Request):
        same_origin(request)
        try:return STORE.rollback(payload.expected_policy_id)
        except (OSError,ValueError,KeyError) as error:raise HTTPException(409,str(error)) from error

    @app.get('/api/course/evidence/{pdf_page}')
    def evidence(pdf_page:int):
        c=catalog(require_source=True)
        if pdf_page not in {r['source']['pdf_page'] for r in c['rules'].values()}:
            raise HTTPException(404,'本课程集合没有整理这页。')
        return FileResponse(LAB/'evidence'/f'pdf-{pdf_page:03}.png',media_type='image/png')

    def report_file(report_id):
        if not re.fullmatch(r'[0-9a-f]{32}',report_id):raise HTTPException(404,'报告编号无效。')
        for folder in ('checks','experiments'):
            p=LAB/folder/(report_id+'.json')
            if p.is_file():return p
        raise HTTPException(404,'没有找到这份实验报告。')

    @app.get('/api/course/reports/{report_id}')
    def report(report_id:str):
        return HTMLResponse(render_lab_report(json.loads(report_file(report_id).read_text(encoding='utf-8'))))

    @app.get('/api/course/reports/{report_id}/data')
    def report_data(report_id:str):
        return FileResponse(report_file(report_id),media_type='application/json',filename='course-report-'+report_id[:8]+'.json')

    @app.get('/api/course/reports/{report_id}/html')
    def report_html(report_id:str):
        html=render_lab_report(json.loads(report_file(report_id).read_text(encoding='utf-8')))
        return HTMLResponse(html,headers={'Content-Disposition':'attachment; filename="course-report-'+report_id[:8]+'.html"'})
