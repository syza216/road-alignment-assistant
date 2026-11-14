"""Durable one-page-at-a-time parser, run in a separate local process."""
from pathlib import Path
import argparse
import json
import os
import sys
import time

import psutil
import pymupdf

from document_store import DocumentStore, atomic_json, now
from document_parse import parse_local_page, repeated_margin_candidates


def execute(store, run_id, progress=None):
    job = store.run(run_id)
    store.process(run_id, pid=os.getpid(), created=psutil.Process().create_time())
    document = store.get(job['document_id'])
    folder = store.folder(document['id'])
    completed = []
    try:
        if not store.intact(document['id']):
            raise ValueError('原PDF摘要不一致。')
        with pymupdf.open(folder / 'original.pdf') as pdf:
            for item in job['pages']:
                if progress:progress(store.run(run_id)['done'],job['total'])
                if item.get('state') in ('SUCCESS','NEEDS_REVIEW'):
                    continue
                number = item['pdf_page']
                store.start_page(run_id, number)
                try:
                    mapping = store.mapping(document['id'], number)
                    if job['settings']['engine'] == 'mineru':
                        from document_mineru import parse_mineru_page
                        parsed, output = parse_mineru_page(document, pdf[number - 1], mapping, folder, run_id)
                    else:
                        parsed, output = parse_local_page(document, pdf[number - 1], mapping, folder, run_id,
                                                          engine=job['settings']['engine'], dpi=job['settings']['dpi'])
                    store.set_candidate_mapping(document['id'], number, parsed['printed_page_candidate'])
                    store.finish_page(run_id, number, state=parsed['state'], output=output)
                    completed.append(parsed)
                except Exception as error:
                    store.finish_page(run_id, number, state='FAILED', error=f'{type(error).__name__}: {error}'[:1200])
                print(json.dumps({'run_id': run_id, 'pdf_page': number, 'done': store.run(run_id)['done']}, ensure_ascii=False), flush=True)
        if not store.intact(document['id']):
            raise ValueError('解析期间原PDF摘要发生变化，结果不得使用。')
        final = store.run(run_id)
        state = 'PARTIAL' if final['failed'] else 'COMPLETED'
        if final['failed'] == final['total']:
            state = 'FAILED'
        atomic_json(folder / 'runs' / run_id / 'manifest.json',
                    {'run': final, 'finished_at': now(), 'document_sha256': document['sha256'],
                     'repeated_margin_candidates': repeated_margin_candidates(completed),
                     'coverage_notice': '任务完成只代表所选页面已处理，语义和规范适用性仍需核查。', 'cloud_calls': 0})
        store.process(run_id, status=state)
    except InterruptedError:
        store.process(run_id, status='INTERRUPTED', error='在页面边界停止，已完成页面保留。')
        raise
    except Exception as error:
        store.process(run_id, status='FAILED', error=f'{type(error).__name__}: {error}'[:1200])
        raise


def recover_stopped_jobs(store):
    """Mark only verifiably absent workers; never terminate an unrelated process."""
    with store.connect() as db:
        jobs = db.execute("SELECT id,pid,process_created,created FROM runs WHERE status IN ('QUEUED','RUNNING')").fetchall()
    from datetime import datetime
    for job in jobs:
        if (datetime.fromisoformat(now()) - datetime.fromisoformat(job['created'])).total_seconds() < 30:
            continue
        alive = False
        try:
            process = psutil.Process(job['pid']) if job['pid'] else None
            alive = bool(process and abs(process.create_time() - job['process_created']) < .1)
        except (psutil.Error, TypeError):
            pass
        if not alive:
            store.process(job['id'], status='INTERRUPTED', error='解析进程已结束，已保存页面保留；可重试未完成页。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--run', required=True)
    args = parser.parse_args()
    execute(DocumentStore(args.root), args.run)
