"""Versioned, source-pinned course corpus. No rule activation or model calls."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import math
import re

from document_store import atomic_json, fingerprint, now

METRICS = frozenset(('horizontal_radius', 'horizontal_curve_length', 'max_grade',
                     'min_grade_length', 'crest_radius', 'sag_radius', 'vertical_curve_length'))
ID = re.compile(r'^[a-z][a-z0-9_.-]{0,79}$')


def require(condition, message):
    if not condition:
        raise ValueError('范围资料校验失败：' + message)


def raw_signature(blocks):
    return fingerprint([{k: b[k] for k in ('block_id', 'type', 'bbox', 'raw_text', 'raw_content_sha256')}
                        for b in blocks])


def raw_artifact_digest(store, document_id, parsed):
    # Early M1 runs predate the page-level raw digest. Pin their actual bytes now.
    folder = store.folder(document_id)
    path = (folder / parsed['raw_artifact']).resolve()
    require(path.is_relative_to(folder.resolve()) and path.is_file(), '原始解析路径无效')
    actual = sha256(path.read_bytes()).hexdigest()
    require(not parsed.get('raw_artifact_sha256') or parsed['raw_artifact_sha256'] == actual, '原始解析摘要已变化')
    return actual


def make_source(store, document_id, page, run_id, indices, *, bbox=None):
    """Pin explicit parser output and, where OCR missed text, a visual source region."""
    data = store.page(document_id, page, run_id)
    parsed = data['parse']
    require(parsed is not None, '指定页面没有解析结果')
    blocks = [parsed['blocks'][i] for i in indices]
    require(bool(blocks), '来源块不能为空')
    bounds = bbox or [min(b['bbox'][0] for b in blocks), min(b['bbox'][1] for b in blocks),
                      max(b['bbox'][2] for b in blocks), max(b['bbox'][3] for b in blocks)]
    image = store.folder(document_id) / 'pages' / f'{page:04}.png'
    return {'pdf_page': page, 'printed_page': data['mapping']['printed_page'],
            'parse_run_id': run_id, 'block_ids': [b['block_id'] for b in blocks],
            'raw_blocks_sha256': raw_signature(blocks), 'page_blocks_sha256': parsed['blocks_sha256'],
            'raw_artifact_sha256': raw_artifact_digest(store, document_id, parsed), 'bbox': bounds,
            'locator_kind': 'ASSISTANT_VISUAL_REGION' if bbox else 'PARSE_BLOCK_UNION',
            'page_image': str(image.relative_to(store.folder(document_id))).replace('\\', '/'),
            'page_image_sha256': sha256(image.read_bytes()).hexdigest()}


class CorpusStore:
    def __init__(self, documents):
        self.documents = documents

    def folder(self, document_id):
        return self.documents.folder(document_id) / 'corpora'

    def validate(self, document_id, payload, *, sources=True):
        require(payload.get('schema_version') == 1, '不支持的版本')
        require(payload.get('document_id') == document_id, '文档编号不一致')
        document = self.documents.get(document_id, include_pages=False)
        require(payload.get('source_sha256') == document['sha256'], '规范版本不一致')
        require(document['source_intact'], '原始 PDF 摘要已变化')
        require(payload.get('formal_rules_activated') == 0, '整理资料不能自动启用正式规则')
        require(payload.get('independent_human_review') is False, '助手整理不能代替独立审核')
        require(payload.get('cloud_calls') == 0, '此模块仅处理本地资料')
        entries = payload.get('entries', [])
        require(isinstance(entries, list) and 0 < len(entries) <= 300, '条目数量无效')
        ids = [e.get('id', '') for e in entries]
        require(all(isinstance(i, str) and ID.fullmatch(i) for i in ids), '条目编号无效')
        require(len(set(ids)) == len(ids), '条目编号重复')
        by_id = dict(zip(ids, entries))
        metrics = payload.get('metrics', [])
        require(len(metrics) == 7 and {m.get('id') for m in metrics} == METRICS, '必须明确七类指标')
        excluded = payload.get('exclusions', [])
        excluded_ids = [e.get('id', '') for e in excluded]
        require(len(set(excluded_ids)) == len(excluded_ids) and all(ID.fullmatch(i) for i in excluded_ids), '排除项编号无效')
        require(not set(excluded_ids).intersection(ids), '排除项不能同时作为可用条目')
        for item in excluded:
            require(bool(item.get('reason')) and bool(item.get('handling')), '排除项缺少原因或处理方式')
        for metric in metrics:
            links = metric.get('entry_ids', [])
            require(links and len(set(links)) == len(links) and all(i in by_id for i in links), '指标的依据链缺失')
            require(metric.get('required_inputs') and metric.get('limitations'), '指标必须保留数据要求和范围限制')
            linked = [by_id[i] for i in links]
            require(any(e['kind'] == 'TABLE' and e['role'] == 'PRIMARY' for e in linked), '缺少主要数值表')
            require(any(e['kind'] == 'CLAUSE' and e['role'] == 'PRIMARY' for e in linked), '缺少主要正文')
            require(all(metric['id'] in e['metric_ids'] for e in linked), '指标与条目关联不一致')
        page_cache = {}
        for entry in entries:
            require(entry.get('kind') in ('CLAUSE', 'TABLE', 'NOTE'), '条目类型无效')
            require(entry.get('role') in ('PRIMARY', 'CONDITION', 'BACKGROUND', 'REFERENCE_ONLY'), '用途无效')
            require(bool(entry.get('title')) and bool(entry.get('text', '').strip()), '缺少标题或正文')
            require(entry.get('quality_state') in ('ASSISTANT_VISUAL_CHECKED','GENERATED_EXAMPLE'), '正文尚未对照原图')
            require(entry.get('independent_human_review') is False, '不能自动声明人工审核通过')
            require(set(entry.get('metric_ids', [])).issubset(METRICS), '未知指标')
            require(bool(entry.get('change_reason')), '缺少整理说明')
            if entry['kind'] == 'TABLE':
                grid = entry.get('table_grid')
                require(isinstance(grid, list) and grid and all(isinstance(r, list) for r in grid), '表格必须保存结构')
                require(len({len(r) for r in grid}) == 1, '表格列数不一致')
                require(all(v is None or isinstance(v, str) for r in grid for v in r), '表格单元格类型错误')
                occupied, covered = set(), set()
                for merge in entry.get('merges', []):
                    require(isinstance(merge, list) and len(merge) == 4 and all(type(v) is int for v in merge), '合并单元格格式无效')
                    r, c, rs, cs = merge
                    require(0 <= r < len(grid) and 0 <= c < len(grid[0]) and rs >= 1 and cs >= 1 and
                            r + rs <= len(grid) and c + cs <= len(grid[0]), '合并单元格超出表格')
                    cells = {(y, x) for y in range(r, r + rs) for x in range(c, c + cs)}
                    require(not occupied.intersection(cells), '合并单元格重叠')
                    occupied.update(cells)
                    hidden = cells - {(r, c)}
                    require(grid[r][c] is not None and all(grid[y][x] is None for y, x in hidden), '合并单元格遮挡了有效数据')
                    covered.update(hidden)
                require(all(value is not None or (r, c) in covered for r, row in enumerate(grid) for c, value in enumerate(row)), '未说明的空单元格')
            for ref in entry.get('relations', []):
                require(ref.get('target') in by_id or ref.get('target') in excluded_ids, '未登记的关联依据')
                require(ref.get('type') in ('REQUIRES', 'EXPLAINS', 'EXCEPTION_GATE', 'OUT_OF_SCOPE'), '关联类型无效')
                if ref['target'] in excluded_ids:
                    require(ref['type'] == 'OUT_OF_SCOPE', '未完成依据必须明确为范围外')
            require(bool(entry.get('sources')), '条目没有原页来源')
            for src in entry['sources']:
                page, run = src.get('pdf_page'), src.get('parse_run_id', '')
                require(type(page) is int and 1 <= page <= document['page_count'], '页序无效')
                require(isinstance(run, str) and re.fullmatch(r'[0-9a-f]{32}', run), '任务编号无效')
                require(src.get('printed_page') is not None, '使用来源须确认印刷页码')
                bbox = src.get('bbox', [])
                require(len(bbox) == 4 and all(type(v) in (int, float) and math.isfinite(v) for v in bbox), '坐标无效')
                require(src.get('block_ids') and len(set(src['block_ids'])) == len(src['block_ids']), '来源块无效')
                if not sources:
                    continue
                key = (page, run)
                if key not in page_cache:
                    page_cache[key] = self.documents.page(document_id, page, run)
                data = page_cache[key]
                parsed = data['parse']
                require(parsed and parsed['blocks_sha256'] == src['page_blocks_sha256'], '固定任务的页面内容已变化')
                require(raw_artifact_digest(self.documents, document_id, parsed) == src['raw_artifact_sha256'], '原始解析摘要已变化')
                require(data['mapping']['printed_page'] == src['printed_page'], '页码映射已变化，需重新核对')
                require(0 <= bbox[0] < bbox[2] <= data['mapping']['width_pt'] and
                        0 <= bbox[1] < bbox[3] <= data['mapping']['height_pt'], '坐标超出页面')
                blocks = {b['block_id']: b for b in parsed['blocks']}
                require(all(i in blocks for i in src['block_ids']), '找不到固定来源块')
                require(raw_signature([blocks[i] for i in src['block_ids']]) == src['raw_blocks_sha256'], '来源块摘要已变化')
                relative = Path(src.get('page_image', ''))
                require(relative.as_posix() == f'pages/{page:04}.png', '原页图路径无效')
                path = self.documents.folder(document_id) / relative
                require(path.is_file() and sha256(path.read_bytes()).hexdigest() == src['page_image_sha256'], '原页图摘要已变化')
        return payload

    def publish(self, document_id, payload):
        """Local authoring only; original runs remain immutable, pointer swaps atomically."""
        payload = deepcopy(payload)
        payload.pop('revision', None)
        self.validate(document_id, payload)
        revision = fingerprint(payload)
        folder = self.folder(document_id)
        path = folder / (revision + '.json')
        if path.exists():
            require(json.loads(path.read_text(encoding='utf-8')) == payload, '版本文件冲突')
        else:
            atomic_json(path, payload)
        atomic_json(folder / 'active.json', {'revision': revision, 'activated_at': now()})
        return revision

    def load(self, document_id):
        folder = self.folder(document_id)
        pointer = folder / 'active.json'
        if not pointer.is_file():
            return None
        revision = json.loads(pointer.read_text(encoding='utf-8')).get('revision', '')
        require(isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{64}', revision), '版本指针无效')
        payload = json.loads((folder / (revision + '.json')).read_text(encoding='utf-8'))
        require(fingerprint(payload) == revision, '整理资料摘要已变化')
        self.validate(document_id, payload)
        entries = payload['entries']
        return {**payload, 'revision': revision, 'summary': {
            'metrics': len(payload['metrics']), 'entries': len(entries),
            'pages': sorted({s['pdf_page'] for e in entries for s in e['sources']}),
            'primary_tables': sum(e['kind'] == 'TABLE' and e['role'] == 'PRIMARY' for e in entries),
            'clauses': sum(e['kind'] == 'CLAUSE' for e in entries),
            'notes': sum(e['kind'] == 'NOTE' for e in entries),
            'reference_only': sum(e['role'] == 'REFERENCE_ONLY' for e in entries),
            'quality_state': 'ASSISTANT_VISUAL_CHECKED', 'formal_rules_activated': 0}}

    def page_entries(self, document_id, page):
        corpus = self.load(document_id)
        if not corpus:
            return {'corpus': None, 'entries': []}
        return {'corpus': {k: corpus[k] for k in ('revision', 'title', 'independent_human_review')},
                'entries': [e for e in corpus['entries'] if any(s['pdf_page'] == page for s in e['sources'])]}
