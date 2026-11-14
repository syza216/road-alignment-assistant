"""Read local, content-bound source comparison records; no network/model calls."""
from hashlib import sha256
import json
from pathlib import Path

from runtime_paths import RUNTIME


def load_source_audit(normalized, cad_source):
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
        valid = original.is_file() and sha256(original.read_bytes()).hexdigest() == source['sha256']
        state.append({'file_name': source['file_name'], 'intact': valid, 'sha256': source['sha256']})
    current = all(s['intact'] for s in state) and audit['cad_source'] == cad_source
    # Paths are local implementation details; filenames and hashes are sufficient in the UI.
    public = {k: v for k, v in audit.items() if k != 'sources'}
    public.update(sources=state, current=current,
                  status='CURRENT' if current else 'STALE',
                  notice='资料数值一致性核对；不代表规范审查通过。' if current else '原始资料缺失、摘要变化或CAD案例已变化；此记录仅作历史参考。')
    return public
