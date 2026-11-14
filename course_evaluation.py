"""Fixed external benchmarks with literal expectations and explicit authorship."""
from hashlib import sha256
from pathlib import Path
import json

from course_rules import LAB, DesignCase, check_case
from course_retrieval import retrieve
from evidence_search import fingerprint


def datasets(catalog):
    registration = json.loads((LAB / 'dataset-registration.json').read_text(encoding='utf-8'))
    root = Path(registration['directory']).resolve()
    manifest_file = root / 'manifest-v1.json'
    if sha256(manifest_file.read_bytes()).hexdigest() != registration['manifest_sha256']:
        raise ValueError('实验清单发生变化，需单独登记新版本，不能沿用旧评价。')
    manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
    if manifest['catalog_sha256'] != fingerprint(catalog):
        raise ValueError('规则与评价版本不一致。')
    for name, digest in manifest['files'].items():
        p = (root / name).resolve()
        if not p.is_relative_to(root) or sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError('外部实验数据已变化或不完整，请登记新版本。')
    return root, manifest


def numeric_evaluation(catalog):
    root, manifest = datasets(catalog)
    inputs = json.loads((root / 'numeric-inputs.json').read_text(encoding='utf-8'))['cases']
    oracle = json.loads((root / 'numeric-expected.json').read_text(encoding='utf-8'))
    if set(inputs) != set(oracle['expected']) or oracle['source_sha256'] != catalog['source_sha256']:
        raise ValueError('输入与预期标签没有逐项对应。')
    details = []
    for cid, data in inputs.items():
        report = check_case(DesignCase.model_validate(data), catalog)
        actual = {r['id']: r['outcome'] for r in report['results']}
        expected = oracle['expected'][cid]
        details.append({'id': cid, 'expected': expected, 'actual': actual,
                        'correct': actual == expected, 'formal_result': report['formal_result']})
    passed = sum(d['correct'] for d in details)
    return {'case_count': len(details), 'matched_cases': passed,
            'agreement_rate': passed / len(details) if details else None, 'details': details,
            'oracle_authorship': oracle['authorship'],
            'notice': '这是与助手整理的固定预期结果的一致率，不是独立人工验证的工程准确率。',
            'manifest_sha256': fingerprint(manifest)}


def retrieval_evaluation(rows, catalog, policy):
    details = []
    for row in rows:
        result = retrieve(row['question'], catalog, policy)
        found = {r['id'] for r in result['matches']}
        missing = sorted(set(row['required_ids']) - found)
        status_ok = result['status'] == row.get('expected_status', 'RETRIEVED')
        details.append({'id': row['id'], 'question': row['question'], 'clause': row['clause'],
                        'required_ids': row['required_ids'], 'found_ids': sorted(found),
                        'missing_ids': missing, 'correct': not missing and status_ok,
                        'status': result['status'], 'method': result['method']})
    matched = sum(d['correct'] for d in details)
    return {'count': len(details), 'complete_evidence_count': matched,
            'complete_evidence_rate': matched / len(details) if details else None, 'details': details}


def benchmark(catalog):
    root, _ = datasets(catalog)
    result = json.loads((root / 'retrieval-benchmark.json').read_text(encoding='utf-8'))
    development, holdout = result['development'], result['holdout']
    if {r['clause'] for r in development} & {r['clause'] for r in holdout}:
        raise ValueError('开发集与留出集条款重叠，不能称为未见条款验证。')
    questions = [r['question'] for r in development + holdout + result['regression']]
    if len(set(questions)) != len(questions):
        raise ValueError('评价问题重复。')
    chunks = {c['id'] for c in catalog['chunks']}
    if any(not set(r['required_ids']).issubset(chunks) for r in development + holdout + result['regression']):
        raise ValueError('预期证据不存在于当前知识集合。')
    return result
