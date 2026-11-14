"""Loopback CAD preparation, layer extraction, route selection and project import."""
import json,os,subprocess,sys
from pathlib import Path
from typing import Literal
import psutil
from fastapi import HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse
from pydantic import BaseModel,ConfigDict,Field,ValidationError
from starlette.concurrency import run_in_threadpool

from runtime_paths import SOURCE,RUNTIME
from review_api import same_origin
from cad_store import STORE,valid_id
from cad_convert import converter_info,KNOWN_DWG
from cad_worker import recover
from cad_import import design_from_analysis
from project_store import ProjectStore,ProjectConflict
from project_api import project_status,RemoveRecord,RemoveBatch
from record_lists import ListConflict

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True)
class Empty(Strict):pass
class Layers(Strict):
    layers:list[str]=Field(min_length=1,max_length=20)
    include_hidden:bool=False
class RouteSelection(Strict):
    segment_ids:list[str]=Field(min_length=1,max_length=10000)
    unit_choice:Literal['FILE','UNKNOWN','m','mm','cm','in','ft','INFERRED_METERS']='FILE'
    unit_basis:str=Field(default='',max_length=1200)
    acknowledge_unit_conflict:bool=False
    tolerance:float=Field(gt=0,le=10000,allow_inf_nan=False)
    tolerance_unit:Literal['m','DRAWING_UNITS']='DRAWING_UNITS'
    start_choice:Literal['A','B']='A'
    role_confirmed:bool=False
    role_basis:str=Field(default='',max_length=1200)
class Import(Strict):
    project_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    expected_revision:int=Field(ge=0)
    mode:Literal['ACTUAL','SIMULATION']='ACTUAL'
    scenario_speed_kmh:int|None=Field(default=None,ge=1,le=200)

async def raw_body(request,limit):
    same_origin(request);data=bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>limit:raise HTTPException(413,'输入超过大小限制。')
        data.extend(chunk)
    return bytes(data)
async def payload(request,model):
    try:return model.model_validate_json(await raw_body(request,1024*1024))
    except ValidationError as error:raise HTTPException(422,'；'.join(e['msg'] for e in error.errors()[:3])) from error
def act(action):
    try:return action()
    except (ProjectConflict,ListConflict) as error:raise HTTPException(409,str(error)) from error
    except KeyError:raise HTTPException(404,'CAD文件、任务或路线选择记录不存在。') from None
    except (ValueError,OSError) as error:raise HTTPException(422,str(error)[:1400]) from error

def launch(store,identity,action):
    from workflow_worker import enqueue
    valid_id(identity);fields={'pid':os.getpid(),'process_created':psutil.Process().create_time()}
    if action=='prepare':store.process(identity,**fields)
    else:store.geometry_process(identity,**fields)
    drawing=store.get(identity if action=='prepare' else store.geometry_job(identity)['drawing_id'])
    return enqueue('CAD_PREPARE' if action=='prepare' else 'CAD_EXTRACT',{'root':str(store.root),'id':identity,
        'source_sha256':drawing['source_sha256'],'version':'m5-wcs-v1'})


