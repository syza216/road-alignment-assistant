"""Explicit local M3 vector build; no cloud calls."""
import argparse,json
from document_store import DocumentStore
from knowledge_store import ChunkStore
from runtime_paths import RUNTIME
from semantic_index import SemanticIndex,model_info
from lightrag_adapter import LightRAGAdapter

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--document',required=True);parser.add_argument('--lightrag',action='store_true');args=parser.parse_args()
    chunks=ChunkStore(DocumentStore(RUNTIME/'documents'))
    result=SemanticIndex(chunks).build(args.document,
        progress=lambda done,total:print(f'Local embeddings {done}/{total}',flush=True))
    print(json.dumps(result,ensure_ascii=False),flush=True)
    if args.lightrag:
        value=LightRAGAdapter().build(chunks.load(args.document),model_info())
        print(json.dumps({k:value[k] for k in ('index_id','workspace','changed')},ensure_ascii=False),flush=True)
