"""Append-only project revisions and check snapshots in a private SQLite DB."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from cad_import import bend_result_labels, design_bends
from design_schema import normalize_design, digest
from record_lists import prepare, removed_ids, grouped, remove_groups, restore_group, report_key


class ProjectConflict(ValueError):
    pass


def now():
    return datetime.now(timezone(timedelta(hours=8), name='Asia/Shanghai')).isoformat(timespec='seconds')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


class ProjectStore:
    def __init__(self, root):
        self.root = Path(root)

    @contextmanager
    def connect(self):
        self.root.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.root / 'projects.sqlite3', timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
                    head_revision INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions (
                    project_id TEXT NOT NULL REFERENCES projects(id), number INTEGER NOT NULL,
                    content_sha256 TEXT NOT NULL, normalized_json TEXT NOT NULL,
                    import_meta_json TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(project_id,number));
                CREATE TABLE IF NOT EXISTS checks (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    content_sha256 TEXT NOT NULL, catalog_sha256 TEXT NOT NULL,
                    report_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY(project_id,revision) REFERENCES revisions(project_id,number));
            ''')
            prepare(db)
            yield db
        finally:
            db.close()

    def create(self, title, description=''):
        title = title.strip()
        if not title or len(title) > 120 or len(description) > 1200:
            raise ValueError('项目名称1～120字，说明最多1200字。')
        identity, stamp = uuid4().hex, now()
        with self.connect() as db:
            db.execute('INSERT INTO projects VALUES(?,?,?,?,?,?)', (identity, title, description, 0, stamp, stamp))
            db.commit()
        return self.get(identity)

    def _project_rows(self, db, include_removed=False):
        hidden = set() if include_removed else removed_ids(db, 'project')
        rows = []
        for r in db.execute('''SELECT p.*,r.content_sha256 FROM projects p LEFT JOIN revisions r
                ON r.project_id=p.id AND r.number=p.head_revision ORDER BY p.updated_at DESC,p.rowid DESC'''):
            row = dict(r)
            if row['id'] in hidden:
                continue
            row['_group_key'] = digest([row['title'], row['description'], row.pop('content_sha256')])
            rows.append(row)
        return rows

    def list(self, selected=None):
        with self.connect() as db:
            return grouped(self._project_rows(db), selected)

    def remove_project(self, identity, expected_group):
        return self.remove_projects([{'id': identity, 'expected_group': expected_group}])

    def remove_projects(self, items):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            result = remove_groups(db, 'project', items, self._project_rows(db))
            db.commit()
            return result

    def restore_list(self, kind, batch):
        if kind not in ('project', 'report'):
            raise ValueError('未知列表。')
        with self.connect() as db:
            result = restore_group(db, kind, batch)
            db.commit()
            return result

    def _check_rows(self, db, project_id=None, include_removed=False):
        hidden = set() if include_removed else removed_ids(db, 'report')
        rows = []
        for r in db.execute('''SELECT c.*,p.title,p.description FROM checks c JOIN projects p
                ON p.id=c.project_id ORDER BY c.created_at DESC,c.rowid DESC'''):
            row = dict(r)
            if row['id'] in hidden or (project_id is not None and row['project_id'] != project_id):
                continue
            report = json.loads(row.pop('report_json'))
            self._verify_report(report)
            row['detail_catalog_sha256'] = report.get('detail_checks', {}).get('catalog_sha256')
            row['_group_key'] = digest([row['title'], row['description'], report_key(report)])
            rows.append(row)
        return rows

    def report_list(self, project_id=None):
        with self.connect() as db:
            rows = self._check_rows(db)
            # Filtering must not reveal duplicate copies hidden in the global list.
            selected = next((r['id'] for r in rows if r['project_id'] == project_id), None)
            return [r for r in grouped(rows, selected) if project_id is None or project_id in r['project_ids']]

    def remove_report(self, identity, expected_group):
        return self.remove_reports([{'id': identity, 'expected_group': expected_group}])

    def remove_reports(self, items):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            result = remove_groups(db, 'report', items, self._check_rows(db))
            db.commit()
            return result

    def get(self, project_id, all_checks=False):
        with self.connect() as db:
            p = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
            if p is None:
                raise KeyError('项目不存在。')
            result = dict(p)
            revisions = db.execute('SELECT number,content_sha256,reason,created_at FROM revisions WHERE project_id=? ORDER BY number DESC', (project_id,)).fetchall()
            result['revisions'] = [dict(r) for r in revisions]
            row = db.execute('SELECT * FROM revisions WHERE project_id=? AND number=?', (project_id, p['head_revision'])).fetchone()
            result['current'] = json.loads(row['normalized_json']) if row else None
            if result['current'] and normalize_design(result['current']['design']) != result['current']:
                raise ValueError('数据版本或派生值不一致，停止使用。')
            result['import_meta'] = json.loads(row['import_meta_json']) if row else None
            if row:
                # Conditions revisions can contain manual supplements. Keep the last import as the display baseline.
                imported = row if row['reason'] != 'UPDATE_CONDITIONS' else db.execute(
                    "SELECT normalized_json,import_meta_json FROM revisions WHERE project_id=? AND number<=? "
                    "AND reason!='UPDATE_CONDITIONS' ORDER BY number DESC LIMIT 1",
                    (project_id, p['head_revision'])).fetchone()
                if imported:
                    original = result['current'] if imported is row else json.loads(imported['normalized_json'])
                    meta = json.loads(imported['import_meta_json'])
                    result['detail_source'] = {'facts': original['design'].get('detail_settings', {}).get('facts', {}),
                                               'bends': design_bends(original['design'], meta.get('bends'))}
                    if meta.get('format') in ('CAD_M5', 'CAD_SEMANTIC'):
                        result['detail_source']['reading'] = {key:meta[key] for key in
                            ('drawing_id','analysis_id','interpretation_id') if meta.get(key)}
            rows = self._check_rows(db, project_id, include_removed=all_checks)
            result['checks'] = rows if all_checks else grouped(rows)
            result['removed_from_list'] = project_id in removed_ids(db, 'project')
            return result

    def save_revision(self, project_id, expected_revision, normalized, import_meta, reason):
        # Recompute derived values and content hash rather than trusting the caller.
        fresh = normalize_design(normalized['design'])
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p = db.execute('SELECT head_revision FROM projects WHERE id=?', (project_id,)).fetchone()
            if p is None:
                raise KeyError('项目不存在。')
            if p['head_revision'] != expected_revision:
                raise ProjectConflict('项目已被其他操作更新，请刷新后重试。')
            previous = db.execute('SELECT content_sha256 FROM revisions WHERE project_id=? AND number=?', (project_id, expected_revision)).fetchone()
            if previous and previous['content_sha256'] == fresh['content_sha256']:
                db.commit()
                return {'revision': expected_revision, 'changed': False}
            revision, stamp = expected_revision + 1, now()
            db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?,?)',
                (project_id, revision, fresh['content_sha256'], encoded(fresh), encoded(import_meta), reason, stamp))
            db.execute('UPDATE projects SET head_revision=?,updated_at=? WHERE id=?', (revision, stamp, project_id))
            db.commit()
        return {'revision': revision, 'changed': True}

    def revision(self, project_id, number=None):
        with self.connect() as db:
            if number is None:
                p = db.execute('SELECT head_revision FROM projects WHERE id=?', (project_id,)).fetchone()
                if p is None:
                    raise KeyError('项目不存在。')
                number = p['head_revision']
            row = db.execute('SELECT normalized_json FROM revisions WHERE project_id=? AND number=?', (project_id, number)).fetchone()
            if row is None:
                raise KeyError('没有这份数据版本。')
            result = json.loads(row['normalized_json'])
            if normalize_design(result['design']) != result:
                raise ValueError('数据版本摘要不一致，停止使用。')
            return number, result

    def save_check(self, project_id, expected_revision, report):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p = db.execute('SELECT head_revision FROM projects WHERE id=?', (project_id,)).fetchone()
            if p is None:
                raise KeyError('项目不存在。')
            if p['head_revision'] != expected_revision:
                raise ProjectConflict('检查过程中数据已更新，请基于新版本重新检查。')
            rev = db.execute('SELECT content_sha256 FROM revisions WHERE project_id=? AND number=?', (project_id, expected_revision)).fetchone()
            if not rev or report['data_sha256'] != rev['content_sha256']:
                raise ProjectConflict('检查结果与数据摘要不匹配。')
            db.execute('INSERT INTO checks VALUES(?,?,?,?,?,?,?)',
                (report['id'], project_id, expected_revision, report['data_sha256'], report['catalog_sha256'], encoded(report), report['created_at']))
            db.commit()

    def report(self, report_id):
        with self.connect() as db:
            row = db.execute('SELECT report_json FROM checks WHERE id=?', (report_id,)).fetchone()
            if row is None:
                raise KeyError('检查报告不存在。')
            report = json.loads(row['report_json'])
            self._verify_report(report)
            return report

    def report_labels(self, report):
        # A later re-import can number the same drawing in the opposite direction.
        with self.connect() as db:
            row = db.execute(
                "SELECT import_meta_json FROM revisions WHERE project_id=? AND number<=? "
                "AND reason!='UPDATE_CONDITIONS' ORDER BY number DESC LIMIT 1",
                (report['project_id'], report['data_revision'])).fetchone()
        locations = json.loads(row['import_meta_json']).get('bends') if row else None
        return bend_result_labels(report['input'], locations)

    @staticmethod
    def _verify_report(report):
        if 'report_sha256' in report or 'replay_input' in report:
            body = {k: v for k, v in report.items() if k != 'report_sha256'}
            if digest(body) != report.get('report_sha256'):
                raise ValueError('报告完整性校验失败，停止展示或导出。')