def install_cad_routes(app,store=STORE,project_store=None):
    projects=project_store or ProjectStore(RUNTIME/'projects')
    @app.get('/cad')
    def page():return FileResponse(SOURCE/'static/cad.html')
    @app.get('/api/cad/status')
    def status():
        import ezdxf
        return {'converter':act(converter_info),'parser':'ezdxf'+ezdxf.__version__+' / m5-wcs-v1','cloud_calls':0}
    @app.get('/api/cad/drawings')
    def drawings(selected:str|None=None):
        recover(store)
        return act(lambda:{'drawings':store.list(selected),'cloud_calls':0})
    @app.post('/api/cad/drawings/remove-batch')
    async def remove_drawings(request:Request):
        data=await payload(request,RemoveBatch)
        return act(lambda:store.remove_drawings([item.model_dump() for item in data.items]))
    @app.post('/api/cad/drawings/{drawing_id}/remove')
    async def remove_drawing(drawing_id:str,request:Request):
        data=await payload(request,RemoveRecord)
        return act(lambda:store.remove_drawing(drawing_id,data.expected_group))
    @app.post('/api/cad/drawings/removed/{batch}/restore')
    async def restore_drawings(batch:str,request:Request):
        await payload(request,Empty)
        return act(lambda:store.restore_drawings(batch))
    @app.post('/api/cad/drawings')
    async def upload(request:Request,filename:str='drawing.dxf'):
        content=await raw_body(request,32*1024*1024)
        def action():
            job=store.create(content,filename);launch(store,job['id'],'prepare');return store.get(job['id'])
        return await run_in_threadpool(lambda:act(action))
    @app.post('/api/cad/main-example')
    async def example(request:Request):
        await payload(request,Empty)
        def action():
            # Only the specifically supplied local course case; arbitrary paths are not an API input.
            config=json.loads((RUNTIME/'case-config.json').read_text(encoding='utf-8'))
            from hashlib import sha256
            content=KNOWN_DWG.read_bytes()
            if sha256(content).hexdigest()!=config['original_dwg']['sha256']:raise ValueError('已登记主案例DWG原件摘要变化。')
            job=store.create(content,KNOWN_DWG.name);launch(store,job['id'],'prepare');return store.get(job['id'])
        return await run_in_threadpool(lambda:act(action))
    @app.get('/api/cad/drawings/{drawing_id}')
    def drawing(drawing_id:str):recover(store);return act(lambda:store.get(drawing_id))
    @app.get('/api/cad/drawings/{drawing_id}/inventory')
    def layer_inventory(drawing_id:str):
        data=act(lambda:store.inventory(drawing_id))
        # Older immutable inventories remain intact; enrich this response from the same verified DXF.
        if any('modelspace_types' not in layer for layer in data['layers']):
            import ezdxf
            from collections import defaultdict,Counter
            native=defaultdict(Counter)
            for e in ezdxf.readfile(store.dxf(drawing_id)).modelspace():native[str(e.dxf.get('layer','0'))][e.dxftype()]+=1
            for layer in data['layers']:
                direct=native[layer['name']];layer['modelspace_types']=dict(direct)
                layer['candidate_reason']='原生ARC '+str(direct.get('ARC',0))+'个；展开后ARC '+str(layer['types'].get('ARC',0))+'个。数量仅供选择，不能确认道路用途'
                layer['candidate_score']=10*min(50,direct.get('ARC',0))+min(50,direct.get('LWPOLYLINE',0)+direct.get('POLYLINE',0)+direct.get('LINE',0))
            data['layers'].sort(key=lambda layer:(-layer['candidate_score'],layer['name']))
        return {k:v for k,v in data.items() if k!='texts'}|{'text_count':len(data['texts'])}
    @app.get('/api/cad/drawings/{drawing_id}/dxf')
    def download_dxf(drawing_id:str):return FileResponse(act(lambda:store.dxf(drawing_id)),media_type='application/dxf',filename='converted-copy.dxf')
    @app.get('/api/cad/drawings/{drawing_id}/conversion')
    def conversion(drawing_id:str):return act(lambda:store.get(drawing_id)['conversion'])
    @app.get('/api/cad/drawings/{drawing_id}/conversion-log')
    def conversion_log(drawing_id:str):
        store.get(drawing_id);path=store.folder(drawing_id)/'work/converter-console.log'
        if not path.is_file():raise HTTPException(404,'本任务没有转换控制台日志。')
        return FileResponse(path,media_type='application/octet-stream',filename='converter-console.log')
    @app.post('/api/cad/drawings/{drawing_id}/retry')
    async def retry(drawing_id:str,request:Request):
        await payload(request,Empty)
        def action():
            previous=store.get(drawing_id)
            if previous['status'] not in ('FAILED','INTERRUPTED'):raise ValueError('只有失败或中断任务可创建重试。')
            job=store.create(store.original(drawing_id).read_bytes(),previous['filename'],retry_of=drawing_id)
            launch(store,job['id'],'prepare');return store.get(job['id'])
        return await run_in_threadpool(lambda:act(action))
    @app.post('/api/cad/drawings/{drawing_id}/geometry')
    async def extract(drawing_id:str,request:Request):
        data=await payload(request,Layers)
        def action():
            if len(data.layers)!=len(set(data.layers)):raise ValueError('图层选择重复。')
            job=store.create_geometry(drawing_id,data.model_dump());launch(store,job['id'],'extract');return job
        return await run_in_threadpool(lambda:act(action))
    @app.get('/api/cad/geometries/{identity}/job')
    def geometry_job(identity:str):recover(store);return act(lambda:store.geometry_job(identity))
    @app.get('/api/cad/geometries/{identity}')
    def geometry(identity:str):return act(lambda:store.geometry(identity))
    @app.post('/api/cad/geometries/{identity}/analyze')
    async def route(identity:str,request:Request):
        data=await payload(request,RouteSelection)
        return await run_in_threadpool(lambda:act(lambda:store.analyze(identity,data.model_dump())))
    @app.get('/api/cad/analyses/{identity}')
    def analysis(identity:str):return act(lambda:store.analysis(identity))
    @app.get('/api/cad/analyses/{identity}/export')
    def export(identity:str):return JSONResponse(act(lambda:store.analysis(identity)),headers={'Content-Disposition':'attachment; filename="cad-route-evidence.json"'})
    @app.get('/api/cad/analyses/{identity}/design')
    def export_design(identity:str,mode:Literal['ACTUAL','SIMULATION']='ACTUAL',scenario_speed_kmh:int|None=None):
        if scenario_speed_kmh is not None and not 1<=scenario_speed_kmh<=200:raise HTTPException(422,'演示速度应为1～200km/h。')
        data=act(lambda:design_from_analysis(store.analysis(identity),mode,scenario_speed_kmh))
        return JSONResponse(data['design'],headers={'Content-Disposition':'attachment; filename="cad-design-v2.json"'})
    @app.post('/api/cad/analyses/{identity}/import')
    async def import_project(identity:str,request:Request):
        data=await payload(request,Import)
        def action():
            analysis=store.analysis(identity);normalized=design_from_analysis(analysis,data.mode,data.scenario_speed_kmh)
            saved=projects.save_revision(data.project_id,data.expected_revision,normalized,
                {'format':'CAD_M5','analysis_id':identity,'geometry_id':analysis['geometry_id'],'drawing_id':analysis['drawing_id'],
                 'source_sha256':analysis['source']['source_sha256'],'dxf_sha256':analysis['source']['dxf_sha256']},'IMPORT_CAD_M5')
            return project_status(projects.get(data.project_id),projects)|{'save':saved}
        return await run_in_threadpool(lambda:act(action))
