"""One durable CAD preparation/extraction task in its own local process."""
import argparse,json,os
from pathlib import Path
import psutil

from cad_store import CadStore,encoded
from cad_geometry import inventory,extract
from cad_convert import convert

def prepare(store,identity):
    store.process(identity,status='RUNNING',phase='CHECKING_SOURCE',pid=os.getpid(),process_created=psutil.Process(os.getpid()).create_time())
    try:
        record=store.get(identity);original=store.original(identity);conversion=None
        if record['kind']=='dwg':
            store.process(identity,phase='CONVERTING_DWG')
            dxf,conversion=convert(original,store.folder(identity)/'work')
        else:dxf=original
        store.process(identity,phase='READING_LAYER_INVENTORY')
        payload=inventory(dxf);store.finish_inventory(identity,payload,dxf,conversion)
    except Exception as error:
        conversion=store.folder(identity)/'work/conversion.json'
        extra={'conversion_json':encoded(json.loads(conversion.read_text(encoding='utf-8')))} if conversion.is_file() else {}
        store.process(identity,status='FAILED',phase='ERROR',error=type(error).__name__+': '+str(error)[:1200],**extra)

def geometry(store,identity):
    store.geometry_process(identity,status='RUNNING',pid=os.getpid(),process_created=psutil.Process(os.getpid()).create_time())
    try:
        job=store.geometry_job(identity);data=extract(store.dxf(job['drawing_id']),**job['settings']);store.finish_geometry(identity,data)
    except Exception as error:store.geometry_process(identity,status='FAILED',error=type(error).__name__+': '+str(error)[:1200])

def recover(store):
    from datetime import datetime
    from cad_store import stamp
    with store.connect() as db:
        jobs=[(False,dict(r)) for r in db.execute("SELECT id,pid,process_created,created_at FROM drawings WHERE status IN ('QUEUED','RUNNING')")]
        jobs +=[(True,dict(r)) for r in db.execute("SELECT id,pid,process_created,created_at FROM geometries WHERE status IN ('QUEUED','RUNNING')")]
    for geometric,job in jobs:
        if (datetime.fromisoformat(stamp())-datetime.fromisoformat(job['created_at'])).total_seconds()<30:continue
        alive=False
        try:
            process=psutil.Process(job['pid']) if job['pid'] else None
            alive=bool(process and abs(process.create_time()-job['process_created'])<.1)
        except (psutil.Error,TypeError):pass
        if not alive:
            if geometric:store.geometry_process(job['id'],status='INTERRUPTED',error='提取进程已结束，可重新创建提取任务。')
            else:store.process(job['id'],status='INTERRUPTED',phase='ERROR',error='转换/清单进程已结束，原文件与日志保留，可显式重试。')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,required=True);parser.add_argument('--id',required=True);parser.add_argument('--action',choices=['prepare','extract'],required=True)
    args=parser.parse_args();store=CadStore(args.root)
    (prepare if args.action=='prepare' else geometry)(store,args.id)
