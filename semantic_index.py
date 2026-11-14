"""Content-addressed BGE-M3 vectors for the current M2 snapshot, loopback only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from urllib.request import Request,build_opener,ProxyHandler
from uuid import uuid4

import numpy as np

from retrieval_common import atomic_json,fingerprint
from runtime_paths import RUNTIME

from local_settings import embedding_url
URL=embedding_url();MODEL='bge-m3:latest';DIMENSIONS=1024
INDEX_VERSION='m3-bge-v1';BATCH_SIZE=4


def get_json(path,data=None,timeout=120):
    req=Request(URL+path,data=None if data is None else json.dumps(data,ensure_ascii=False).encode(),
                headers={'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(req,timeout=timeout) as response:return json.load(response)


def model_info():
    tags=get_json('/api/tags',timeout=4)
    model=next((m for m in tags['models'] if m['name']==MODEL),None)
    if not model:raise ValueError('本地BGE-M3模型未就绪。')
    return {'model':MODEL,'digest':model['digest'],'dimensions':DIMENSIONS,
            'ollama_version':get_json('/api/version',timeout=4)['version'],
            'truncate':False,'endpoint':URL+'/api/embed','cloud':False}


def validate_vectors(values,count):
    try:raw=np.asarray(values)
    except (ValueError,TypeError) as error:raise ValueError('向量必须是规则的数值矩阵。') from error
    if raw.shape!=(count,DIMENSIONS):raise ValueError('向量条数或1024维校验失败。')
    if raw.dtype.kind not in 'fiu':raise ValueError('向量不接受布尔值或数字字符串。')
    if not isinstance(values,np.ndarray) and any(isinstance(v,(bool,str)) for row in values for v in row):
        raise ValueError('向量不接受布尔值或数字字符串。')
    data=raw.astype(np.float64)
    if data.shape!=(count,DIMENSIONS) or not np.isfinite(data).all() or np.any(np.linalg.norm(data,axis=1)<=0):
        raise ValueError('向量条数、1024维、有限值或非零模长校验失败。')
    return data


class LocalEmbedder:
    def __init__(self,info=None,root=None):
        self.info=info or model_info();self.root=Path(root or RUNTIME/'cache/semantic-vectors')
        self.calls=0;self.texts=0;self.cache_hits=0

    def embed(self,texts):
        result=[None]*len(texts);missing={}
        for i,text in enumerate(texts):
            key=fingerprint({'text':text,'model':self.info})
            path=self.root/(key+'.json')
            if path.is_file():
                value=json.loads(path.read_text(encoding='utf-8'));body={k:v for k,v in value.items() if k!='sha256'}
                if (value.get('sha256')!=fingerprint(body) or body['model_digest']!=self.info['digest']
                    or body['text_sha256']!=sha256(text.encode()).hexdigest()):
                    raise ValueError('向量缓存摘要已变化。')
                result[i]=validate_vectors([body['vector']],1)[0];self.cache_hits+=1
            else:missing.setdefault(key,{'text':text,'positions':[]})['positions'].append(i)
        entries=list(missing.items())
        for start in range(0,len(entries),BATCH_SIZE):
            batch=entries[start:start+BATCH_SIZE]
            response=get_json('/api/embed',{'model':MODEL,'input':[m['text'] for _,m in batch],
                                            'truncate':False,'keep_alive':'5m'})
            if response.get('model') not in (MODEL,'bge-m3'):raise ValueError('嵌入服务返回其他模型。')
            vectors=validate_vectors(response.get('embeddings',[]),len(batch));self.calls+=1;self.texts+=len(batch)
            for (key,item),vector in zip(batch,vectors):
                body={'model_digest':self.info['digest'],'text_sha256':sha256(item['text'].encode()).hexdigest(),'vector':vector.tolist()}
                atomic_json(self.root/(key+'.json'),body|{'sha256':fingerprint(body)})
                for pos in item['positions']:result[pos]=vector
        return validate_vectors(result,len(texts))


class SemanticIndex:
    def __init__(self,chunks,root=None):
        self.chunks=chunks;self.root=Path(root or RUNTIME/'knowledge/semantic')

    def build(self,document_id,progress=None):
        data=self.chunks.load(document_id)
        if data is None:raise ValueError('请先完成M2切片。')
        info=model_info();embedding=LocalEmbedder(info)
        key=fingerprint({'chunks':data['revision'],'model':info,'version':INDEX_VERSION})
        folder=self.root/key;folder.mkdir(parents=True,exist_ok=True)
        if (folder/'manifest.json').is_file():
            self._read(folder,data,info);atomic_json(self.root/document_id/'active.json',{'index_id':key})
            return {'index_id':key,'changed':False,'embedding_calls':0,'chunks':len(data['chunks'])}
        vectors=[];start=time.monotonic()
        for i in range(0,len(data['chunks']),BATCH_SIZE):
            group=data['chunks'][i:i+BATCH_SIZE];vectors.extend(embedding.embed([c['retrieval_text'] for c in group]))
            if progress:progress(min(i+BATCH_SIZE,len(data['chunks'])),len(data['chunks']))
        matrix=validate_vectors(vectors,len(data['chunks'])).astype(np.float32)
        temp=folder/('vectors-'+uuid4().hex+'.tmp')
        with temp.open('xb') as stream:np.save(stream,matrix,allow_pickle=False)
        os.replace(temp,folder/'vectors.npy')
        manifest={'schema_version':1,'index_id':key,'index_version':INDEX_VERSION,'document_id':document_id,
            'document_version':data['document_version'],'chunks_revision':data['revision'],'chunker_version':data['chunker_version'],
            'model':info,'chunk_ids':[c['chunk_id'] for c in data['chunks']],
            'texts_sha256':fingerprint([c['retrieval_text'] for c in data['chunks']]),
            'vectors_sha256':sha256((folder/'vectors.npy').read_bytes()).hexdigest(),
            'shape':list(matrix.shape),'cloud_calls':0,'review_state':'UNVERIFIED'}
        atomic_json(folder/'manifest.json',manifest|{'manifest_sha256':fingerprint(manifest)})
        self._read(folder,data,info)
        atomic_json(self.root/document_id/'active.json',{'index_id':key})
        return {'index_id':key,'changed':True,'chunks':len(matrix),'embedding_calls':embedding.calls,
                'embedding_texts':embedding.texts,'cache_hits':embedding.cache_hits,'seconds':round(time.monotonic()-start,2),'cloud_calls':0}

    def _read(self,folder,snapshot,info=None):
        stored=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        body={k:v for k,v in stored.items() if k!='manifest_sha256'}
        if stored.get('manifest_sha256')!=fingerprint(body):raise ValueError('索引清单摘要变化。')
        if body['chunks_revision']!=snapshot['revision'] or body['document_version']!=snapshot['document_version']:
            raise ValueError('索引对应旧资料版本，请重新构建。')
        if info and body['model']!=info:raise ValueError('本地模型版本已变化，请重建对应索引。')
        if body['chunk_ids']!=[c['chunk_id'] for c in snapshot['chunks']] or body['texts_sha256']!=fingerprint([c['retrieval_text'] for c in snapshot['chunks']]):
            raise ValueError('索引片段顺序或文字不一致。')
        if sha256((folder/'vectors.npy').read_bytes()).hexdigest()!=body['vectors_sha256']:raise ValueError('向量文件摘要变化。')
        matrix=validate_vectors(np.load(folder/'vectors.npy',allow_pickle=False),len(body['chunk_ids']))
        return body,matrix

    def load(self,document_id,snapshot=None,info=None):
        snapshot=snapshot or self.chunks.load(document_id)
        pointer=self.root/document_id/'active.json'
        if not pointer.is_file():raise ValueError('本规范尚未建立M3向量索引。')
        key=json.loads(pointer.read_text(encoding='utf-8'))['index_id']
        if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):raise ValueError('索引指针无效。')
        return self._read(self.root/key,snapshot,info)
