"""Private CAD originals, durable extraction jobs and immutable route selections."""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from hashlib import sha256
import json,re,sqlite3
from pathlib import Path
from uuid import uuid4

from retrieval_common import atomic_json,fingerprint
from runtime_paths import RUNTIME
from cad_geometry import CadError
from cad_route import analyze
from record_lists import prepare, grouped, remove_groups, restore_group

def stamp():return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
def valid_id(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):raise KeyError(value)
    return value
def encoded(value):return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))

class CadStore:
    def __init__(self,root=None):self.root=Path(root or RUNTIME/'cad')
    @contextmanager
    def connect(self):
        self.root.mkdir(parents=True,exist_ok=True);db=sqlite3.connect(self.root/'cad.sqlite3',timeout=20);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript('''CREATE TABLE IF NOT EXISTS drawings(
              id TEXT PRIMARY KEY,filename TEXT NOT NULL,kind TEXT NOT NULL,source_sha256 TEXT NOT NULL,bytes INTEGER NOT NULL,
              status TEXT NOT NULL,phase TEXT NOT NULL,error TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
              pid INTEGER,process_created REAL,dxf_sha256 TEXT,dxf_relative TEXT,inventory_sha256 TEXT,conversion_json TEXT,retry_of TEXT);
              CREATE TABLE IF NOT EXISTS geometries(id TEXT PRIMARY KEY,drawing_id TEXT NOT NULL REFERENCES drawings(id),
              status TEXT NOT NULL,error TEXT,settings_json TEXT NOT NULL,result_sha256 TEXT,created_at TEXT NOT NULL,
              pid INTEGER,process_created REAL);
              CREATE TABLE IF NOT EXISTS analyses(id TEXT PRIMARY KEY,geometry_id TEXT NOT NULL REFERENCES geometries(id),
              result_sha256 TEXT NOT NULL,created_at TEXT NOT NULL);''')
            prepare(db)
            yield db
        finally:db.close()
    def folder(self,drawing_id):return self.root/'drawings'/valid_id(drawing_id)
    def create(self,content,filename,*,retry_of=None):
        name=Path(filename.replace('\\','/')).name
        if not 1<=len(name)<=180 or any(ord(c)<32 for c in name):raise CadError('文件名无效。')
        kind=Path(name).suffix.lower().removeprefix('.')
        if kind not in ('dwg','dxf') or not 0<len(content)<=32*1024*1024:raise CadError('请选择不超过32MB的DWG或DXF。')
        identity=uuid4().hex;folder=self.folder(identity);folder.mkdir(parents=True)
        (folder/('original.'+kind)).write_bytes(content);now=stamp()
        with self.connect() as db:
            db.execute('INSERT INTO drawings(id,filename,kind,source_sha256,bytes,status,phase,created_at,updated_at,retry_of) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (identity,name,kind,sha256(content).hexdigest(),len(content),'QUEUED','WAITING',now,now,retry_of));db.commit()
        return self.get(identity)
    def get(self,drawing_id):
        valid_id(drawing_id)
        with self.connect() as db:row=db.execute('SELECT * FROM drawings WHERE id=?',(drawing_id,)).fetchone()
        if not row:raise KeyError(drawing_id)
        result=dict(row);conversion=result.pop('conversion_json');result['conversion']=json.loads(conversion) if conversion else None
        with self.connect() as db:result['geometry_jobs']=[self._geometry_row(r) for r in db.execute('SELECT * FROM geometries WHERE drawing_id=? ORDER BY rowid DESC',(drawing_id,))]
        with self.connect() as db:result['analyses']=[dict(r) for r in db.execute('SELECT a.id,a.geometry_id,a.created_at FROM analyses a JOIN geometries g ON g.id=a.geometry_id WHERE g.drawing_id=? ORDER BY a.rowid DESC LIMIT 20',(drawing_id,))]
        return result
    def _drawing_rows(self,db,selected=None):
        rows=[dict(r) for r in db.execute('''WITH ranked AS (
                SELECT id,filename,kind,status,phase,error,created_at,source_sha256,
                    MAX(rowid) OVER (PARTITION BY kind,source_sha256) AS _latest_order,
                    ROW_NUMBER() OVER (PARTITION BY kind,source_sha256 ORDER BY
                        CASE WHEN id=? THEN 0 WHEN status IN ('QUEUED','RUNNING') THEN 1
                             WHEN status='READY' THEN 2 ELSE 3 END, rowid DESC) AS _rank
                FROM drawings WHERE NOT EXISTS (SELECT 1 FROM list_removals
                    WHERE kind='drawing' AND record_id=drawings.id)
            ) SELECT * FROM ranked ORDER BY _latest_order DESC,_rank''',(selected,))]
        for row in rows:
            row['_group_key']=fingerprint([row['kind'],row['source_sha256']])
            row['title']=row['filename']
        return rows
    def list(self,selected=None):
        if selected is not None:valid_id(selected)
        with self.connect() as db:
            rows=grouped(self._drawing_rows(db,selected),selected)
        # Linked old records remain selectable, even beyond the visible limit.
        rows.sort(key=lambda r:0 if r['id']==selected else 1)
        return [r|{'reading_count':r['duplicate_count']} for r in rows[:50]]
    def remove_drawing(self,drawing_id,expected_group):
        return self.remove_drawings([{'id':drawing_id,'expected_group':expected_group}])
    def remove_drawings(self,items):
        for item in items:valid_id(item['id'])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            result=remove_groups(db,'drawing',items,self._drawing_rows(db))
            db.commit()
            return result
    def restore_drawings(self,batch):
        valid_id(batch)
        with self.connect() as db:
            result=restore_group(db,'drawing',batch)
            db.commit()
            return result
    def original(self,drawing_id):
        record=self.get(drawing_id);path=self.folder(drawing_id)/('original.'+record['kind'])
        if sha256(path.read_bytes()).hexdigest()!=record['source_sha256']:raise CadError('CAD上传原件摘要变化。')
        return path
    def dxf(self,drawing_id):
        record=self.get(drawing_id);self.original(drawing_id)
        if record['status']!='READY':raise CadError('图纸尚未完成转换与清单检查。')
        folder=self.folder(drawing_id);path=(folder/record['dxf_relative']).resolve()
        if not path.is_relative_to(folder.resolve()) or sha256(path.read_bytes()).hexdigest()!=record['dxf_sha256']:raise CadError('DXF转换结果摘要变化。')
        return path
    def inventory(self,drawing_id):
        record=self.get(drawing_id);self.dxf(drawing_id)
        payload=json.loads((self.folder(drawing_id)/'inventory.json').read_text(encoding='utf-8'))
        if fingerprint(payload)!=record['inventory_sha256']:raise CadError('图层清单摘要不一致。')
        return payload
    def process(self,drawing_id,**fields):
        allowed={'status','phase','error','pid','process_created','dxf_sha256','dxf_relative','inventory_sha256','conversion_json'}
        if not fields or set(fields)-allowed:raise ValueError('未知CAD任务字段。')
        fields['updated_at']=stamp()
        with self.connect() as db:
            db.execute('UPDATE drawings SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),valid_id(drawing_id)));db.commit()
        with (self.folder(drawing_id)/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(encoded({'at':stamp(),**fields})+'\n')
    def finish_inventory(self,drawing_id,payload,dxf,conversion):
        self.original(drawing_id);atomic_json(self.folder(drawing_id)/'inventory.json',payload)
        self.process(drawing_id,status='READY',phase='INVENTORY_READY',error=None,dxf_relative=str(Path(dxf).relative_to(self.folder(drawing_id))),
            dxf_sha256=sha256(Path(dxf).read_bytes()).hexdigest(),inventory_sha256=fingerprint(payload),conversion_json=encoded(conversion) if conversion else None)
    def create_geometry(self,drawing_id,settings):
        inventory=self.inventory(drawing_id)
        if not set(settings['layers'])<={v['name'] for v in inventory['layers']}:raise CadError('选择了不存在的图层。')
        identity=uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO geometries(id,drawing_id,status,settings_json,created_at) VALUES(?,?,?,?,?)',
                (identity,drawing_id,'QUEUED',encoded(settings),stamp()));db.commit()
        self.geometry_folder(identity).mkdir(parents=True)
        return self.geometry_job(identity)
    def _geometry_row(self,row):
        result=dict(row);result['settings']=json.loads(result.pop('settings_json'));return result
    def geometry_job(self,identity):
        with self.connect() as db:row=db.execute('SELECT * FROM geometries WHERE id=?',(valid_id(identity),)).fetchone()
        if not row:raise KeyError(identity)
        return self._geometry_row(row)
    def geometry_folder(self,identity):return self.root/'geometries'/valid_id(identity)
    def geometry_process(self,identity,**fields):
        if not fields or set(fields)-{'status','error','pid','process_created','result_sha256'}:raise ValueError('未知几何任务字段。')
        with self.connect() as db:
            db.execute('UPDATE geometries SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),valid_id(identity)));db.commit()
    def finish_geometry(self,identity,payload):
        job=self.geometry_job(identity);self.dxf(job['drawing_id'])
        atomic_json(self.geometry_folder(identity)/'geometry.json',payload)
        self.geometry_process(identity,status='READY',result_sha256=fingerprint(payload),error=None)
    def geometry(self,identity):
        job=self.geometry_job(identity)
        if job['status']!='READY':raise CadError('图层几何尚未读取完成。')
        dxf=self.dxf(job['drawing_id']);payload=json.loads((self.geometry_folder(identity)/'geometry.json').read_text(encoding='utf-8'))
        if fingerprint(payload)!=job['result_sha256'] or payload['dxf_sha256']!=sha256(dxf.read_bytes()).hexdigest():raise CadError('提取几何与当前DXF版本不一致。')
        return payload
    def analyze(self,identity,request):
        geometry=self.geometry(identity);job=self.geometry_job(identity);drawing=self.get(job['drawing_id'])
        result=analyze(geometry,self.inventory(job['drawing_id']),request)
        result.update(id=uuid4().hex,geometry_id=identity,drawing_id=job['drawing_id'],source={
            'filename':drawing['filename'],'source_sha256':drawing['source_sha256'],'dxf_sha256':geometry['dxf_sha256']},created_at=stamp())
        path=self.root/'analyses'/(result['id']+'.json');atomic_json(path,result)
        with self.connect() as db:
            db.execute('INSERT INTO analyses VALUES(?,?,?,?)',(result['id'],identity,fingerprint(result),result['created_at']));db.commit()
        return result
    def analysis(self,identity,*,workbench=False):
        with self.connect() as db:row=db.execute('SELECT * FROM analyses WHERE id=?',(valid_id(identity),)).fetchone()
        if not row:raise KeyError(identity)
        result=json.loads((self.root/'analyses'/(identity+'.json')).read_text(encoding='utf-8'));geometry=self.geometry(row['geometry_id'])
        if fingerprint(result)!=row['result_sha256'] or result['geometry_sha256']!=fingerprint(geometry):raise CadError('路线选择快照摘要变化。')
        if workbench:
            units = result['units']
            old_default = (result['request']['unit_choice']=='FILE' and units['kind']=='UNKNOWN'
                           and units['file_declaration']['insunits']==0
                           and result['station_evidence']['meter_consistency_candidate'])
            if old_default or ('curve_details' not in result and units['factor_to_m'] is not None):
                # A read-only preview. Saving to a project first creates a new verified selection.
                updated = analyze(geometry,self.inventory(result['drawing_id']),result['request'])
                return result | updated | {'preview_only':True}
        return result

STORE=CadStore()
