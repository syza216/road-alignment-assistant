"""Build M2 from the active source-checked course corpus; local CLI only."""
import argparse,json
from document_store import DocumentStore
from knowledge_store import ChunkStore
from runtime_paths import RUNTIME

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--document',required=True)
    args=parser.parse_args()
    data=ChunkStore(DocumentStore(RUNTIME/'documents')).publish(args.document)
    print(json.dumps({'revision':data['revision'],'changed':data['changed'],'tokenizer':data['tokenizer'],**data['summary']},ensure_ascii=False))
