"""Publish a locally prepared visual transcription; never infer missing source text."""
from pathlib import Path
import argparse
import json

from document_store import DocumentStore, fingerprint
from document_corpus import CorpusStore, make_source
from runtime_paths import RUNTIME


def publish_authoring(store, authoring):
    doc_id = authoring['document_id']
    if not store.intact(doc_id) or store.get(doc_id)['sha256'] != authoring['source_sha256']:
        raise ValueError('原始文件版本不一致。')
    # These labels are explicitly transcribed from each inspected page footer.
    for label in authoring['page_labels']:
        old = store.mapping(doc_id, label['pdf_page'])
        if old['printed_page'] != label['printed_page']:
            if old['printed_page'] is not None:
                raise ValueError('已有印刷页码与转录不同，须先核查，不能覆盖。')
            store.update_mapping(doc_id, label['pdf_page'], printed_page=label['printed_page'],
                                 content_kind='MAIN_TEXT', actor='ASSISTANT_VISUAL', basis=label['basis'])
    payload = {k: v for k, v in authoring.items() if k not in ('page_labels', 'runs', 'entries')}
    payload['entries'] = []
    for spec in authoring['entries']:
        entry = {k: v for k, v in spec.items() if k != 'source_selections'}
        entry['sources'] = [make_source(store, doc_id, s['pdf_page'], authoring['runs'][s['run']],
                            s['indices'], bbox=s.get('bbox')) for s in spec['source_selections']]
        entry.update(quality_state='ASSISTANT_VISUAL_CHECKED', independent_human_review=False)
        payload['entries'].append(entry)
    corpus = CorpusStore(store)
    revision = corpus.publish(doc_id, payload)
    # Cross-link the new corpus with the existing append-only page history.
    for entry in payload['entries']:
        for src in entry['sources']:
            page = store.page(doc_id, src['pdf_page'], src['parse_run_id'])
            key = fingerprint({'revision': revision, 'entry': entry['id'], 'source': src})
            if any(a['payload'].get('curation_key') == key for a in page['annotations']):
                continue
            store.annotate(doc_id, src['pdf_page'], src['parse_run_id'],
                           src['block_ids'][0] if len(src['block_ids']) == 1 else None,
                           {'type': 'SOURCE_CHECK', 'actor': 'ASSISTANT_VISUAL', 'curation_key': key,
                            'corpus_revision': revision, 'curated_entry_id': entry['id'],
                            'source_block_ids': src['block_ids'],
                            'basis': entry['title'] + '：' + entry['change_reason'] +
                                     ' 完整整理内容见本次课程资料范围；原始解析保留，待独立复核。'})
    return corpus.load(doc_id)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    args = parser.parse_args()
    prepared = json.loads(args.input.read_text(encoding='utf-8'))
    result = publish_authoring(DocumentStore(RUNTIME / 'documents'), prepared)
    print(json.dumps({'revision': result['revision'], **result['summary']}, ensure_ascii=False))
