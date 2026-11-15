"""Read local, content-bound source comparison records; no network/model calls."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from contextlib import closing

from runtime_paths import RUNTIME


def intact(path, digest):
    try:return sha256(Path(path).read_bytes()).hexdigest() == digest
    except OSError:return False


def cad_intact(audit):
    """Resolve the recorded CAD by content, never by the currently selected case."""
    digest = audit['cad_source']['sha256']
    if audit.get('cad_file') and intact(audit['cad_file'], digest):return True
    bindings = RUNTIME / 'source-audit-bindings.json'
    if bindings.is_file():
        path = json.loads(bindings.read_text(encoding='utf-8')).get(digest)
        if path and intact(path, digest):return True
    database = RUNTIME / 'cad/cad.sqlite3'
    if not database.is_file():return False
    from cad_store import CadStore
    store = CadStore(RUNTIME / 'cad')
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT id FROM drawings WHERE dxf_sha256=? AND status=?', (digest,'READY')).fetchall()
    for (identity,) in rows:
        try:
            if intact(store.dxf(identity), digest):return True
        except (ValueError, OSError, KeyError):continue
    return False


def load_source_audit(normalized):
    identity = normalized['content_sha256']
    path = RUNTIME / 'source-audits' / (identity + '.json')
    if not path.is_file():
        return None
    audit = json.loads(path.read_text(encoding='utf-8'))
    if audit.get('design_sha256') != identity:
        raise ValueError('资料核对记录与当前数据摘要不一致。')
    state = []
    for source in audit['sources']:
        original = Path(source['path'])
        valid = intact(original, source['sha256'])
        state.append({'file_name': source['file_name'], 'intact': valid, 'sha256': source['sha256']})
    cad_current = cad_intact(audit)
    current = bool(state) and all(s['intact'] for s in state) and cad_current
    # Paths are local implementation details; filenames and hashes are sufficient in the UI.
    public = {k: v for k, v in audit.items() if k not in ('sources','cad_file')}
    public.update(sources=state, cad_intact=cad_current, current=current,
                  status='CURRENT' if current else 'STALE',
                  notice='资料数值一致性核对；规范判断见项目检查报告。' if current else '本记录绑定的原始资料缺失或摘要变化，按历史记录查看。')
    return public
