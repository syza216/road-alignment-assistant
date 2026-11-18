"""Loopback PDF registry, parse jobs, original-page evidence and correction history."""
from pathlib import Path
from typing import Literal
import json
import os
import re
import subprocess
import sys

from fastapi import HTTPException, Request
from app_ui import render_page
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from runtime_paths import RUNTIME, SOURCE
from document_store import DocumentStore, DocumentConflict
from document_corpus import CorpusStore
from knowledge_store import ChunkStore
from document_worker import recover_stopped_jobs
from http_local import same_origin

STORE = DocumentStore(RUNTIME / 'documents')


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class ParseRequest(Strict):
    pages: str = Field(default='all', max_length=200)
    engine: Literal['auto', 'native', 'ocr', 'mineru'] = 'auto'
    retry_of: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')


class MappingRequest(Strict):
    printed_page: str | None = Field(default=None, max_length=20)
    content_kind: Literal['MAIN_TEXT', 'COMMENTARY', 'FRONT_MATTER', 'OTHER', 'UNKNOWN'] = 'UNKNOWN'
    actor: Literal['USER_RECORDED'] = 'USER_RECORDED'
    basis: str = Field(min_length=1, max_length=1200)


class AnnotationRequest(Strict):
    run_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    block_id: str | None = Field(default=None, pattern=r'^block-[0-9a-f]{24}$')
    type: Literal['CORRECTION', 'SOURCE_CHECK', 'ISSUE']
    actor: Literal['USER_RECORDED'] = 'USER_RECORDED'
    basis: str = Field(min_length=1, max_length=1200)
    corrected_text: str | None = Field(default=None, max_length=20000)


def page_selection(value, count):
    if value.strip().lower() == 'all':
        return list(range(1, count + 1))
    output = set()
    for part in value.replace('，', ',').split(','):
        part = part.strip()
        if not re.fullmatch(r'\d+(?:-\d+)?', part):
            raise ValueError('页序可填 all、1 或 1-3,5。')
        limits = [int(x) for x in part.split('-')]
        start, end = limits[0], limits[-1]
        if not 1 <= start <= end <= count:
            raise ValueError('所选 PDF 页序超出范围或顺序颠倒。')
        output.update(range(start, end + 1))
    if not output:
        raise ValueError('至少选择一页。')
    return sorted(output)


def act(fn):
    try:
        return fn()
    except DocumentConflict as error:
        raise HTTPException(409, str(error)) from error
    except KeyError:
        raise HTTPException(404, '未找到规范文件、页面或任务。') from None
    except (ValueError, OSError) as error:
        raise HTTPException(422, str(error)[:1200]) from error


async def body(request, limit=32 * 1024):
    same_origin(request)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, '文件或请求超过大小限制。')
        data.extend(chunk)
    return bytes(data)


async def model(request, cls):
    try:
        return cls.model_validate_json(await body(request))
    except ValidationError as error:
        raise HTTPException(422, '；'.join(e['msg'] for e in error.errors()[:3])) from error


def launch(store, job):
    import psutil
    from workflow_worker import enqueue
    store.process(job['id'],pid=os.getpid(),created=psutil.Process().create_time(),status=None)
    task=enqueue('PDF_PARSE',{'root':str(store.root),'run_id':job['id'],
        'source_sha256':store.get(job['document_id'])['sha256']})
    return store.run(job['id'])|{'workflow_task_id':task['id']}


def render_original_page(store, doc_id, number):
    import pymupdf
    store.mapping(doc_id, number)
    if not store.intact(doc_id):
        raise ValueError('PDF 摘要已变化。')
    folder = store.folder(doc_id)
    image = folder / 'pages' / f'{number:04}.png'
    if not image.exists():
        image.parent.mkdir(parents=True, exist_ok=True)
        with pymupdf.open(folder / 'original.pdf') as pdf:
            data = pdf[number - 1].get_pixmap(dpi=130, alpha=False).tobytes('png')
        # Concurrent readers may atomically publish the same deterministic render.
        from uuid import uuid4
        temp = image.with_name(uuid4().hex + '.tmp')
        temp.write_bytes(data)
        os.replace(temp, image)
    return image


