"""Immutable M2 snapshots and deterministic dependency evidence packs."""
from copy import deepcopy
import json
import re

from document_corpus import CorpusStore,require
from document_store import atomic_json,fingerprint,now
from norm_chunker import build_chunks


class ChunkStore:
    def __init__(self,documents):
        self.documents=documents
        self.corpora=CorpusStore(documents)

    def folder(self,document_id):
        return self.documents.folder(document_id)/'chunks'

    def publish(self,document_id,counter=None):
        corpus=self.corpora.load(document_id)
        if corpus is None:raise ValueError('先整理并核对课程资料范围。')
        payload=build_chunks(corpus,self.documents,counter)
        if payload['issues']:raise ValueError('存在不能安全切分的内容：'+json.dumps(payload['issues'],ensure_ascii=False))
        revision=fingerprint(payload);folder=self.folder(document_id);path=folder/(revision+'.json')
        changed=not path.is_file()
        if path.exists():require(json.loads(path.read_text(encoding='utf-8'))==payload,'切片版本冲突')
        else:atomic_json(path,payload)
        pointer=folder/'active.json'
        if not pointer.exists() or json.loads(pointer.read_text(encoding='utf-8'))['revision']!=revision:
            atomic_json(pointer,{'revision':revision,'built_at':now()})
        return self.load(document_id)|{'changed':changed}

    def load(self,document_id):
        pointer=self.folder(document_id)/'active.json'
        if not pointer.is_file():return None
        revision=json.loads(pointer.read_text(encoding='utf-8')).get('revision','')
        require(isinstance(revision,str) and re.fullmatch(r'[0-9a-f]{64}',revision),'切片版本指针无效')
        data=json.loads((self.folder(document_id)/(revision+'.json')).read_text(encoding='utf-8'))
        require(fingerprint(data)==revision,'切片内容摘要已变化')
        corpus=self.corpora.load(document_id)
        require(corpus and data['corpus_revision']==corpus['revision'],'整理资料版本已变化；需重新构建切片')
        require(data['document_version']==corpus['source_sha256'],'切片对应的规范原件已变化')
        require(data['status']=='READY_FOR_INDEXING' and not data['issues'],'切片仍有阻塞问题')
        require(data['review_state']=='UNVERIFIED' and data['formal_rules_activated']==0 and
                data['independent_human_review'] is False,'切片不能升级审核权限')
        require(len({c['chunk_id'] for c in data['chunks']})==len(data['chunks']),'片段编号重复')
        return {**data,'revision':revision,'summary':{
            'parents':len(data['parents']),'chunks':len(data['chunks']),
            'tables':sum(p['kind']=='TABLE' for p in data['parents']),
            'notes':sum(p['kind']=='NOTE' for p in data['parents']),
            'relations':len(data['relations']),
            'source_pages':sorted({s['pdf_page'] for c in data['chunks'] for s in c['source_locations']}),
            'max_tokens':max(c['token_count'] for c in data['chunks']),
            'total_tokens':sum(c['token_count'] for c in data['chunks']),
            'linked_blocks':sum(bool(b['entry_ids']) for b in data['source_block_coverage']),
            'excluded_blocks':sum(not b['entry_ids'] for b in data['source_block_coverage']),
            'formal_rules_activated':0}}

    def detail(self,document_id,chunk_id):
        data=self.load(document_id)
        if data is None:raise KeyError(chunk_id)
        chunk=next((c for c in data['chunks'] if c['chunk_id']==chunk_id),None)
        if chunk is None:raise KeyError(chunk_id)
        parent=next(p for p in data['parents'] if p['parent_id']==chunk['parent_id'])
        return {'revision':data['revision'],'chunk':chunk,'parent':parent,'tokenizer':data['tokenizer']}

    def evidence(self,document_id,chunk_id,*,snapshot=None):
        data=snapshot if snapshot is not None else self.load(document_id)
        if data is None:raise KeyError(chunk_id)
        seed=next((c for c in data['chunks'] if c['chunk_id']==chunk_id),None)
        if seed is None:raise KeyError(chunk_id)
        parents={p['entry_id']:p for p in data['parents']}; exclusions={e['id']:e for e in data['exclusions']}
        seen=set();pending=[seed['entry_id']];limits={};paths=[]
        while pending:
            identity=pending.pop(0)
            if identity in seen:continue
            seen.add(identity)
            for rel in data['relations']:
                if rel['source']!=identity:continue
                paths.append(rel)
                if rel['target'] in exclusions:
                    limits[rel['target']]=exclusions[rel['target']]
                elif rel['target'] not in seen:pending.append(rel['target'])
        ordered=[seed['entry_id']]+sorted(seen-{seed['entry_id']})
        return {'revision':data['revision'],'seed_chunk_id':chunk_id,'engine':'M2_EXPLICIT_DEPENDENCY_EXPANSION',
                'entry_ids':ordered,'parents':[deepcopy(parents[i]) for i in ordered],
                'chunks':[c for c in data['chunks'] if c['entry_id'] in seen],
                'relations':paths,'scope_limits':list(limits.values()),
                'review_state':'UNVERIFIED','formal_result':'NEEDS_REVIEW','cloud_calls':0,
                'notice':'按已登记条款关系补齐证据；这不是向量相似度结果，也不是LightRAG查询。'}
