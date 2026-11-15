"""Append-only rules, hash-bound human events and explicit activation."""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from document_store import DocumentStore
from knowledge_store import ChunkStore
from retrieval_common import fingerprint
from rule_schema import METRICS,RuleBody
from rule_builder import build_rules,validate_binding
from runtime_paths import RUNTIME

from local_settings import rule_document
def stamp():return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
def encoded(value):return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def cell_key(t):return str(t['speed_kmh'])+':'+t['value_cell']['entry_id']+':'+str(t['value_cell']['row'])+':'+str(t['value_cell']['col'])

class RuleConflict(ValueError):pass

class RuleStore:
    def __init__(self,root=None,chunks=None):
        self.root=Path(root or RUNTIME/'rule-library')
        self.chunks=chunks or ChunkStore(DocumentStore(RUNTIME/'documents'))

    @contextmanager
    def connect(self):
        self.root.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.root/'rules.sqlite3',timeout=20);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript('''CREATE TABLE IF NOT EXISTS rule_versions (
              rule_id TEXT NOT NULL,version INTEGER NOT NULL,content_sha256 TEXT NOT NULL,
              body_json TEXT NOT NULL,created_at TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(rule_id,version));
              CREATE TABLE IF NOT EXISTS rule_events (
              seq INTEGER PRIMARY KEY AUTOINCREMENT,rule_id TEXT NOT NULL,version INTEGER NOT NULL,
              event_json TEXT NOT NULL,event_sha256 TEXT NOT NULL,
              FOREIGN KEY(rule_id,version) REFERENCES rule_versions(rule_id,version));''')
            yield db
        finally:db.close()

    def snapshot(self):
        document=rule_document(self.root/'rules.sqlite3')
        if document is None:raise ValueError('尚未选择规则规范。请先导入资料，再用 configure.py --rule-document 指定规范编号。')
        value=self.chunks.load(document)
        if value is None:raise ValueError('尚无可用规则资料。请导入规范并完成条款整理。')
        return value

    def _events(self,db,rule_id):
        events=[];previous=None
        for row in db.execute('SELECT * FROM rule_events WHERE rule_id=? ORDER BY seq',(rule_id,)):
            event=json.loads(row['event_json'])
            if (row['event_sha256']!=fingerprint(event) or event['previous_sha256']!=previous
                or event['rule_id']!=rule_id or event['version']!=row['version']):raise ValueError('规则复核事件链摘要不一致。')
            events.append(event|{'event_sha256':row['event_sha256'],'seq':row['seq']});previous=row['event_sha256']
        return events

    def _record(self,db,rule_id,version=None,snapshot=None):
        row=db.execute('SELECT * FROM rule_versions WHERE rule_id=? '+('ORDER BY version DESC LIMIT 1' if version is None else 'AND version=?'),
                       (rule_id,) if version is None else (rule_id,version)).fetchone()
        if not row:raise KeyError(rule_id)
        body=json.loads(row['body_json'])
        if fingerprint(body)!=row['content_sha256'] or RuleBody.model_validate(body).model_dump()!=body:raise ValueError('规则内容摘要或结构不一致。')
        events=self._events(db,rule_id);own=[e for e in events if e['version']==row['version']]
        state='UNVERIFIED';active=False
        for e in own:
            expected={'content_sha256':row['content_sha256'],'document_sha256':body['document_sha256'],
                      'chunks_revision':body['chunks_revision']}
            if e['bindings']!=expected:raise ValueError('规则事件绑定了不同内容或规范版本。')
            action=e['action']
            if action=='VERIFY':state='VERIFIED';active=False
            elif action=='REVOKE':state='UNVERIFIED';active=False
            elif action=='RETIRE':state='RETIRED';active=False
            elif action=='ACTIVATE':
                if state!='VERIFIED':raise ValueError('未复核规则存在异常激活事件。')
                active=True
            elif action=='DEACTIVATE':active=False
            else:raise ValueError('未知规则复核事件。')
        head=db.execute('SELECT MAX(version) FROM rule_versions WHERE rule_id=?',(rule_id,)).fetchone()[0]
        current=False;problem=None
        try:validate_binding(body,snapshot or self.snapshot());current=True
        except (ValueError,KeyError,OSError) as error:problem=str(error)
        active=active and row['version']==head and current and state=='VERIFIED'
        return {'rule_id':rule_id,'version':row['version'],'content_sha256':row['content_sha256'],'body':body,
            'created_at':row['created_at'],'reason':row['reason'],'review_state':state,
            'effective_state':state if current else 'UNVERIFIED','source_current':current,'binding_issue':problem,
            'is_head':row['version']==head,'active':active,'review_events':own,
            'versions':[dict(r) for r in db.execute('SELECT version,content_sha256,created_at,reason FROM rule_versions WHERE rule_id=? ORDER BY version DESC',(rule_id,))]}

    def detail(self,rule_id,version=None):
        with self.connect() as db:return self._record(db,rule_id,version)

    def evidence(self,record):
        body=record['body'];path=self.chunks.folder(body['document_id'])/(body['chunks_revision']+'.json')
        saved=json.loads(path.read_text(encoding='utf-8'))
        if fingerprint(saved)!=body['chunks_revision'] or saved['document_version']!=body['document_sha256']:
            raise ValueError('历史来源快照摘要不一致。')
        parents=[p for p in saved['parents'] if p['entry_id'] in body['source_entry_ids']]
        if {p['entry_id'] for p in parents}!=set(body['source_entry_ids']):raise ValueError('来源快照缺少绑定条款。')
        return parents

    def publish(self,bodies,reason,expected=None):
        snapshot=self.snapshot()
        if not bodies or len({b['rule_id'] for b in bodies})!=len(bodies):raise ValueError('规则编号重复或候选集为空。')
        for body in bodies:validate_binding(body,snapshot)
        saved=[]
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for body in bodies:
                identity=body['rule_id'];head=db.execute('SELECT version,content_sha256 FROM rule_versions WHERE rule_id=? ORDER BY version DESC LIMIT 1',(identity,)).fetchone()
                if expected and 'by_rule' in expected:
                    actual=(head['version'],head['content_sha256']) if head else None
                    if actual!=expected['by_rule'][identity]:raise RuleConflict('候选刷新期间规则发生变化，请重试。')
                elif expected and (head is None or (head['version'],head['content_sha256'])!=(expected['version'],expected['content_sha256'])):
                    raise RuleConflict('规则版本已变化，请刷新后再创建修订。')
                digest=fingerprint(body);changed=not head or head['content_sha256']!=digest
                version=(head['version']+1 if head else 1) if changed else head['version']
                if changed:db.execute('INSERT INTO rule_versions VALUES(?,?,?,?,?,?)',(identity,version,digest,encoded(body),stamp(),reason))
                saved.append({'rule_id':identity,'version':version,'content_sha256':digest,'changed':changed})
            if self.snapshot()['revision']!=snapshot['revision']:raise RuleConflict('发布期间规范资料发生变化。')
            db.commit()
        return saved

    def build(self):
        bodies=build_rules(self.snapshot());heads={}
        with self.connect() as db:
            for body in bodies:
                head=db.execute('SELECT version,content_sha256,body_json FROM rule_versions WHERE rule_id=? ORDER BY version DESC LIMIT 1',(body['rule_id'],)).fetchone()
                heads[body['rule_id']]=(head['version'],head['content_sha256']) if head else None
                if head:
                    old=json.loads(head['body_json'])
                    if old|{'revision_note':''}==body:body['revision_note']=old['revision_note']
        return self.publish(bodies,'SOURCE_TABLE_BUILD',{'by_rule':heads})

    def revise_note(self,rule_id,version,content_sha256,note):
        record=self.detail(rule_id)
        if len(note.strip())<3 or len(note)>1200:raise ValueError('修订说明应为3～1200字。')
        body=record['body']|{'revision_note':note.strip()}
        return self.publish([body],'USER_CANDIDATE_REVISION',{'version':version,'content_sha256':content_sha256})[0]

    def event(self,rule_id,payload):
        if payload.get('human_attestation') is not True:raise ValueError('请由实际复核人提交本人核对声明。')
        reviewer=payload.get('reviewer','').strip();note=payload.get('note','').strip()
        if not reviewer or len(reviewer)>80 or not 3<=len(note)<=1200:raise ValueError('请填写实际复核人及至少3字的核对依据/操作原因。')
        action=payload['action'];snapshot=self.snapshot()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');record=self._record(db,rule_id,snapshot=snapshot)
            if (record['version'],record['content_sha256'])!=(payload['expected_version'],payload['expected_content_sha256']):raise RuleConflict('规则已变化，本次核对未提交。')
            if action in ('VERIFY','ACTIVATE') and not record['source_current']:raise RuleConflict('规范或来源绑定已变化，不能复核或激活旧内容。')
            if action=='VERIFY':
                if record['review_state']=='RETIRED':raise ValueError('已停用规则请创建新候选版本。')
                wanted=[cell_key(t) for t in record['body']['thresholds']];checked=payload.get('checked_cells',[])
                if len(checked)!=len(wanted) or set(checked)!=set(wanted):raise ValueError('请逐格核对全部速度列的数值。')
                if any(payload.get('checklist',{}).get(k) is not True for k in ['headers_and_level','units','applicability','pages']):raise ValueError('需核对表头类别、单位、适用条件和两种页码。')
            elif action=='ACTIVATE':
                if record['review_state']!='VERIFIED':raise ValueError('只有当前版本已复核的规则可以激活。')
            elif action not in ('REVOKE','RETIRE','DEACTIVATE'):raise ValueError('未知操作。')
            all_events=self._events(db,rule_id)
            event={'id':uuid4().hex,'rule_id':rule_id,'version':record['version'],'action':action,
                'reviewer':reviewer,'note':note,'human_attestation':True,'created_at':stamp(),
                'bindings':{k:record['body'][k] for k in ('document_sha256','chunks_revision')}|{'content_sha256':record['content_sha256']},
                'checked_cells':payload.get('checked_cells',[]) if action=='VERIFY' else [],
                'checklist':payload.get('checklist',{}) if action=='VERIFY' else {},
                'previous_sha256':all_events[-1]['event_sha256'] if all_events else None}
            db.execute('INSERT INTO rule_events(rule_id,version,event_json,event_sha256) VALUES(?,?,?,?)',
                (rule_id,record['version'],encoded(event),fingerprint(event)))
            if self.snapshot()['revision']!=snapshot['revision']:raise RuleConflict('提交期间规范资料发生变化。')
            db.commit()
        return self.detail(rule_id)

    def bundle(self):
        snapshot=self.snapshot()
        with self.connect() as db:
            ids=[r[0] for r in db.execute('SELECT DISTINCT rule_id FROM rule_versions ORDER BY rule_id')]
            records=[self._record(db,identity,snapshot=snapshot) for identity in ids]
        if {r['body']['metric'] for r in records}!=set(METRICS) or len(records)!=7:raise ValueError('七类M4候选规则尚未完整构建，请运行build_rules.py。')
        compact=[{k:r[k] for k in ('rule_id','version','content_sha256','review_state','effective_state','source_current','active')}|
                 {'event_hashes':[e['event_sha256'] for e in r['review_events']]} for r in records]
        return {'schema_version':1,'library_version':'m4-v1','rules':records,'catalog_sha256':fingerprint(compact),
                'document_id':snapshot['document_id'],'chunks_revision':snapshot['revision'],'cloud_calls':0,
                'summary':{'rules':7,'thresholds':sum(len(r['body']['thresholds']) for r in records),
                'verified':sum(r['effective_state']=='VERIFIED' for r in records),'active':sum(r['active'] for r in records),
                'stale':sum(not r['source_current'] for r in records)}}

STORE=RuleStore()
