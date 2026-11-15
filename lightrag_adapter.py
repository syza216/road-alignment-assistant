"""Versioned personal LightRAG workspace; no cloud generation or extraction."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from retrieval_common import atomic_json,fingerprint,workspace_lock
from runtime_paths import RUNTIME,SOURCE
from rag_terms import METRICS,tokens

from local_settings import settings
SDK_VERSION='1.5.8'
ADAPTER_VERSION='m3-custom-kg-v1'
def worker_python():
    return Path(os.environ.get('CAD_ASSISTANT_LIGHTRAG_PYTHON') or settings().get('lightrag_python') or sys.executable)


def custom_graph(snapshot):
    """Preserve the M2 chunks exactly; aggregate directed links for undirected SDK."""
    parents={p['entry_id']:p for p in snapshot['parents']}
    chunks={p['entry_id']:next(c for c in snapshot['chunks'] if c['entry_id']==p['entry_id']) for p in snapshot['parents']}
    entities=[];pairs={}
    for key,p in parents.items():
        entities.append({'entity_name':key,'entity_type':p['kind'],'description':p['title']+'。'+p['curated_text'],
                         'source_id':chunks[key]['chunk_id'],'file_path':key})
    def edge(source,target,description,keywords,alias):
        pair=tuple(sorted((source,target)))
        value=pairs.setdefault(pair,{'src_id':pair[0],'tgt_id':pair[1],'description':[],
                                    'keywords':set(),'weight':1.0,'source_id':alias,'file_path':source})
        value['description'].append(description);value['keywords'].add(keywords)
    for metric,title in METRICS.items():
        members=[p for p in snapshot['parents'] if metric in p['metric_ids']]
        primary=next((p for p in members if p['role']=='PRIMARY'),members[0])
        alias=chunks[primary['entry_id']]['chunk_id']
        entities.append({'entity_name':title,'entity_type':'METRIC','description':title+'：课程资料的指标分类元数据。',
                         'source_id':alias,'file_path':primary['entry_id']})
        for p in members:edge(title,p['entry_id'],title+' 对应 '+p['title'],'指标分类',chunks[p['entry_id']]['chunk_id'])
    for rel in snapshot['relations']:
        if rel['source'] not in parents or rel['target'] not in parents:continue
        basis=rel.get('basis_entry_id') or rel['source']
        edge(rel['source'],rel['target'],rel['source']+' → '+rel['target']+'：'+rel['type'],
             rel['type'],chunks[basis]['chunk_id'])
    relationships=[v|{'description':'；'.join(v['description']),'keywords':','.join(sorted(v['keywords']))} for v in pairs.values()]
    return {'chunks':[{'content':c['retrieval_text'],'source_id':c['chunk_id'],'file_path':c['entry_id'],
                        'chunk_order_index':i} for i,c in enumerate(snapshot['chunks'])],
            'entities':entities,'relationships':relationships}


class LightRAGAdapter:
    def __init__(self,root=None,python=None):
        self.root=Path(root or RUNTIME/'knowledge/lightrag');self.python=Path(python) if python else worker_python()

    def worker(self,request):
        try:
            with workspace_lock(Path(request['working_dir'])/'sdk.lock'):
                return self._worker(request)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError('LightRAG本次查询超时；已保留请求和日志，没有自动重试或改用其他引擎。') from error

    def _worker(self,request):
        request_id=uuid4().hex;folder=Path(request['working_dir'])/'requests';folder.mkdir(parents=True,exist_ok=True)
        source=folder/(request_id+'-input.json');target=folder/(request_id+'-output.json');log=folder/(request_id+'.log')
        atomic_json(source,request)
        env=os.environ.copy();env.update(PYTHONUTF8='1',PYTHONIOENCODING='utf-8',PYTHONDONTWRITEBYTECODE='1')
        # The worker has a deny-all LLM function. It also receives no inherited API keys.
        for key in list(env):
            if any(word in key.upper() for word in ('API_KEY','API_TOKEN','AUTH_TOKEN')):env.pop(key,None)
        with log.open('wb') as stream:
            process=subprocess.run([str(self.python),'-B',str(SOURCE/'lightrag_worker.py'),'--input',str(source),'--output',str(target)],
                cwd=Path(request['working_dir']),env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,
                timeout=240,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        result=json.loads(target.read_text(encoding='utf-8')) if target.is_file() else {}
        if process.returncode or result.get('status')=='ERROR':
            raise RuntimeError('LightRAG运行失败：'+result.get('error','请查看个人workspace日志。'))
        if result.get('lightrag_version')!=SDK_VERSION or result.get('cloud_calls')!=0 or result.get('llm_blocked')!=0:
            raise ValueError('LightRAG版本或零云调用约束未通过。')
        return result

    def build(self,snapshot,model):
        payload=custom_graph(snapshot)
        key=fingerprint({'snapshot':snapshot['revision'],'model':model,'sdk':SDK_VERSION,
                         'adapter':ADAPTER_VERSION,'graph':payload})
        folder=self.root/key;folder.mkdir(parents=True,exist_ok=True)
        pointer=self.root/snapshot['document_id']/'active.json'
        if (folder/'manifest.json').is_file():
            value=self._read(folder,snapshot)
            atomic_json(pointer,{'index_id':key});return value|{'changed':False}
        request={'action':'build','working_dir':str(folder/'storage'),'workspace':'personal_m3_'+key[:16],
                 'model':model,'full_doc_id':snapshot['document_id'],'custom_kg':payload}
        Path(request['working_dir']).mkdir(parents=True,exist_ok=True)
        result=self.worker(request)
        if len(result['mapping'])!=len(snapshot['chunks']) or len(set(result['mapping'].values()))!=len(snapshot['chunks']):
            raise ValueError('LightRAG片段映射缺失或冲突。')
        value={'index_id':key,'adapter_version':ADAPTER_VERSION,'sdk_version':SDK_VERSION,
               'chunks_revision':snapshot['revision'],'document_version':snapshot['document_version'],
               'document_id':snapshot['document_id'],'model':model,'working_dir':request['working_dir'],
               'workspace':request['workspace'],'build':result,'graph_payload_sha256':fingerprint(payload)}
        atomic_json(folder/'manifest.json',value|{'manifest_sha256':fingerprint(value)})
        self._read(folder,snapshot);atomic_json(pointer,{'index_id':key})
        return value|{'changed':True}

    def _read(self,folder,snapshot):
        saved=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        value={k:v for k,v in saved.items() if k!='manifest_sha256'}
        if saved.get('manifest_sha256')!=fingerprint(value):raise ValueError('LightRAG清单摘要变化。')
        if value['chunks_revision']!=snapshot['revision'] or value['document_version']!=snapshot['document_version']:
            raise ValueError('LightRAG属于旧资料版本，需重新构建。')
        if value['sdk_version']!=SDK_VERSION or value['adapter_version']!=ADAPTER_VERSION:
            raise ValueError('LightRAG适配版本变化。')
        if set(value['build']['mapping'])!={c['chunk_id'] for c in snapshot['chunks']}:
            raise ValueError('LightRAG来源映射不完整。')
        return value

    def load(self,snapshot):
        pointer=self.root/snapshot['document_id']/'active.json'
        if not pointer.is_file():raise ValueError('本规范尚未构建独立LightRAG库。')
        key=json.loads(pointer.read_text(encoding='utf-8'))['index_id']
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('LightRAG指针无效。')
        return self._read(self.root/key,snapshot)

    def query(self,snapshot,question,parsed,model):
        manifest=self.load(snapshot)
        if manifest['model']!=model:raise ValueError('LightRAG嵌入模型版本变化。')
        high=[METRICS[m] for m in parsed['metrics']] or ['公路路线设计规范']
        low=list(dict.fromkeys(parsed['clause_ids']+tokens(question)))[:16] or ['路线设计']
        retrieval_question=question+('\n检索指标：'+'、'.join(high) if parsed['metrics'] else '')
        raw=self.worker({'action':'query','question':retrieval_question,'working_dir':manifest['working_dir'],
                         'workspace':manifest['workspace'],'model':model,'high_keywords':high,'low_keywords':low})
        raw['retrieval_question']=retrieval_question
        inverse={v:k for k,v in manifest['build']['mapping'].items()};local={c['chunk_id']:c for c in snapshot['chunks']}
        for row in raw.get('data',{}).get('entities',[])+raw.get('data',{}).get('relationships',[]):
            if not row.get('source_id') or any(source not in inverse for source in row['source_id'].split('<SEP>')):
                raise ValueError('LightRAG图谱结果缺少可回溯的片段来源。')
        hits=[]
        for rank,chunk in enumerate(raw.get('data',{}).get('chunks',[]),1):
            cid=inverse.get(chunk.get('chunk_id'))
            if cid is None or chunk['content']!=local[cid]['retrieval_text']:
                raise ValueError('LightRAG返回了无法回溯或内容不一致的片段。')
            hits.append({'chunk_id':cid,'lightrag_chunk_id':chunk['chunk_id'],'lightrag_rank':rank,'score':None})
        return hits,raw,manifest
