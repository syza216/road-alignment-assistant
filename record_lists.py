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
    return remove_groups(db, kind, [{'id': identity, 'expected_group': expected_group}], rows)


def remove_groups(db, kind, items, rows):
    if not 1 <= len(items) <= 1000:
        raise ValueError('请选择1～1000项记录。')
    groups = grouped(rows)
    by_id = {rid: group for group in groups for rid in group['member_ids']}
    chosen = {}
    # Validate the entire request before writing anything. Callers hold one
    # write transaction so a stale item cannot cause a partial batch deletion.
    for item in items:
        group = by_id.get(item['id'])
        if group is None:
            raise ListConflict('部分记录已不在列表中，请刷新后重新选择。')
        if group['group_token'] != item['expected_group']:
            raise ListConflict('列表内容已变化，请刷新后重新删除。')
        chosen[group['group_token']] = group
    ids = {rid for group in chosen.values() for rid in group['member_ids']}
    batch, stamp = uuid4().hex, datetime.now(timezone.utc).isoformat()
    db.executemany('INSERT INTO list_removals VALUES(?,?,?,?)',
                   [(kind, rid, batch, stamp) for rid in sorted(ids)])
    return {'batch_id': batch, 'removed_count': len(ids), 'group_count': len(chosen), 'files_deleted': 0}


def restore_group(db, kind, batch):
    count = db.execute('DELETE FROM list_removals WHERE kind=? AND batch_id=?', (kind, batch)).rowcount
    return {'restored_count': count}


def report_key(report):
    # Keep all input, conditions, rule/evidence versions and results. Only run
    # identity/time and the checksum that includes them are non-semantic here.
    return digest({k: v for k, v in report.items() if k not in {
        'id', 'project_id', 'data_revision', 'created_at', 'report_sha256'}})
