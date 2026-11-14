"""Small local vector collection with explicit lexical fallback and provenance."""
from hashlib import sha256
import json
import math
import re
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

from runtime_paths import RUNTIME

KNOWLEDGE = RUNTIME/'knowledge'
CORPUS = KNOWLEDGE/'radius-evidence-v1.json'
INDEX = KNOWLEDGE/'radius-evidence-v1.index.json'
EMBEDDING_URL = 'http://127.0.0.1:11435/api/embed'
EMBEDDING_MODEL = 'bge-m3:latest'
DIMENSIONS = 1024


def fingerprint(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def embeddings(texts):
    request = Request(EMBEDDING_URL, data=json.dumps({'model':EMBEDDING_MODEL,'input':texts,'truncate':False}).encode(),
                      headers={'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(request,timeout=45) as response:
        result = json.load(response)
    vectors = result.get('embeddings',[])
    if len(vectors) != len(texts):
        raise ValueError('向量条数不一致。')
    for vector in vectors:
        if (len(vector) != DIMENSIONS or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in vector)
                or sum(x*x for x in vector) <= 0):
            raise ValueError('向量维数或数值无效。')
    return vectors


def build_index():
    corpus = json.loads(CORPUS.read_text(encoding='utf-8'))
    vectors = embeddings([c['title']+'\n'+c['text'] for c in corpus['chunks']])
    record = {'model':EMBEDDING_MODEL,'dimensions':DIMENSIONS,'corpus_sha256':fingerprint(corpus),
              'vectors':{c['evidence_id']:v for c,v in zip(corpus['chunks'],vectors)}}
    INDEX.write_text(json.dumps(record,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    return {'chunks':len(vectors),'dimensions':DIMENSIONS,'model':EMBEDDING_MODEL,'corpus_sha256':record['corpus_sha256']}


def cosine(a,b):
    if len(a) != DIMENSIONS or len(b) != DIMENSIONS:
        raise ValueError('向量维数不匹配。')
    return sum(x*y for x,y in zip(a,b))/math.sqrt(sum(x*x for x in a)*sum(y*y for y in b))


def within_scope(question):
    return bool(re.search(r'半径|圆曲线|一般值|极限值|超高|回旋线|规范|设计速度|桩号|图纸|单位|中心线|红线|复核|合规|依据|缓和曲线|JTG|JD\s*\d|NEEDS_REVIEW',question,re.I))


def search(question, rule_source_sha256):
    corpus = json.loads(CORPUS.read_text(encoding='utf-8'))
    if corpus['source_sha256'] != rule_source_sha256:
        raise ValueError('知识片段与当前规范来源不一致，需重新整理。')
    if not within_scope(question):
        return {'method':'SCOPE_GUARD','matches':[],'status':'OUT_OF_SCOPE'}
    chunks = corpus['chunks']
    method,notice = 'LOCAL_BGE_M3_VECTOR',''
    try:
        index = json.loads(INDEX.read_text(encoding='utf-8'))
        if (index['corpus_sha256'] != fingerprint(corpus) or index['model'] != EMBEDDING_MODEL or index['dimensions'] != DIMENSIONS):
            raise ValueError('向量索引过期。')
        query_cache = KNOWLEDGE/'query-cache';query_cache.mkdir(exist_ok=True)
        cache_path = query_cache/(fingerprint({'q':question,'corpus':fingerprint(corpus),'model':EMBEDDING_MODEL})+'.json')
        if cache_path.exists():
            query_vector = json.loads(cache_path.read_text(encoding='utf-8'))
        else:
            query_vector = embeddings([question])[0]
            cache_path.write_text(json.dumps(query_vector,allow_nan=False),encoding='utf-8')
        scores = {c['evidence_id']:cosine(query_vector,index['vectors'][c['evidence_id']]) for c in chunks}
    except (OSError,ValueError,KeyError,TypeError,ZeroDivisionError):
        method,notice = 'LOCAL_KEYWORD_FALLBACK','本地向量服务或索引暂不可用，本次改用关键词检索。'
        terms = ['半径','圆曲线','一般值','极限值','设计速度','超高','回旋线','缓和曲线']
        scores = {c['evidence_id']:sum(term in question and term in c['text']+c['title'] for term in terms) for c in chunks}
    ranked = sorted(chunks,key=lambda c:scores[c['evidence_id']],reverse=True)
    if not ranked or scores[ranked[0]['evidence_id']] < (0.28 if method=='LOCAL_BGE_M3_VECTOR' else 1):
        return {'method':method,'matches':[],'status':'INSUFFICIENT_EVIDENCE','notice':notice}
    selected = ranked[:3]
    # Radius explanations always include the table and its applicability note;
    # these required anchors are disclosed rather than described as top-3 hits.
    required = ['STD-RADIUS-GENERAL','STD-RADIUS-NOTE'] if re.search(r'半径|一般值|极限值|JD\s*\d',question,re.I) else []
    for evidence_id in required:
        if not any(c['evidence_id']==evidence_id for c in selected):
            selected.append(next(c for c in chunks if c['evidence_id']==evidence_id))
    return {'method':method,'status':'RETRIEVED','notice':notice,'model':EMBEDDING_MODEL if method=='LOCAL_BGE_M3_VECTOR' else None,
            'corpus_sha256':fingerprint(corpus),'required_evidence_ids':required,
            'matches':[{**c,'score':round(scores[c['evidence_id']],5)} for c in selected]}
