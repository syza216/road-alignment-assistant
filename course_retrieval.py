"""A separate local course collection; optional BGE vectors, explicit fallback."""
import json
from pathlib import Path
import re

from evidence_search import embeddings, cosine, fingerprint, EMBEDDING_MODEL, DIMENSIONS
from course_rules import LAB


def build_course_index(catalog):
    chunks = catalog['chunks']
    vectors = embeddings([c['title'] + '\n' + c['text'] for c in chunks])
    record = {'catalog_sha256': fingerprint(catalog), 'model': EMBEDDING_MODEL,
              'dimensions': DIMENSIONS,
              'vectors': {c['id']: v for c, v in zip(chunks, vectors)}}
    (LAB / 'index-v1.json').write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
    return {'chunks': len(chunks), 'model': EMBEDDING_MODEL, 'dimensions': DIMENSIONS}


def tokens(text):
    return set(re.findall(r'[a-z0-9.]+', text.lower()) +
               [text[i:i+2] for i in range(len(text)-1) if re.fullmatch(r'[\u4e00-\u9fff]{2}', text[i:i+2])])


def retrieve(question, catalog, policy):
    rules = catalog['rules']
    relevant = [m for m, r in rules.items() if any(a.lower() in question.lower() for a in r['aliases'])]
    if not relevant:
        return {'status': 'OUT_OF_SCOPE', 'method': 'SCOPE_GUARD', 'matches': [],
                'notice': '当前仅覆盖这7类平纵线形指标，不猜测其他专业结论。'}
    tables = [c for c in catalog['chunks'] if c['kind'] == 'TABLE' and c['metric'] in relevant]
    method, notice, scores = 'LOCAL_BGE_M3_VECTOR', '', {}
    try:
        index = json.loads((LAB / 'index-v1.json').read_text(encoding='utf-8'))
        if index['catalog_sha256'] != fingerprint(catalog) or index['model'] != EMBEDDING_MODEL or index['dimensions'] != DIMENSIONS:
            raise ValueError('课程索引已过期。')
        cache = LAB / 'query-cache'; cache.mkdir(exist_ok=True)
        target = cache / (fingerprint({'question': question, 'catalog': fingerprint(catalog)}) + '.json')
        if target.is_file():
            vector = json.loads(target.read_text(encoding='utf-8'))
        else:
            vector = embeddings([question])[0]
            target.write_text(json.dumps(vector), encoding='utf-8')
        scores = {c['id']: cosine(vector, index['vectors'][c['id']]) for c in tables}
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        method, notice = 'LOCAL_KEYWORD_FALLBACK', '本地向量暂不可用，明确改用关键词检索。'
        scores = {c['id']: len(tokens(question) & tokens(c['title'] + c['text'])) for c in tables}
    ranked = sorted(tables, key=lambda c: scores[c['id']], reverse=True)
    selected = ranked[:1]
    attached = []
    if policy.get('include_related_conditions'):
        by_id = {c['id']: c for c in catalog['chunks']}
        for chunk in selected:
            related = by_id[rules[chunk['metric']]['note_id']]
            attached.append({**related, 'selection_reason': '由已启用策略关联补检适用条件，不冒称相似度排名结果'})
    return {'status': 'RETRIEVED', 'method': method, 'notice': notice,
            'policy_id': policy['id'], 'catalog_sha256': fingerprint(catalog),
            'matches': [{**c, 'score': round(scores[c['id']], 5), 'selection_reason': '正文排名第一'} for c in selected] + attached}
