"""Content grouping and reversible list removal, separate from immutable records."""
from datetime import datetime, timezone
from uuid import uuid4

from design_schema import digest


class ListConflict(ValueError):
    pass


def prepare(db):
    db.execute('''CREATE TABLE IF NOT EXISTS list_removals (
        kind TEXT NOT NULL, record_id TEXT NOT NULL, batch_id TEXT NOT NULL,
        removed_at TEXT NOT NULL, PRIMARY KEY(kind,record_id))''')


def removed_ids(db, kind):
    return {r[0] for r in db.execute('SELECT record_id FROM list_removals WHERE kind=?', (kind,))}


def grouped(rows, selected=None):
    """Rows arrive newest first. A linked older record may represent its group."""
    groups = {}
    for row in rows:
        groups.setdefault(row['_group_key'], []).append(row)
    result = []
    for key, members in groups.items():
        representative = next((r for r in members if r['id'] == selected), members[0])
        ids = sorted(r['id'] for r in members)
        result.append({k: v for k, v in representative.items() if not k.startswith('_')} | {
            'duplicate_count': len(ids), 'member_ids': ids,
            'group_token': digest([key, ids]),
            'project_ids': sorted({r['project_id'] for r in members if 'project_id' in r})})
    return result


def remove_group(db, kind, identity, expected_group, rows):
    group = next((r for r in grouped(rows) if identity in r['member_ids']), None)
    if group is None:
        raise KeyError(identity)
    if group['group_token'] != expected_group:
        raise ListConflict('列表内容已变化，请刷新后重新删除。')
    batch, stamp = uuid4().hex, datetime.now(timezone.utc).isoformat()
    db.executemany('INSERT INTO list_removals VALUES(?,?,?,?)',
                   [(kind, rid, batch, stamp) for rid in group['member_ids']])
    return {'batch_id': batch, 'removed_count': len(group['member_ids']), 'files_deleted': 0}


def restore_group(db, kind, batch):
    count = db.execute('DELETE FROM list_removals WHERE kind=? AND batch_id=?', (kind, batch)).rowcount
    return {'restored_count': count}


def report_key(report):
    # Keep all input, conditions, rule/evidence versions and results. Only run
    # identity/time and the checksum that includes them are non-semantic here.
    return digest({k: v for k, v in report.items() if k not in {
        'id', 'project_id', 'data_revision', 'created_at', 'report_sha256'}})
