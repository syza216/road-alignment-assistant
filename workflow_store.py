"""Durable single-worker queue, immutable artifacts and chained workflow events."""
from contextlib import contextmanager
from pathlib import Path
import json, sqlite3
from uuid import uuid4
from design_schema import digest
from project_store import now
from runtime_paths import RUNTIME

def encode(v):return json.dumps(v,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))

class WorkflowStore:
    def __init__(self,root=None):self.root=Path(root or RUNTIME/'workflows')
    @contextmanager
    def connect(self):
        self.root.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.root/'workflow.sqlite3',timeout=30);db.row_factory=sqlite3.Row
        db.executescript('''
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,kind TEXT NOT NULL,status TEXT NOT NULL,
          input TEXT NOT NULL,input_hash TEXT NOT NULL,stage TEXT NOT NULL,done INTEGER NOT NULL,total INTEGER NOT NULL,
          output TEXT,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL,cancel INTEGER NOT NULL DEFAULT 0,attempt INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,kind TEXT NOT NULL,body TEXT NOT NULL,hash TEXT NOT NULL,created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,body TEXT NOT NULL,previous TEXT NOT NULL,hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        ''')
        try:yield db
        finally:db.close()
    def event(self,db,action,body):
        previous=db.execute('SELECT hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        previous=previous[0] if previous else '0'*64
        value={'action':action,'at':now(),'data':body};text=encode(value)
        db.execute('INSERT INTO events(body,previous,hash) VALUES(?,?,?)',(text,previous,digest([previous,value])))
    def events(self):
        with self.connect() as db:rows=db.execute('SELECT * FROM events ORDER BY seq').fetchall()
        previous='0'*64;out=[]
        for r in rows:
            value=json.loads(r['body'])
            if r['previous']!=previous or digest([previous,value])!=r['hash']:raise ValueError('策略事件链完整性失败。')
            previous=r['hash'];out.append({'seq':r['seq'],**value,'sha256':previous})
        return out
    def put(self,kind,body):
        identity=uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?)',(identity,kind,encode(body),digest(body),now()))
            self.event(db,'SAVE_'+kind,{'id':identity,'sha256':digest(body)});db.commit()
        return {'id':identity,'kind':kind,'body':body,'sha256':digest(body)}
    def artifact(self,identity):
        with self.connect() as db:r=db.execute('SELECT * FROM artifacts WHERE id=?',(identity,)).fetchone()
        if not r:raise KeyError(identity)
        body=json.loads(r['body'])
        if digest(body)!=r['hash']:raise ValueError('记录摘要不一致。')
        return {'id':r['id'],'kind':r['kind'],'body':body,'sha256':r['hash'],'created':r['created']}
    def artifacts(self,kind):
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM artifacts WHERE kind=? ORDER BY rowid DESC',(kind,))]
        return [self.artifact(i) for i in ids]
    def submit(self,kind,payload):
        identity=uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,0,0,NULL,NULL,?,?,0,1)',
                (identity,kind,'QUEUED',encode(payload),digest(payload),'QUEUED',now(),now()))
            self.event(db,'TASK_CREATED',{'id':identity,'kind':kind,'input_sha256':digest(payload)});db.commit()
        return self.task(identity)
    def task(self,identity):
        with self.connect() as db:r=db.execute('SELECT * FROM tasks WHERE id=?',(identity,)).fetchone()
        if not r:raise KeyError(identity)
        r=dict(r);r['input']=json.loads(r['input']);r['output']=json.loads(r['output']) if r['output'] else None
        if digest(r['input'])!=r['input_hash']:raise ValueError('任务输入已变化。')
        return r
    def tasks(self):
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM tasks ORDER BY rowid DESC LIMIT 200')]
        return [self.task(i) for i in ids]
    def claim(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM tasks WHERE status='RUNNING'").fetchone():return None
            row=db.execute("SELECT id FROM tasks WHERE status='QUEUED' ORDER BY rowid LIMIT 1").fetchone()
            if not row:return None
            db.execute("UPDATE tasks SET status='RUNNING',stage='STARTING',updated=? WHERE id=?",(now(),row[0]));db.commit()
        return self.task(row[0])
    def progress(self,identity,stage,done,total,output=None):
        with self.connect() as db:
            db.execute('UPDATE tasks SET stage=?,done=?,total=?,output=COALESCE(?,output),updated=? WHERE id=?',
                (stage,done,total,encode(output) if output is not None else None,now(),identity));db.commit()
        if self.task(identity)['cancel']:raise InterruptedError('在已保存的任务边界取消。')
    def finish(self,identity,status,output=None,error=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');db.execute('UPDATE tasks SET status=?,stage=?,output=COALESCE(?,output),error=?,updated=?,done=CASE WHEN ?=\'COMPLETED\' THEN total ELSE done END WHERE id=?',
                (status,status,encode(output) if output is not None else None,error,now(),status,identity))
            self.event(db,'TASK_'+status,{'id':identity,'error':error});db.commit()
    def cancel(self,identity):
        task=self.task(identity)
        if task['status']=='QUEUED':self.finish(identity,'CANCELLED')
        elif task['status']=='RUNNING':
            with self.connect() as db:db.execute('UPDATE tasks SET cancel=1 WHERE id=?',(identity,));db.commit()
        else:raise ValueError('只有排队或运行中的任务可取消。')
        return self.task(identity)
    def recover(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            ids=[r[0] for r in db.execute("SELECT id FROM tasks WHERE status IN ('RUNNING','QUEUED')")]
            for identity in ids:
                db.execute("UPDATE tasks SET status='INTERRUPTED',stage='INTERRUPTED',error=?,updated=? WHERE id=?",('服务重启；已保存结果保留，需手动恢复。',now(),identity))
                self.event(db,'TASK_INTERRUPTED',{'id':identity})
            db.commit()
    def resume(self,identity):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            r=db.execute('SELECT status FROM tasks WHERE id=?',(identity,)).fetchone()
            if not r or r[0] not in ('INTERRUPTED','CANCELLED','ERROR'):raise ValueError('任务不处于可恢复状态。')
            db.execute("UPDATE tasks SET status='QUEUED',cancel=0,error=NULL,attempt=attempt+1,updated=? WHERE id=?",(now(),identity))
            self.event(db,'TASK_RESUMED',{'id':identity});db.commit()
        return self.task(identity)
    def setting(self,key,default=None):
        with self.connect() as db:r=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return json.loads(r[0]) if r else default
    def activate(self,candidate_id,expected_id,actor,note,attested,rollback=False):
        if not attested or not actor.strip() or not note.strip():raise ValueError('需要使用者填写姓名、依据并明确确认。')
        self.events()
        candidate=self.artifact(candidate_id) if candidate_id!='BASELINE' else None
        if candidate and (candidate['kind']!='EXPERIMENT' or not candidate['body'].get('gate_passed')):raise ValueError('策略未通过冻结后的评价。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');r=db.execute("SELECT value FROM settings WHERE key='active'").fetchone();current=json.loads(r[0]) if r else 'BASELINE'
            if current!=expected_id:raise ValueError('活动策略已变化，请刷新。')
            if rollback:
                rows=db.execute('SELECT body FROM events ORDER BY seq').fetchall()
                known={'BASELINE'}|{json.loads(x[0])['data']['to'] for x in rows if json.loads(x[0])['action'] in ('ACTIVATE','ROLLBACK')}
                if candidate_id not in known:raise ValueError('只能回退到曾启用的策略。')
            db.execute("INSERT OR REPLACE INTO settings VALUES('active',?)",(encode(candidate_id),))
            self.event(db,'ROLLBACK' if rollback else 'ACTIVATE',{'from':current,'to':candidate_id,'actor':actor,'note':note,'human_attestation':True});db.commit()
        return {'active':candidate_id}

STORE=WorkflowStore()
