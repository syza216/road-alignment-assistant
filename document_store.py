"""Content-addressed PDF originals, durable parse jobs, and append-only corrections."""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json
import os
import re
import sqlite3

import pymupdf

SCHEMA_VERSION = 1


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def fingerprint(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.write-' + uuid4().hex[:12] + '.tmp')
    with temp.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


class DocumentConflict(ValueError):
    pass


class DocumentStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / 'documents.sqlite3'
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS documents(
              id TEXT PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, metadata TEXT NOT NULL,
              created TEXT NOT NULL, page_count INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS mappings(
              document_id TEXT NOT NULL, pdf_page INTEGER NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(document_id,pdf_page));
            CREATE TABLE IF NOT EXISTS runs(
              id TEXT PRIMARY KEY, document_id TEXT NOT NULL, created TEXT NOT NULL,
              updated TEXT NOT NULL, status TEXT NOT NULL, settings TEXT NOT NULL,
              pid INTEGER, process_created REAL, error TEXT);
            CREATE TABLE IF NOT EXISTS run_pages(
              run_id TEXT NOT NULL, pdf_page INTEGER NOT NULL, state TEXT NOT NULL,
              attempt INTEGER NOT NULL DEFAULT 0, output TEXT, error TEXT,
              PRIMARY KEY(run_id,pdf_page));
            CREATE TABLE IF NOT EXISTS annotations(
              id TEXT PRIMARY KEY, document_id TEXT NOT NULL, run_id TEXT,
              pdf_page INTEGER, block_id TEXT, created TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS annotations_page ON annotations(document_id,pdf_page,created);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def folder(self, document_id):
        if not re.fullmatch(r'doc-[0-9a-f]{24}', document_id):
            raise KeyError(document_id)
        with self.connect() as db:
            row = db.execute('SELECT sha256 FROM documents WHERE id=?', (document_id,)).fetchone()
        if not row:
            raise KeyError(document_id)
        legacy = self.root / document_id / row['sha256']
        return legacy if legacy.is_dir() else self.root / document_id / ('v-' + row['sha256'][:16])

    def register(self, content, filename, *, title='', standard_code='', edition='', source_description='用户本机提供，来源待核实。'):
        if not isinstance(content, bytes) or not content.startswith(b'%PDF-'):
            raise ValueError('请选择有效的 PDF 文件。')
        if len(content) > 32 * 1024 * 1024:
            raise ValueError('PDF 最大32MB。')
        digest = sha256(content).hexdigest()
        doc_id = 'doc-' + digest[:24]
        safe_name = Path(filename.replace('\\', '/')).name[:180] or 'standard.pdf'
        with self.connect() as db:
            existing = db.execute('SELECT id FROM documents WHERE sha256=?', (digest,)).fetchone()
            if existing:
                return self.get(existing['id']), True
        sizes = []
        try:
            with pymupdf.open(stream=content, filetype='pdf') as pdf:
                if pdf.needs_pass:
                    raise ValueError('暂不接受加密 PDF，请提供可以直接读取的副本。')
                if not 1 <= len(pdf) <= 1000:
                    raise ValueError('PDF 页数应为1～1000页。')
                for page in pdf:
                    sizes.append([round(page.rect.width, 4), round(page.rect.height, 4)])
                metadata = {'schema_version': SCHEMA_VERSION, 'id': doc_id,
                            'document_version': 'sha256:' + digest, 'sha256': digest,
                            'original_filename': safe_name, 'bytes': len(content), 'page_count': len(pdf),
                            'title': title or safe_name.removesuffix('.pdf'), 'standard_code': standard_code,
                            'edition': edition, 'source_description': source_description,
                            'registered_at': now(), 'technical_integrity': 'ALL_PAGES_OPENED',
                            'checks': {'source_authenticity': 'PENDING', 'errata': 'PENDING',
                                       'version_applicability': 'PENDING', 'independent_review': 'PENDING'},
                            'pdf_metadata': {k: str(v)[:500] for k, v in (pdf.metadata or {}).items() if v}}
        except pymupdf.FileDataError as error:
            raise ValueError('PDF 损坏或无法读取。') from error
        legacy = self.root / doc_id / digest
        folder = legacy if legacy.is_dir() else self.root / doc_id / ('v-' + digest[:16])
        folder.mkdir(parents=True, exist_ok=True)
        original = folder / 'original.pdf'
        # Competing identical registrations can only publish identical bytes.
        if not original.exists():
            temp = folder / (uuid4().hex + '.pdf.tmp')
            temp.write_bytes(content)
            os.replace(temp, original)
        atomic_json(folder / 'registration.json', metadata)
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO documents VALUES(?,?,?,?,?)',
                       (doc_id, digest, json.dumps(metadata, ensure_ascii=False), metadata['registered_at'], len(sizes)))
            for index, size in enumerate(sizes):
                mapping = {'page_idx': index, 'pdf_page': index + 1, 'printed_page': None,
                           'candidate_printed_page': None, 'mapping_state': 'UNKNOWN',
                           'content_kind': 'UNKNOWN', 'width_pt': size[0], 'height_pt': size[1]}
                db.execute('INSERT OR IGNORE INTO mappings VALUES(?,?,?)', (doc_id, index + 1, json.dumps(mapping)))
        return self.get(doc_id), False

    def list(self):
        with self.connect() as db:
            rows = db.execute('SELECT id FROM documents ORDER BY created DESC,id').fetchall()
        return [self.get(row['id'], include_pages=False) for row in rows]

    def intact(self, document_id):
        with self.connect() as db:
            row = db.execute('SELECT sha256 FROM documents WHERE id=?', (document_id,)).fetchone()
        if not row:
            raise KeyError(document_id)
        original = self.folder(document_id) / 'original.pdf'
        return original.is_file() and sha256(original.read_bytes()).hexdigest() == row['sha256']

    def get(self, document_id, *, include_pages=True):
        with self.connect() as db:
            row = db.execute('SELECT metadata FROM documents WHERE id=?', (document_id,)).fetchone()
            if not row:
                raise KeyError(document_id)
            result = json.loads(row['metadata'])
            rows = db.execute('SELECT payload FROM mappings WHERE document_id=? ORDER BY pdf_page', (document_id,)).fetchall()
            runs = db.execute('SELECT id FROM runs WHERE document_id=? ORDER BY created DESC,id DESC', (document_id,)).fetchall()
        pages = [json.loads(row['payload']) for row in rows]
        for page in pages:
            page['parse_state'] = 'UNPARSED'
        result['runs'] = [self.run(row['id']) for row in runs]
        # Newer incomplete jobs do not erase older completed pages.
        for run in reversed(result['runs']):
            for page in run['pages']:
                if page['state'] in ('SUCCESS', 'NEEDS_REVIEW', 'FAILED'):
                    pages[page['pdf_page'] - 1].update(parse_state=page['state'], run_id=run['id'],
                                                      attempt=page['attempt'], error=page['error'])
        counts = {state: sum(p['parse_state'] == state for p in pages)
                  for state in ('UNPARSED', 'SUCCESS', 'NEEDS_REVIEW', 'FAILED')}
        result['coverage'] = counts
        result['source_intact'] = self.intact(document_id)
        result['mapping_count'] = sum(p['printed_page'] is not None for p in pages)
        if include_pages:
            result['pages'] = pages
        return result

    def mapping(self, document_id, pdf_page):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM mappings WHERE document_id=? AND pdf_page=?', (document_id, pdf_page)).fetchone()
        if not row:
            raise KeyError(pdf_page)
        return json.loads(row['payload'])

    def update_mapping(self, document_id, pdf_page, *, printed_page, content_kind, actor, basis):
        if actor not in ('ASSISTANT_VISUAL', 'USER_RECORDED') or not basis.strip():
            raise ValueError('页码登记需要明确的记录者类型和原页依据。')
        if content_kind not in ('MAIN_TEXT', 'COMMENTARY', 'FRONT_MATTER', 'OTHER', 'UNKNOWN'):
            raise ValueError('内容类型无效。')
        if printed_page is not None and (not isinstance(printed_page, str) or not re.fullmatch(r'[0-9IVXLCDMivxlcdm-]{1,20}', printed_page)):
            raise ValueError('印刷页码应为数字、罗马数字或留空。')
        previous = self.mapping(document_id, pdf_page)
        record = {**previous, 'printed_page': printed_page, 'content_kind': content_kind,
                  'mapping_state': actor, 'mapping_basis': basis, 'mapping_updated': now()}
        with self.connect() as db:
            db.execute('UPDATE mappings SET payload=? WHERE document_id=? AND pdf_page=?',
                       (json.dumps(record, ensure_ascii=False), document_id, pdf_page))
            payload = {'type': 'PAGE_MAPPING', 'actor': actor, 'before': previous, 'after': record,
                       'independent_human_review': False}
            db.execute('INSERT INTO annotations VALUES(?,?,?,?,?,?,?)',
                       (uuid4().hex, document_id, None, pdf_page, None, now(), json.dumps(payload, ensure_ascii=False)))
        return record

    def set_candidate_mapping(self, document_id, pdf_page, candidate):
        record = self.mapping(document_id, pdf_page)
        record['candidate_printed_page'] = candidate
        with self.connect() as db:
            db.execute('UPDATE mappings SET payload=? WHERE document_id=? AND pdf_page=?',
                       (json.dumps(record, ensure_ascii=False), document_id, pdf_page))

    def classify_range(self, document_id, first, last, content_kind, *, basis):
        """Document-boundary inference, separate from per-page printed-number review."""
        if content_kind not in ('MAIN_TEXT', 'COMMENTARY', 'FRONT_MATTER', 'OTHER') or not basis.strip():
            raise ValueError('内容分区需要类型和边界依据。')
        count = self.get(document_id)['page_count']
        if not 1 <= first <= last <= count:
            raise ValueError('内容分区超出页序范围。')
        with self.connect() as db:
            for number in range(first, last + 1):
                row = db.execute('SELECT payload FROM mappings WHERE document_id=? AND pdf_page=?', (document_id, number)).fetchone()
                mapping = json.loads(row['payload'])
                mapping.update(content_kind=content_kind, content_kind_basis={'kind': 'ASSISTANT_BOUNDARY_INFERENCE',
                               'range': [first, last], 'basis': basis, 'independent_human_review': False})
                db.execute('UPDATE mappings SET payload=? WHERE document_id=? AND pdf_page=?',
                           (json.dumps(mapping, ensure_ascii=False), document_id, number))
            payload = {'type': 'CONTENT_CLASSIFICATION', 'actor': 'ASSISTANT_BOUNDARY_INFERENCE',
                       'range': [first, last], 'content_kind': content_kind, 'basis': basis,
                       'independent_human_review': False}
            db.execute('INSERT INTO annotations VALUES(?,?,?,?,?,?,?)',
                       (uuid4().hex, document_id, None, None, None, now(), json.dumps(payload, ensure_ascii=False)))

    def create_run(self, document_id, pages, engine, *, retry_of=None):
        document = self.get(document_id)
        if not document['source_intact']:
            raise ValueError('保存的 PDF 摘要已变化，停止解析。')
        if engine not in ('auto', 'native', 'ocr', 'mineru'):
            raise ValueError('解析器无效。')
        if retry_of:
            parent = self.run(retry_of)
            if parent['document_id'] != document_id or parent['status'] in ('QUEUED', 'RUNNING'):
                raise DocumentConflict('只能重试本规范中已经结束的任务。')
            pages = [p['pdf_page'] for p in parent['pages'] if p['state'] in ('FAILED', 'QUEUED', 'RUNNING')]
            if not pages:
                raise ValueError('该任务没有失败或中断的页面。')
        selected = sorted(set(pages))
        if not selected or any(type(p) is not int or not 1 <= p <= document['page_count'] for p in selected):
            raise ValueError('所选 PDF 页序超出文件范围。')
        run_id = uuid4().hex
        settings = {'pages': selected, 'engine': engine, 'retry_of': retry_of,
                    'parser_contract': 'page-block-v1', 'dpi': 180, 'cloud_calls': 0}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM runs WHERE status IN ('QUEUED','RUNNING')").fetchone():
                raise DocumentConflict('已有本地解析任务运行中，请等待完成。')
            timestamp = now()
            db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?)',
                       (run_id, document_id, timestamp, timestamp, 'QUEUED', json.dumps(settings), None, None, None))
            for page in selected:
                attempt = 0
                if retry_of:
                    attempt = next(p['attempt'] for p in parent['pages'] if p['pdf_page'] == page)
                db.execute('INSERT INTO run_pages(run_id,pdf_page,state,attempt) VALUES(?,?,?,?)',
                           (run_id, page, 'QUEUED', attempt))
        return self.run(run_id)

    def run(self, run_id):
        if not re.fullmatch(r'[0-9a-f]{32}', run_id):
            raise KeyError(run_id)
        with self.connect() as db:
            row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise KeyError(run_id)
            pages = db.execute('SELECT * FROM run_pages WHERE run_id=? ORDER BY pdf_page', (run_id,)).fetchall()
        result = dict(row)
        result['settings'] = json.loads(result['settings'])
        result['pages'] = [{k: p[k] for k in ('pdf_page', 'state', 'attempt', 'error')} for p in pages]
        result['total'] = len(pages)
        result['done'] = sum(p['state'] in ('SUCCESS', 'NEEDS_REVIEW', 'FAILED') for p in pages)
        result['failed'] = sum(p['state'] == 'FAILED' for p in pages)
        result['needs_review'] = sum(p['state'] == 'NEEDS_REVIEW' for p in pages)
        return result

    def process(self, run_id, *, pid=None, created=None, status='RUNNING', error=None):
        with self.connect() as db:
            db.execute('UPDATE runs SET pid=COALESCE(?,pid),process_created=COALESCE(?,process_created),status=COALESCE(?,status),updated=?,error=? WHERE id=?',
                       (pid, created, status, now(), error, run_id))

    def start_page(self, run_id, page):
        with self.connect() as db:
            db.execute("UPDATE run_pages SET state='RUNNING',attempt=attempt+1,error=NULL WHERE run_id=? AND pdf_page=?", (run_id, page))
            db.execute('UPDATE runs SET updated=? WHERE id=?', (now(), run_id))

    def finish_page(self, run_id, page, *, state, output=None, error=None):
        with self.connect() as db:
            db.execute('UPDATE run_pages SET state=?,output=?,error=? WHERE run_id=? AND pdf_page=?',
                       (state, output, error, run_id, page))
            db.execute('UPDATE runs SET updated=? WHERE id=?', (now(), run_id))

    def page(self, document_id, page, run_id=None):
        mapping = self.mapping(document_id, page)
        with self.connect() as db:
            latest = db.execute('SELECT p.run_id,p.state,p.error FROM run_pages p JOIN runs r ON r.id=p.run_id WHERE r.document_id=? AND p.pdf_page=? ORDER BY r.created DESC,r.id DESC LIMIT 1', (document_id, page)).fetchone()
            if run_id:
                row = db.execute('SELECT p.*,r.document_id FROM run_pages p JOIN runs r ON r.id=p.run_id WHERE p.run_id=? AND p.pdf_page=? AND r.document_id=?', (run_id, page, document_id)).fetchone()
            else:
                row = db.execute('SELECT p.*,r.document_id FROM run_pages p JOIN runs r ON r.id=p.run_id WHERE r.document_id=? AND p.pdf_page=? AND p.output IS NOT NULL ORDER BY r.created DESC,r.id DESC LIMIT 1', (document_id, page)).fetchone()
            annotations = db.execute('SELECT * FROM annotations WHERE document_id=? AND pdf_page=? ORDER BY created,id', (document_id, page)).fetchall()
        result = {'mapping': mapping, 'parse': None, 'annotations': [],
                  'latest_attempt': dict(latest) if latest else None}
        if row and row['output']:
            path = self.folder(document_id) / row['output']
            result['parse'] = json.loads(path.read_text(encoding='utf-8'))
            if fingerprint(result['parse']['blocks']) != result['parse']['blocks_sha256']:
                raise ValueError('解析块摘要不一致。')
            if result['parse'].get('raw_artifact_sha256'):
                raw = self.folder(document_id) / result['parse']['raw_artifact']
                if sha256(raw.read_bytes()).hexdigest() != result['parse']['raw_artifact_sha256']:
                    raise ValueError('原始解析记录摘要不一致。')
            for block in result['parse']['blocks']:
                block['printed_page'] = mapping['printed_page']
                block['content_kind'] = mapping['content_kind']
        result['annotations'] = [{**dict(a), 'payload': json.loads(a['payload'])} for a in annotations]
        return result

    def annotate(self, document_id, page, run_id, block_id, payload):
        if payload.get('actor') not in ('ASSISTANT_VISUAL', 'USER_RECORDED') or not str(payload.get('basis', '')).strip():
            raise ValueError('修订或核对需要明确记录者类型和原页依据。')
        parsed = self.page(document_id, page, run_id)['parse']
        if not parsed or (block_id and block_id not in {b['block_id'] for b in parsed['blocks']}):
            raise ValueError('没有找到对应的解析块。')
        record = {**payload, 'independent_human_review': False}
        annotation_id = uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO annotations VALUES(?,?,?,?,?,?,?)',
                       (annotation_id, document_id, run_id, page, block_id, now(), json.dumps(record, ensure_ascii=False, allow_nan=False)))
        return annotation_id
