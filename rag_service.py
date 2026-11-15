"""Measured retrieval with source-bound evidence; never a compliance decision."""
from collections import Counter
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
from uuid import uuid4

import numpy as np

from semantic_index import SemanticIndex,LocalEmbedder,model_info
from lightrag_adapter import LightRAGAdapter
from rag_terms import tokens,parse_query,VERSION
from runtime_paths import RUNTIME

RETRIEVER_VERSION='m3-metric-hybrid-rrf60-v2'
_sdk_lock=threading.Lock()


def bm25(texts,question):
    """Okapi BM25, k1=1.5, b=.75. Return raw scores and stable ordinal ranks."""
    terms=list(dict.fromkeys(tokens(question)));docs=[Counter(tokens(text)) for text in texts]
    lengths=[sum(c.values()) for c in docs];avg=sum(lengths)/max(len(docs),1) or 1
    frequencies={term:sum(term in doc for doc in docs) for term in terms};scores=[]
    for i,doc in enumerate(docs):
        score=0.0
        for term in terms:
            frequency=doc[term]
            if not frequency:continue
            idf=math.log(1+(len(docs)-frequencies[term]+.5)/(frequencies[term]+.5))
            score+=idf*frequency*2.5/(frequency+1.5*(.25+.75*lengths[i]/avg))
        if score>0:scores.append((i,score))
    return sorted(scores,key=lambda item:(-item[1],item[0]))


def rrf(rankings,k=60):
    scores={}
    for ranking in rankings:
        for rank,(identity,_) in enumerate(ranking,1):scores[identity]=scores.get(identity,0)+1/(k+rank)
    return sorted(scores.items(),key=lambda item:(-item[1],item[0]))


