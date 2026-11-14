"""Build the separate local teaching-case index without changing core chunks."""
import argparse,json
from document_store import DocumentStore
from issue_library import IssueChunks
from rag_service import RetrievalService
from runtime_paths import RUNTIME

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--document',required=True);args=parser.parse_args()
    service=RetrievalService(IssueChunks(DocumentStore(RUNTIME/'documents')),root=RUNTIME/'knowledge/issues',reference=True)
    print(json.dumps(service.index.build(args.document),ensure_ascii=False))
