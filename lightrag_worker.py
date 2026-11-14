"""Isolated SDK worker. Custom source graph, local embeddings, cloud LLM forbidden."""
import argparse,asyncio,json,os,time
from importlib.metadata import version
from pathlib import Path

from retrieval_common import atomic_json
from runtime_paths import RUNTIME
from semantic_index import LocalEmbedder

async def execute(request):
    os.environ['TIKTOKEN_CACHE_DIR']=str(RUNTIME/'cache/tiktoken')
    from lightrag import LightRAG,QueryParam
    from lightrag.utils import EmbeddingFunc,compute_mdhash_id,sanitize_text_for_encoding
    calls={'llm_blocked':0};embedding=LocalEmbedder(request['model'])
    async def deny_cloud(*args,**kwargs):
        calls['llm_blocked']+=1
        raise RuntimeError('Personal course workspace forbids all cloud LLM calls.')
    async def embed(texts,**kwargs):return await asyncio.to_thread(embedding.embed,texts)
    rag=LightRAG(working_dir=request['working_dir'],workspace=request['workspace'],
        llm_model_func=deny_cloud,llm_model_name='CLOUD_DISABLED',
        embedding_func=EmbeddingFunc(embedding_dim=1024,func=embed,model_name=request['model']['model'],max_token_size=8192),
        embedding_batch_num=4,embedding_func_max_async=1,max_parallel_insert=1,
        embedding_cache_config={'enabled':False},default_embedding_timeout=120,
        top_k=8,chunk_top_k=8,max_entity_tokens=1800,max_relation_tokens=1800,max_total_tokens=6000,
        cosine_better_than_threshold=0.2)
    await rag.initialize_storages();start=time.monotonic()
    try:
        if request['action']=='build':
            await rag.ainsert_custom_kg(request['custom_kg'],full_doc_id=request['full_doc_id'])
            mapping={c['source_id']:compute_mdhash_id(sanitize_text_for_encoding(c['content']),prefix='chunk-') for c in request['custom_kg']['chunks']}
            rows=await rag.text_chunks.get_by_ids(list(mapping.values()))
            if len(rows)!=len(mapping) or any(not row for row in rows):raise ValueError('LightRAG chunk persistence incomplete.')
            for item,row in zip(request['custom_kg']['chunks'],rows):
                if row['content']!=sanitize_text_for_encoding(item['content']):raise ValueError('LightRAG re-chunked or changed source text.')
            nodes=await rag.chunk_entity_relation_graph.get_all_nodes();edges=await rag.chunk_entity_relation_graph.get_all_edges()
            result={'mapping':mapping,'graph':{'nodes':nodes,'edges':edges},'chunk_count':len(rows),'status':'READY',
                    'graph_origin':'M2_EXPLICIT_RELATIONS_AND_METRIC_METADATA','llm_extraction':False}
        else:
            param=QueryParam(mode='mix',hl_keywords=request['high_keywords'],ll_keywords=request['low_keywords'],
                only_need_context=True,enable_rerank=False,include_references=True,
                top_k=20,chunk_top_k=20,max_entity_tokens=1800,max_relation_tokens=1800,max_total_tokens=10000)
            result=await rag.aquery_data(request['question'],param=param)
        if calls['llm_blocked']:raise ValueError('Framework attempted forbidden LLM call; query not accepted.')
        result.update(lightrag_version=version('lightrag-hku'),workspace=request['workspace'],cloud_calls=0,
                      llm_blocked=calls['llm_blocked'],local_embedding_calls=embedding.calls,
                      local_embedding_texts=embedding.texts,cache_hits=embedding.cache_hits,
                      elapsed_ms=round((time.monotonic()-start)*1000,1))
        return result
    finally:
        await rag.finalize_storages()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:
        value=asyncio.run(execute(json.loads(args.input.read_text(encoding='utf-8'))))
        atomic_json(args.output,value)
    except Exception as error:
        atomic_json(args.output,{'status':'ERROR','error':type(error).__name__+': '+str(error)[:1000],'cloud_calls':0})
        raise