def install_document_routes(app, store=STORE):
    corpus = CorpusStore(store)
    chunks = ChunkStore(store)
    @app.get('/documents')
    def page(tab: Literal['register','chunks','search']='register'):
        return render_page('knowledge.html' if tab=='search' else 'documents.html')

    @app.get('/api/documents')
    def documents():
        recover_stopped_jobs(store)
        return {'documents': act(store.list), 'cloud_calls': 0}

    @app.post('/api/documents/register')
    async def register(request: Request, filename: str = 'standard.pdf', source_description: str = '用户本机提供，来源待核实。',
                       title: str = '', standard_code: str = '', edition: str = ''):
        content = await body(request, 32 * 1024 * 1024)
        if not filename.lower().endswith('.pdf'):
            raise HTTPException(415, '这里只接收 PDF 规范文件。')
        if len(filename) > 180 or len(source_description) > 1200 or len(title) > 160 or len(standard_code) > 60 or len(edition) > 60:
            raise HTTPException(422, '文件名或登记信息过长。')
        document, reused = await run_in_threadpool(lambda: act(lambda: store.register(content, filename,
                   title=title, standard_code=standard_code, edition=edition, source_description=source_description)))
        return {'document': document, 'reused': reused}

    @app.get('/api/documents/jobs/{run_id}')
    def job(run_id: str):
        recover_stopped_jobs(store)
        return act(lambda: store.run(run_id))

    @app.get('/api/documents/{document_id}')
    def detail(document_id: str):
        recover_stopped_jobs(store)
        return act(lambda: store.get(document_id))

    @app.post('/api/documents/{document_id}/parse')
    async def parse(document_id: str, request: Request):
        data = await model(request, ParseRequest)
        recover_stopped_jobs(store)
        document = act(lambda: store.get(document_id))
        selected = act(lambda: page_selection(data.pages, document['page_count']))
        job = act(lambda: store.create_run(document_id, selected, data.engine, retry_of=data.retry_of))
        return act(lambda: launch(store, job))

    @app.get('/api/documents/{document_id}/pages/{number}')
    def parsed_page(document_id: str, number: int, run_id: str | None = None):
        return act(lambda: store.page(document_id, number, run_id))

    @app.get('/api/documents/{document_id}/pages/{number}/image')
    def image(document_id: str, number: int):
        path = act(lambda: render_original_page(store, document_id, number))
        return FileResponse(path, media_type='image/png', headers={'Cache-Control': 'no-cache'})

    @app.get('/api/documents/{document_id}/pages/{number}/raw')
    def raw(document_id: str, number: int, run_id: str | None = None):
        parsed = act(lambda: store.page(document_id, number, run_id))['parse']
        if not parsed:
            raise HTTPException(404, '本页尚未解析。')
        return FileResponse(store.folder(document_id) / parsed['raw_artifact'], media_type='application/json')

    @app.post('/api/documents/{document_id}/pages/{number}/mapping')
    async def mapping(document_id: str, number: int, request: Request):
        data = await model(request, MappingRequest)
        return act(lambda: store.update_mapping(document_id, number, **data.model_dump()))

    @app.post('/api/documents/{document_id}/pages/{number}/annotations')
    async def annotate(document_id: str, number: int, request: Request):
        data = await model(request, AnnotationRequest)
        payload = data.model_dump(exclude={'run_id', 'block_id'})
        record_id = act(lambda: store.annotate(document_id, number, data.run_id, data.block_id, payload))
        return {'id': record_id, 'raw_preserved': True}

    @app.get('/api/documents/{document_id}/export')
    def export(document_id: str):
        document = act(lambda: store.get(document_id))
        parsed = [act(lambda: store.page(document_id, n)) for n in range(1, document['page_count'] + 1)]
        return JSONResponse({'document': document, 'pages': parsed, 'cloud_calls': 0},
                            headers={'Content-Disposition': 'attachment; filename="document-evidence.json"'})

    @app.get('/api/documents/{document_id}/corpus')
    def selected_corpus(document_id: str):
        return act(lambda: {'corpus': corpus.load(document_id), 'cloud_calls': 0})

    @app.get('/api/documents/{document_id}/check-index')
    def check_index(document_id: str):
        from rule_store import STORE as rules
        from document_check_index import build_index

        document = act(lambda: store.get(document_id))
        try:
            snapshot = rules.snapshot()
        except (KeyError, ValueError, OSError):
            return {'entries': []}
        if snapshot['document_id'] != document_id or not document['source_intact']:
            return {'entries': []}
        try:
            bundle = rules.bundle()
        except (KeyError, ValueError, OSError):
            bundle = {'rules': []}
        return {'entries': build_index(document['page_count'], snapshot, bundle)}

    @app.get('/api/documents/{document_id}/corpus/export')
    def export_corpus(document_id: str):
        selected = act(lambda: corpus.load(document_id))
        if selected is None:
            raise HTTPException(404, '本规范尚未整理课程资料范围。')
        return JSONResponse(selected, headers={
            'Content-Disposition': 'attachment; filename="selected-course-corpus.json"'})

    @app.get('/api/documents/{document_id}/chunks')
    def chunk_summary(document_id: str):
        def read():
            data=chunks.load(document_id)
            if data is None:return {'snapshot':None,'cloud_calls':0}
            fields=('chunk_id','entry_id','title','kind','role','clause_path','metric_ids','token_count','part','parts','review_state')
            return {'snapshot':{k:data[k] for k in ('revision','corpus_revision','chunker_version','tokenizer','summary','notice')},
                    'chunks':[{k:c[k] for k in fields} for c in data['chunks']],'cloud_calls':0}
        return act(read)

    @app.get('/api/documents/{document_id}/chunks/export')
    def export_chunks(document_id: str):
        data=act(lambda:chunks.load(document_id))
        if data is None:raise HTTPException(404,'尚未构建语义切片。')
        return JSONResponse(data,headers={'Content-Disposition':'attachment; filename="semantic-chunks.json"'})

    @app.get('/api/documents/{document_id}/chunks/{chunk_id}')
    def chunk_detail(document_id: str,chunk_id: str):
        return act(lambda:chunks.detail(document_id,chunk_id))

    @app.get('/api/documents/{document_id}/chunks/{chunk_id}/evidence')
    def chunk_evidence(document_id: str,chunk_id: str):
        return act(lambda:chunks.evidence(document_id,chunk_id))

    @app.get('/api/documents/{document_id}/original')
    def original(document_id: str):
        if not act(lambda: store.intact(document_id)):
            raise HTTPException(409, 'PDF 摘要已变化。')
        return FileResponse(store.folder(document_id) / 'original.pdf', media_type='application/pdf')
