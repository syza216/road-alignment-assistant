"""Automatic drawing interpretation and evidence exports, all local."""
import csv
import io
import json
from html import escape
from pathlib import Path
from typing import Literal

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response, HTMLResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from cad_api import Strict, act, payload
from cad_semantics import analyze, classify, to_design, VERSION
from cad_store import STORE, valid_id
from project_store import ProjectStore
from project_api import project_status
from retrieval_common import atomic_json, fingerprint
from runtime_paths import SOURCE, RUNTIME


class Options(Strict):
    kind: Literal['AUTO','PROFILE','SECTIONS','STANDARD']='AUTO'
    annotation_unit: Literal['m','cm','mm']='m'
    target_width_m: float | None=Field(default=None,gt=0,le=200,allow_inf_nan=False)
    target_crossfall_pct: float | None=Field(default=None,ge=0,le=100,allow_inf_nan=False)
    max_gap_m: float=Field(default=100.,gt=0,le=1000,allow_inf_nan=False)


class Save(Strict):
    project_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    expected_revision:int=Field(ge=0)
    ordinary_slopes:bool=False


def install_semantic_routes(app,store=STORE,projects=None):
    projects=projects or ProjectStore(RUNTIME/'projects')

    def read(drawing_id,result_id):
        store.inventory(drawing_id);valid_id(result_id)
        record=json.loads((store.folder(drawing_id)/'interpretations'/(result_id+'.json')).read_text(encoding='utf8'))
        if fingerprint(record['result'])!=record['sha256']:raise ValueError('识别记录校验失败。')
        return record['result']

    @app.get('/drawing-review')
    def page():return FileResponse(SOURCE/'static/drawing-review.html')

    @app.get('/api/cad/drawings/{drawing_id}/recognition')
    def recognition(drawing_id:str):
        return act(lambda:{'kind':classify(store.inventory(drawing_id)),'version':VERSION})

    @app.post('/api/cad/drawings/{drawing_id}/interpret')
    async def interpret(drawing_id:str,request:Request):
        options=await payload(request,Options)
        def action():
            drawing=store.get(drawing_id);inv=store.inventory(drawing_id)
            result=analyze(store.dxf(drawing_id),inv,drawing['filename'],drawing['source_sha256'],
                options.kind,options.annotation_unit,{'width':options.target_width_m,'crossfall':options.target_crossfall_pct},options.max_gap_m)
            result['drawing_id']=drawing_id;result['options']=options.model_dump()
            identity=fingerprint(result)[:32];result['id']=identity
            atomic_json(store.folder(drawing_id)/'interpretations'/(identity+'.json'),{'result':result,'sha256':fingerprint(result)})
            return result
        return await run_in_threadpool(lambda:act(action))

    @app.get('/api/cad/drawings/{drawing_id}/interpretations/{result_id}')
    def result(drawing_id:str,result_id:str):return act(lambda:read(drawing_id,result_id))

    @app.post('/api/cad/drawings/{drawing_id}/interpretations/{result_id}/import')
    async def save(drawing_id:str,result_id:str,request:Request):
        options=await payload(request,Save)
        def action():
            result=read(drawing_id,result_id);normalized=to_design(result,options.ordinary_slopes)
            saved=projects.save_revision(options.project_id,options.expected_revision,normalized,
                {'format':'CAD_SEMANTIC','drawing_id':drawing_id,'interpretation_id':result_id,
                 'source_sha256':result['source_sha256'],'recognizer':result.get('version','UNKNOWN')},'IMPORT_CAD_SEMANTIC')
            return project_status(projects.get(options.project_id),projects)|{'save':saved}
        return await run_in_threadpool(lambda:act(action))

    @app.get('/api/cad/drawings/{drawing_id}/interpretations/{result_id}/export')
    def export(drawing_id:str,result_id:str,format:Literal['json','csv','html']='json'):
        result=act(lambda:read(drawing_id,result_id))
        if format=='json':return JSONResponse(result,headers={'Content-Disposition':'attachment; filename="drawing-interpretation.json"'})
        if format=='html':
            body=['<!doctype html><meta charset="utf-8"><title>图纸自动提取报告</title><style>body{font:16px system-ui;max-width:1100px;margin:40px auto;padding:20px}td,th{padding:8px;border:1px solid #ccc}table{border-collapse:collapse}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>',
                '<h1>图纸自动提取报告</h1><p>'+escape(result['filename'])+'</p><p>标注单位：'+escape(result['annotation_unit'])+'；原件SHA256：'+result['source_sha256']+'</p>',
                '<p>检查类型：标注一致性、几何关系及使用者输入的项目目标。规范阈值检查由纵断面参数导入后的项目报告提供。</p>']
            def table(title,headers,rows):
                body.append('<h2>'+title+'</h2><table><tr>'+''.join('<th>'+escape(h)+'</th>' for h in headers)+'</tr>')
                for row in rows:body.append('<tr>'+''.join('<td>'+escape(str(v if v is not None else '—'))+'</td>' for v in row)+'</tr>')
                body.append('</table>')
            if result.get('grades'):table('纵坡',['编号','坡度 %','完整坡长（标注单位）'],[[g['id'],g['grade_pct'],g['length']] for g in result['grades']])
            if result.get('vertical_curves'):table('竖曲线',['编号','类型','R','T','L=2T'],[[c['id'],'凸形' if c['metric']=='crest_radius' else '凹形' if c['metric']=='sag_radius' else '未确定',c['radius'],c['tangent'],c['length']] for c in result['vertical_curves']])
            if result.get('sections'):table('横断面参数',['桩号','左路基宽 m','右路基宽 m','设计高程 m','填方面积 m²','挖方面积 m²'],[[s['station']]+[s['values'].get(k) for k in ('left_width','right_width','design_elevation','fill_area','cut_area')] for s in result['sections']])
            if result.get('standard_parameters'):table('标准断面',['类型','部位','数值','单位'],[[s['kind'],s['label'],s['value'],s['unit']] for s in result['standard_parameters']])
            if result.get('checks'):table('检查结果',['项目','实际值','对照值','结果'],[[c['label'],c['actual'],c['expected'],'通过' if c['status']=='PASS' else '发现差异'] for c in result['checks']])
            if result.get('earthwork'):
                e=result['earthwork'];body.append('<h2>土方估算</h2><p>'+escape(e['method'])+'</p>')
                table('估算汇总',['挖方 m³','填方 m³','已连接区间','跳过区间'],[[round(e['cut_m3'],3),round(e['fill_m3'],3),len(e['intervals']),len(e['skipped'])]])
            if result['issues']:body.append('<h2>读取问题</h2><ul>'+''.join('<li>'+escape(s)+'</li>' for s in result['issues'])+'</ul>')
            body.append('<details><summary>完整来源记录与计算明细</summary><pre>'+escape(json.dumps(result,ensure_ascii=False,indent=2))+'</pre></details>')
            return HTMLResponse(''.join(body))
        out=io.StringIO();writer=csv.writer(out);writer.writerow(['类别','编号或桩号','参数','数值','单位','源对象'])
        for m in result['measurements']:writer.writerow(['纵断面',m['id'],m['metric'],m['value'],m['unit'],' / '.join(m['evidence'][0]['source_path'])])
        for s in result.get('sections',[]):
            for k,v in s['values'].items():writer.writerow(['横断面',s['station'],k,v,'m²' if k.endswith('area') else '%' if k.endswith('crossfall') else 'm',' / '.join(s['evidence'][0]['source_path'])])
        for p in result.get('standard_parameters',[]):writer.writerow(['标准断面',p['label'],p['kind'],p['value'],p['unit'],' / '.join(p['evidence'][0]['source_path'])])
        for p in result.get('side_slopes',[]):writer.writerow(['边坡标注',p['station'],'坡率1:n',p['ratio'],'ratio',' / '.join(p['evidence'][0]['source_path'])])
        # Prevent spreadsheet formula interpretation of externally supplied labels.
        safe=io.StringIO();safe_writer=csv.writer(safe)
        for row in csv.reader(io.StringIO(out.getvalue())):safe_writer.writerow([("'"+s if s.startswith(('=','+','@')) else s) for s in row])
        return Response('\ufeff'+safe.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="drawing-parameters.csv"'})