class RetrievalService:
    def __init__(self,chunks,root=None,adapter=None,reference=False,policy_enabled=True):
        self.chunks=chunks;self.root=Path(root or RUNTIME/'knowledge');self.index=SemanticIndex(chunks,self.root/'semantic')
        self.reference=reference
        self.policy_enabled=policy_enabled
        if reference:self.index=SemanticIndex(chunks,self.root/'reference/semantic')
        self.adapter=adapter or LightRAGAdapter(self.root/'lightrag')
        self.database=self.root/'retrieval.sqlite3'

    def status(self,document_id):
        snapshot=self.chunks.load(document_id)
        if snapshot is None:return {'status':'NO_CHUNKS','cloud_calls':0}
        value={'status':'CHUNKS_ONLY','document_id':document_id,'chunks_revision':snapshot['revision'],
               'chunks':len(snapshot['chunks']),'review_state':'UNVERIFIED','formal_rules_activated':0,
               'retriever_version':RETRIEVER_VERSION,'cloud_calls':0}
        try:
            manifest,_=self.index.load(document_id,snapshot)
            value.update(status='READY',native={'index_id':manifest['index_id'],'dimensions':1024,
                'model':manifest['model'],'shape':manifest['shape']})
        except (OSError,ValueError,KeyError) as error:value['native_error']=str(error)
        if self.reference:
            value.update(scope=getattr(self.chunks,'retrieval_scope','SUPPLEMENT'),title=snapshot['title'],lightrag={'status':'NOT_SUPPORTED','error':'该资料范围使用独立的本地向量索引。'})
            return value
        try:
            graph=self.adapter.load(snapshot);built=graph['build']
            value['lightrag']={'status':'READY','index_id':graph['index_id'],'version':graph['sdk_version'],
                'workspace':graph['workspace'],'chunks':built['chunk_count'],'nodes':len(built['graph']['nodes']),
                'edges':len(built['graph']['edges']),'graph_origin':built['graph_origin'],'llm_extraction':False}
        except (OSError,ValueError,KeyError) as error:value['lightrag']={'status':'NOT_READY','error':str(error)}
        return value

    def _save(self,result):
        self.root.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(self.database,timeout=20) as db:
            db.execute('CREATE TABLE IF NOT EXISTS retrieval_runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, document_id TEXT NOT NULL, result_json TEXT NOT NULL)')
            db.execute('INSERT INTO retrieval_runs VALUES (?,?,?,?)',(result['run_id'],result['created_at'],result['document_id'],
                json.dumps(result,ensure_ascii=False,allow_nan=False)))
        return result

    def history(self,document_id):
        if not self.database.is_file():return []
        with sqlite3.connect(self.database,timeout=20) as db:
            rows=db.execute('SELECT result_json FROM retrieval_runs WHERE document_id=? ORDER BY created_at DESC LIMIT 20',(document_id,)).fetchall()
        return [{**{k:v[k] for k in ('run_id','created_at','question','requested_engine','engine','status','elapsed_ms','cloud_calls')},'scope':v.get('scope','CORE')}
                for row in rows for v in [json.loads(row[0])]]

    def run(self,run_id):
        if not self.database.is_file():raise KeyError(run_id)
        with sqlite3.connect(self.database,timeout=20) as db:
            row=db.execute('SELECT result_json FROM retrieval_runs WHERE id=?',(run_id,)).fetchone()
        if not row:raise KeyError(run_id)
        return json.loads(row[0])

    def query(self,document_id,question,engine='HYBRID'):
        if engine not in ('HYBRID','LEXICAL','VECTOR','LIGHTRAG'):raise ValueError('未知检索引擎。')
        if self.reference and engine=='LIGHTRAG':raise ValueError('补充参考资料尚未建立LightRAG图谱，请选择混合、向量或词项检索。')
        if not isinstance(question,str) or not question.strip() or len(question)>600:raise ValueError('问题应为1～600字。')
        start=time.monotonic();snapshot=self.chunks.load(document_id)
        if snapshot is None:raise ValueError('尚无M2资料。')
        question=question.strip();parsed=parse_query(question)
        if self.reference:
            parsed={**parsed,'metrics':[],'in_scope':any(t.lower() in question.lower() for t in snapshot['search_terms'])}
        value={'run_id':uuid4().hex,'created_at':datetime.now(timezone.utc).isoformat(),'question':question,
            'document_id':document_id,'document_version':snapshot['document_version'],'chunks_revision':snapshot['revision'],
            'retriever_version':RETRIEVER_VERSION,'lexicon_version':VERSION,'requested_engine':engine,'engine':engine,
            'parsed':parsed,'status':'RETRIEVED','hits':[],'evidence':[],'relations':[],'scope_limits':[],
            'cloud_calls':0,'local_embedding_calls':0,'cache_hits':0,'review_state':'UNVERIFIED','formal_result':'NEEDS_REVIEW',
            'notice':'检索结果提供候选规范依据；相似度和排名不是合规概率。',
            'scope':getattr(self.chunks,'retrieval_scope','SUPPLEMENT') if self.reference else 'CORE'}
        if self.reference:value['notice']=snapshot.get('notice','补充参考资料：已对照原页，待独立复核；本次不进行数值合规判断。')
        # Unknown explicit clause numbers cannot silently switch to another clause.
        if not parsed['in_scope'] or (parsed['clause_ids'] and not any(any(c in p['title'] for p in snapshot['parents']) for c in parsed['clause_ids'])):
            value.update(status='OUT_OF_SCOPE',engine='SCOPE_GUARD',notice='当前知识库只覆盖七类道路线形指标；本问题没有可确认的范围内依据。')
            if self.reference:value['notice']=snapshot.get('out_of_scope_notice','补充范围仅含7.4.1、7.5.1、7.5.2及其表格和附注；本问题没有范围内依据。')
        else:
            chunks=snapshot['chunks'];texts=[c['retrieval_text'] for c in chunks]
            allowed={i for i,c in enumerate(chunks) if not parsed['metrics'] or set(c['metric_ids'])&set(parsed['metrics'])}
            value['candidate_filter']={'metrics':parsed['metrics'],'eligible_chunks':len(allowed),'basis':'Reviewed reference scope; no rule applicability decision' if self.reference else 'M2 metric_ids; not a design applicability decision'}
            lexical=[v for v in bm25(texts,question) if v[0] in allowed][:20];vectors=[];metadata={};raw=None
            if engine in ('HYBRID','VECTOR','LIGHTRAG'):
                try:info=model_info()
                except (OSError,TimeoutError) as error:
                    if engine!='HYBRID':raise RuntimeError('本地向量服务未启动；请启动服务或明确选用词项检索。') from error
                    value.update(engine='LEXICAL_FALLBACK',fallback_reason='本地向量服务不可用，实际使用BM25。')
                else:
                    # Data/model-integrity errors are not degraded to a different engine.
                    manifest,matrix=self.index.load(document_id,snapshot,info)
                    value['index_id']=manifest['index_id'];value['embedding_model']=info
                    if engine=='LIGHTRAG':
                        with _sdk_lock:hits,raw,graph=self.adapter.query(snapshot,question,parsed,info)
                        selected=[];seen=set()
                        byid={c['chunk_id']:i for i,c in enumerate(chunks)}
                        for hit in hits:
                            i=byid[hit['chunk_id']]
                            if i not in allowed:continue
                            if chunks[i]['entry_id'] in seen:continue
                            seen.add(chunks[i]['entry_id']);selected.append((i,hit))
                            if len(selected)==5:break
                        value.update(lightrag_index_id=graph['index_id'],workspace=graph['workspace'],lightrag=raw,
                            local_embedding_calls=raw['local_embedding_calls'],cache_hits=raw['cache_hits'])
                        if raw.get('status')!='success' or not selected:value.update(status='INSUFFICIENT_EVIDENCE',notice='LightRAG未返回可追溯的有效证据。')
                    else:
                        embedder=LocalEmbedder(info);query=embedder.embed([question])[0]
                        cosine=(matrix@query)/(np.linalg.norm(matrix,axis=1)*np.linalg.norm(query))
                        vectors=sorted(((i,float(cosine[i])) for i in allowed),key=lambda v:(-v[1],v[0]))[:20]
                        value.update(local_embedding_calls=embedder.calls,cache_hits=embedder.cache_hits)
                        metadata={i:{'vector_score':score,'vector_rank':rank} for rank,(i,score) in enumerate(vectors,1)}
            if engine!='LIGHTRAG' or value['engine']=='LEXICAL_FALLBACK':
                for rank,(i,score) in enumerate(lexical,1):metadata.setdefault(i,{}).update(bm25_score=score,bm25_rank=rank)
                routes=[lexical] if value['engine'] in ('LEXICAL','LEXICAL_FALLBACK') else [vectors] if engine=='VECTOR' else [lexical,vectors]
                fused=rrf(routes);selected=[];seen=set()
                for i,score in fused:
                    if chunks[i]['entry_id'] in seen:continue
                    seen.add(chunks[i]['entry_id']);selected.append((i,metadata[i]|{'rrf_score':score}))
                    if len(selected)==5:break
                if not selected or (vectors and vectors[0][1]<.30):
                    value.update(status='INSUFFICIENT_EVIDENCE',notice='未找到足够可靠的范围内候选；请明确指标或条款号。')
                    selected=[]
            evidence={};relations={};limits={}
            for rank,(i,details) in enumerate(selected,1):
                c=chunks[i];value['hits'].append({'rank':rank,**c,**details})
                pack=self.chunks.evidence(document_id,c['chunk_id'],snapshot=snapshot)
                for parent in pack['parents']:
                    item=evidence.setdefault(parent['entry_id'],parent|{'retrieved_by':[]})
                    item['retrieved_by'].append({'seed_entry_id':c['entry_id'],'reason':'DIRECT' if parent['entry_id']==c['entry_id'] else 'REFERENCE_DEPENDENCY' if self.reference else 'M2_DEPENDENCY'})
                for relation in pack['relations']:relations[json.dumps(relation,sort_keys=True)]=relation
                for limit in pack['scope_limits']:limits[limit['id']]=limit
            value.update(evidence=list(evidence.values()),relations=list(relations.values()),scope_limits=list(limits.values()))
        if self.policy_enabled and not self.reference:
            from workflow_store import STORE as policies
            active=policies.setting('active','BASELINE')
            value['active_policy_id']=active
            if active!='BASELINE':
                from policy_lab import apply_policy
                from rule_store import STORE as rules
                policies.events();candidate=policies.artifact(active)['body']
                if candidate['chunks_revision']!=snapshot['revision'] or candidate['catalog_sha256']!=rules.bundle()['catalog_sha256']:
                    raise ValueError('活动策略对应来源已变化，请重新评价或在策略实验页回退。')
                selected=apply_policy(value,candidate['policy']);value.update(hits=selected['hits'],evidence=selected['evidence'],policy=candidate['policy'])
        value['elapsed_ms']=round((time.monotonic()-start)*1000,1)
        return self._save(value)
