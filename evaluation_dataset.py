"""Portable, frozen evaluation inputs, kept outside source and production rules."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from design_schema import normalize_design

MAX_BYTES = 768 * 1024
SPLITS = ('development', 'validation', 'final')


def validate_dataset(data, snapshot=None):
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('评价集需要 schema_version=1。')
    if not re.fullmatch(r'doc-[a-f0-9]{24}', str(data.get('document_id', ''))):
        raise ValueError('评价集缺少有效的 document_id。')
    if not re.fullmatch(r'[a-f0-9]{64}', str(data.get('chunks_revision', ''))):
        raise ValueError('评价集缺少切片版本摘要 chunks_revision。')
    if not isinstance(data.get('authorship'), str) or not 1 <= len(data['authorship'].strip()) <= 240:
        raise ValueError('请记录评价答案的整理来源 authorship。')
    questions = data.get('questions')
    cases = data.get('numeric_cases')
    if not isinstance(questions, list) or not 3 <= len(questions) <= 500:
        raise ValueError('评价集需要 3～500 个问题。')
    if not isinstance(cases, list) or not 1 <= len(cases) <= 1000:
        raise ValueError('评价集需要 1～1000 个数值回归案例。')
    ids, texts, groups = set(), set(), {}
    for row in questions:
        if not isinstance(row, dict): raise ValueError('每个问题必须是对象。')
        for key, limit in (('id', 120), ('group', 120), ('question', 600)):
            if not isinstance(row.get(key), str) or not 1 <= len(row[key].strip()) <= limit:
                raise ValueError('问题字段 ' + key + ' 缺失或过长。')
            if row[key] != row[key].strip(): raise ValueError('问题字段 ' + key + ' 不应包含首尾空格。')
        if row['id'] in ids or row['question'].strip() in texts:
            raise ValueError('评价集包含重复的问题编号或问题文字。')
        ids.add(row['id']); texts.add(row['question'].strip())
        if row.get('split') not in SPLITS: raise ValueError('问题需分为 development、validation、final 三组。')
        groups.setdefault(row['split'], set()).add(row['group'])
        required = row.get('required_ids')
        if not isinstance(required, list) or any(not isinstance(v, str) or not v for v in required) or len(set(required)) != len(required):
            raise ValueError('required_ids 必须是无重复的证据编号列表。')
        status = row.get('status', 'RETRIEVED')
        if status not in ('RETRIEVED', 'OUT_OF_SCOPE') or (status == 'RETRIEVED') != bool(required):
            raise ValueError('范围内问题需给出预期证据；范围外问题使用 OUT_OF_SCOPE 和空证据列表。')
    if set(groups) != set(SPLITS): raise ValueError('缺少开发、验证或最终留出集。')
    for i, split in enumerate(SPLITS):
        if not any(q['split'] == split and q['required_ids'] for q in questions):
            raise ValueError('每个集合至少需要一道有依据的范围内问题。')
        for other in SPLITS[i + 1:]:
            if groups[split] & groups[other]: raise ValueError('同一条款组不能跨开发、验证和最终集合。')
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get('id'), str) or not case['id'].strip() or case['id'] in ids:
            raise ValueError('数值案例需要互不重复的编号。')
        ids.add(case['id'])
        design = normalize_design(case.get('input'))
        expected = case.get('expected')
        if not isinstance(expected, dict) or set(expected) != {m['id'] for m in design['design']['measurements']}:
            raise ValueError('数值案例的 expected 必须覆盖其每个测量项。')
        if any(v not in ('MEETS', 'BELOW_MIN', 'ABOVE_MAX', 'NEEDS_REVIEW') for v in expected.values()):
            raise ValueError('数值案例含未知的预期比较结果。')
    if snapshot is not None:
        if data['document_id'] != snapshot['document_id'] or data['chunks_revision'] != snapshot['revision']:
            raise ValueError('评价集对应的规范或切片版本与当前资料不一致。')
        known = {p['entry_id'] for p in snapshot['parents']}
        if any(not set(q['required_ids']) <= known for q in questions):
            raise ValueError('评价集含当前规范中不存在的证据编号。')
    return data


def summary(data, fingerprint, filename='evaluation.json'):
    return {'filename': filename, 'sha256': fingerprint, 'document_id': data['document_id'],
            'chunks_revision': data['chunks_revision'], 'authorship': data['authorship'],
            'questions': len(data['questions']), 'splits': dict(Counter(q['split'] for q in data['questions'])),
            'numeric_cases': len(data['numeric_cases'])}


def canonical_bytes(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode('utf-8')


def final_was_used(store, fingerprint):
    registration = store.setting('dataset', {})
    imported = registration.get('prior_final_evaluated', False) and registration.get('sha256') == fingerprint
    return bool(imported or any(a['body']['dataset_sha256'] == fingerprint
                               for kind in ('EXPERIMENT','FINAL_EVALUATION_STARTED') for a in store.artifacts(kind)))


def export(store):
    data, fingerprint = load(store)
    return {**data, '_evaluation_history': {
        'dataset_sha256': sha256(canonical_bytes(data)).hexdigest(),
        'prior_final_evaluated': final_was_used(store, fingerprint),
        'source': 'LOCAL_EXPERIMENT_RECORDS_AND_IMPORTED_HISTORY'}}


def register(content, filename, chunks, store):
    if len(content.encode('utf-8')) > MAX_BYTES: raise ValueError('评价集文件最大 768KB。')
    try: data = json.loads(content)
    except (ValueError, TypeError): raise ValueError('评价集不是有效 JSON。') from None
    if not isinstance(data, dict): raise ValueError('评价集必须是 JSON 对象。')
    history = data.pop('_evaluation_history', None)
    validate_dataset(data)
    try: snapshot = chunks.load(data['document_id'])
    except KeyError: raise ValueError('评价集对应的规范尚未登记，请先在规范资料页导入同版本资料。') from None
    except OSError: raise ValueError('规范切片文件无法读取，请在规范资料页检查文件或重新导入。') from None
    if snapshot is None: raise ValueError('请先导入评价集对应的规范资料和切片。')
    validate_dataset(data, snapshot)
    # Canonical bytes make the portable file and its registered hash reproducible.
    raw = canonical_bytes(data)
    fingerprint = sha256(raw).hexdigest()
    prior_final = False
    if history is not None:
        if not isinstance(history, dict) or history.get('dataset_sha256') != fingerprint or type(history.get('prior_final_evaluated')) is not bool:
            raise ValueError('导出的评价集使用记录与内容不一致。')
        prior_final = history['prior_final_evaluated']
    if store.setting('dataset'):
        try:
            previous, previous_hash = load(store)
            if previous == data: prior_final = prior_final or final_was_used(store, previous_hash)
        except (ValueError, OSError, KeyError): pass
    folder = store.root / 'datasets'; folder.mkdir(parents=True, exist_ok=True)
    target = folder / (fingerprint + '.json')
    if not target.exists():
        temporary=folder/('.dataset-'+uuid4().hex+'.tmp')
        temporary.write_bytes(raw)
        temporary.replace(target)
    if target.read_bytes() != raw:
        raise ValueError('已有冻结评价文件内容异常，请核查运行数据。')
    record = {'file': target.name, 'sha256': fingerprint,
              'filename': Path(filename.replace('\\', '/')).name[:180] or 'evaluation.json',
              'prior_final_evaluated': prior_final}
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("INSERT OR REPLACE INTO settings VALUES('dataset',?)", (json.dumps(record, ensure_ascii=False),))
        store.event(db, 'REGISTER_DATASET', summary(data, fingerprint, record['filename']))
        db.commit()
    return summary(data, fingerprint, record['filename'])


def load(store):
    registration = store.setting('dataset')
    if not registration: raise ValueError('请先导入评价集，再运行策略评估。')
    if registration.get('file'):
        name = registration['file']
        if not re.fullmatch(r'[a-f0-9]{64}\.json', name): raise ValueError('评价集文件记录无效。')
        path = store.root / 'datasets' / name
    else:
        # Read-only compatibility with previously registered local experiments.
        path = Path(registration['path'])
    try: raw = path.read_bytes()
    except OSError: raise ValueError('评价集文件不在本机，请从原电脑导出后重新导入。') from None
    if len(raw) > MAX_BYTES: raise ValueError('评价集文件超过 768KB。')
    if sha256(raw).hexdigest() != registration['sha256']: raise ValueError('评价集内容已变化，请重新导入并冻结版本。')
    data = validate_dataset(json.loads(raw))
    return data, registration['sha256']
