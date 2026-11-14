"""Local, coordinate-preserving PDF extraction. Raw evidence never becomes a rule."""
from collections import Counter
from hashlib import sha256
from html import escape
from importlib.metadata import version
from pathlib import Path
import json
import math
import re
import time
import unicodedata

import numpy as np
import pymupdf

from document_store import atomic_json, fingerprint, now

PARSER_VERSION = 'pdf-layout-v1.2.0'
_OCR = None


def text_probe(text, *, expect_chinese=True):
    chars = [c for c in text if not c.isspace()]
    count = len(chars)
    cjk = sum('\u3400' <= c <= '\u9fff' for c in chars)
    bad = sum(c == '\ufffd' or unicodedata.category(c) in ('Co', 'Cs', 'Cc') for c in chars)
    reasons = []
    if count < 24:
        reasons.append('NO_OR_SPARSE_TEXT_LAYER')
    if bad / max(1, count) > 0.005:
        reasons.append('INVALID_OR_PRIVATE_GLYPHS')
    if expect_chinese and count >= 24 and cjk / count < 0.16:
        reasons.append('CHINESE_TEXT_LAYER_SUSPECT')
    return {'characters': count, 'cjk_characters': cjk, 'cjk_ratio': round(cjk / max(1, count), 4),
            'bad_characters': bad, 'requires_ocr': bool(reasons), 'reasons': reasons}


def clean_text(text):
    # No OCR digit substitution and no NFKC: preserve math and superscripts.
    edits = []
    cleaned = text.replace('\u3000', ' ').replace('\xa0', ' ')
    if cleaned != text:
        edits.append('SPACE_EQUIVALENTS')
    rows = [re.sub(r'[ \t]+', ' ', row).strip() for row in cleaned.splitlines()]
    cleaned = '\n'.join(rows).strip()
    if cleaned != text and not edits:
        edits.append('LAYOUT_WHITESPACE')
    return cleaned, edits


def kind_for(text):
    compact = re.sub(r'\s+', '', text)
    if re.match(r'^(注[：:]|注\d|附注)', compact):
        return 'NOTE'
    if re.match(r'^[表图]\d+[.．]\d+', compact):
        return 'CAPTION'
    if re.match(r'^\d+(?:\s*[.．]\s*\d+){0,3}[ \t]+\S', text) or (len(compact) < 40 and re.match(r'^第[一二三四五六七八九十\d]+章', compact)):
        return 'CLAUSE_OR_HEADING'
    return 'TEXT'


def ocr_engine():
    global _OCR
    if _OCR is None:
        from rapidocr import RapidOCR
        _OCR = RapidOCR(params={'EngineConfig.onnxruntime.intra_op_num_threads': 4,
                               'EngineConfig.onnxruntime.inter_op_num_threads': 1})
    return _OCR


def native_lines(page):
    lines = []
    for block in page.get_text('dict', flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']:
        if block.get('type') != 0:
            continue
        for row in block['lines']:
            text = ''.join(span['text'] for span in row['spans'])
            bbox = list(pymupdf.Rect(row['bbox']) * page.rotation_matrix)
            if text.strip():
                lines.append({'text': text, 'bbox': bbox, 'confidence': None})
    return sorted(lines, key=lambda x: (round(x['bbox'][1] / 3), x['bbox'][0]))


def local_ocr(page, dpi):
    pix = page.get_pixmap(dpi=dpi, alpha=False, colorspace=pymupdf.csRGB)
    data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    # RapidOCR accepts OpenCV BGR arrays; rendered image is RGB.
    result = ocr_engine()(np.ascontiguousarray(data[:, :, ::-1]))
    lines = []
    if result.txts is not None:
        for polygon, text, score in zip(result.boxes, result.txts, result.scores):
            xs, ys = polygon[:, 0], polygon[:, 1]
            lines.append({'text': str(text), 'confidence': float(score),
                          'bbox': [float(xs.min()) * page.rect.width / pix.width,
                                   float(ys.min()) * page.rect.height / pix.height,
                                   float(xs.max()) * page.rect.width / pix.width,
                                   float(ys.max()) * page.rect.height / pix.height]})
    initial_lines = [dict(row) for row in lines]
    refinements = []
    refined = []
    for index, row in enumerate(lines):
        width = row['bbox'][2] - row['bbox'][0]
        height = max(1, row['bbox'][3] - row['bbox'][1])
        suspect = (re.search(r'(.)\1{3}', row['text']) or
                   (row['confidence'] < .90 and width > page.rect.width * .3) or
                   (len(row['text']) < 12 and width / height > 25))
        if not suspect or len(refinements) >= 8:
            refined.append(row)
            continue
        region = (pymupdf.Rect(row['bbox']) + (-2, -2, 2, 2)) & page.rect
        crop = page.get_pixmap(dpi=240, clip=region, alpha=False, colorspace=pymupdf.csRGB)
        array = np.frombuffer(crop.samples, dtype=np.uint8).reshape(crop.height, crop.width, 3)
        retry = ocr_engine()(np.ascontiguousarray(array[:, :, ::-1]))
        candidates = []
        if retry.txts is not None:
            for polygon, text, score in zip(retry.boxes, retry.txts, retry.scores):
                candidates.append({'text': str(text), 'confidence': float(score),
                                   'bbox': [float(polygon[:, 0].min()) * region.width / crop.width + region.x0,
                                            float(polygon[:, 1].min()) * region.height / crop.height + region.y0,
                                            float(polygon[:, 0].max()) * region.width / crop.width + region.x0,
                                            float(polygon[:, 1].max()) * region.height / crop.height + region.y0]})
        candidate_score = sum(c['confidence'] for c in candidates) / max(1, len(candidates))
        improved = bool(candidates and candidate_score > .94 and
                        (candidate_score > row['confidence'] + .03 or
                         sum(len(c['text']) for c in candidates) > len(row['text']) * 1.5))
        refinements.append({'initial_line_index': index, 'original': row, 'region_bbox': list(region),
                            'dpi': 240, 'candidates': candidates, 'accepted_as_parse': improved})
        refined.extend(candidates if improved else [row])
    return sorted(refined, key=lambda x: (round(x['bbox'][1] / 3), x['bbox'][0])), {
        'engine': 'RapidOCR', 'version': version('rapidocr'), 'runtime': 'ONNX_CPU',
        'onnxruntime_version': version('onnxruntime'), 'dpi': dpi, 'cloud_calls': 0}, initial_lines, refinements


def union_box(rows):
    return [min(r['bbox'][0] for r in rows), min(r['bbox'][1] for r in rows),
            max(r['bbox'][2] for r in rows), max(r['bbox'][3] for r in rows)]


def center_inside(line, box, pad=0):
    x = (line['bbox'][0] + line['bbox'][2]) / 2
    y = (line['bbox'][1] + line['bbox'][3]) / 2
    return box[0] - pad <= x <= box[2] + pad and box[1] - pad <= y <= box[3] + pad


def table_blocks(page, lines):
    tables, used = [], set()
    # Ruling geometry is taken from the PDF; OCR supplies cell text, not its native broken encoding.
    for table in page.find_tables().tables:
        bbox = list(pymupdf.Rect(table.bbox) * page.rotation_matrix)
        if table.row_count < 2 or table.col_count < 2:
            continue
        cells = []
        grid = []
        for r, row in enumerate(table.rows):
            output_row = []
            for c, raw_cell in enumerate(row.cells):
                if raw_cell is None:
                    output_row.append(None)
                    continue
                box = list(pymupdf.Rect(raw_cell) * page.rotation_matrix)
                selected = [(i, line) for i, line in enumerate(lines) if center_inside(line, box)]
                selected.sort(key=lambda item: (round(item[1]['bbox'][1] / 3), item[1]['bbox'][0]))
                text = '\n'.join(line['text'] for _, line in selected)
                used.update(i for i, _ in selected)
                cell = {'row': r, 'column': c, 'bbox': box, 'raw_text': text,
                        'text': clean_text(text)[0], 'source_line_indexes': [i for i, _ in selected]}
                next_column = next((j for j in range(c + 1, len(row.cells)) if row.cells[j] is not None), len(row.cells))
                cell['column_span'] = next_column - c
                cell['row_span'] = sum(1 for other in table.rows[r:] if other.bbox[1] < raw_cell[3] - .1)
                cells.append(cell)
                output_row.append(cell['text'])
            grid.append(output_row)
        # Preserve missing/merged slots explicitly. Logical merged-header expansion is M2.
        html = '<table>' + ''.join('<tr>' + ''.join('<td>' + escape(v or '').replace('\n', '<br>') + '</td>' for v in row) + '</tr>' for row in grid) + '</table>'
        tables.append({'type': 'TABLE', 'bbox': bbox, 'raw_text': '\n'.join('\t'.join(v or '' for v in row) for row in grid),
                       'table_html': html, 'table_cells': cells, 'table_grid': grid,
                       'table_rows': table.row_count, 'table_columns': table.col_count,
                       'issues': ['TABLE_CELLS_REQUIRE_SOURCE_CHECK', 'MERGED_HEADER_SLOTS_PRESERVED']})
    return tables, used


def assemble_blocks(page, lines, engine):
    tables, used = table_blocks(page, lines)
    output = list(tables)
    # Group neighboring body lines conservatively. Clauses/notes/captions always start a new block.
    paragraph = []
    def flush():
        if paragraph:
            text = '\n'.join(row['text'] for row in paragraph)
            output.append({'type': kind_for(text), 'raw_text': text, 'bbox': union_box(paragraph),
                           'table_html': None, 'source_line_indexes': [row['_index'] for row in paragraph], 'issues': []})
            paragraph.clear()
    for index, original in enumerate(lines):
        if index in used:
            flush()
            continue
        row = {**original, '_index': index}
        if paragraph:
            previous = paragraph[-1]
            line_height = max(5, previous['bbox'][3] - previous['bbox'][1])
            same_paragraph = (kind_for(row['text']) == 'TEXT'
                              and row['bbox'][1] - previous['bbox'][3] < line_height * .9
                              and abs(row['bbox'][0] - previous['bbox'][0]) < 35
                              and row['bbox'][1] >= previous['bbox'][1])
            if not same_paragraph:
                flush()
        paragraph.append(row)
    flush()
    return sorted(output, key=lambda b: (round(b['bbox'][1] / 3), b['bbox'][0]))


def parse_local_page(document, page, mapping, folder, run_id, *, engine='auto', dpi=180):
    started = time.monotonic()
    native = native_lines(page)
    probe = text_probe('\n'.join(row['text'] for row in native))
    use_ocr = engine == 'ocr' or (engine == 'auto' and probe['requires_ocr'])
    issues = []
    if use_ocr:
        lines, metadata, initial_lines, refinements = local_ocr(page, dpi)
        issues.append({'code': 'OCR_SEMANTICS_UNVERIFIED', 'message': '本地OCR结果，数字、符号、条件与表格需要对照原页。'})
    else:
        lines = native
        metadata = {'engine': 'PyMuPDF', 'version': version('pymupdf'), 'cloud_calls': 0}
        if probe['requires_ocr']:
            issues.append({'code': 'UNRELIABLE_NATIVE_TEXT', 'message': '文字层探针不通过，当前结果不可直接用于规则。'})
    raw = {'native_lines': native, 'native_probe': probe, 'selected_lines': lines, 'parser': metadata}
    if use_ocr:
        raw.update(initial_ocr_lines=initial_lines, region_retries=refinements)
    return finalize_page(document, page, mapping, folder, run_id, lines=lines, metadata=metadata,
                         raw=raw, issues=issues, started=started)


def finalize_page(document, page, mapping, folder, run_id, *, lines, metadata, raw, issues, started, blocks=None):
    number = mapping['pdf_page']
    run_folder = folder / 'runs' / run_id
    raw_path = run_folder / 'raw' / f'{number:04}.json'
    atomic_json(raw_path, raw)
    image_path = folder / 'pages' / f'{number:04}.png'
    image_path.parent.mkdir(parents=True, exist_ok=True)
    if not image_path.exists():
        temp = image_path.with_name(image_path.stem + '.tmp.png')
        page.get_pixmap(dpi=130, alpha=False).save(temp)
        temp.replace(image_path)
    if blocks is None:
        blocks = assemble_blocks(page, lines, metadata['engine'])
    if not lines and not blocks:
        pix = page.get_pixmap(dpi=36, colorspace=pymupdf.csGRAY)
        ink_ratio = float((np.frombuffer(pix.samples, dtype=np.uint8) < 210).mean())
        if ink_ratio > .003:
            issues.append({'code': 'EMPTY_RECOGNITION_ON_NONBLANK_PAGE', 'message': '页面有可见内容但未读取到文字。'})
        else:
            issues.append({'code': 'BLANK_PAGE', 'message': '图像低分辨率空白探针通过。'})
    for order, block in enumerate(blocks):
        box = [round(float(v), 3) for v in block['bbox']]
        if len(box) != 4 or not all(math.isfinite(v) for v in box) or not (0 <= box[0] <= box[2] <= page.rect.width + 1 and 0 <= box[1] <= box[3] <= page.rect.height + 1):
            raise ValueError('解析坐标超出页面，停止发布该页。')
        text, edits = clean_text(block['raw_text'])
        block.update(text=text, bbox=box, coordinate_space='RENDERED_PAGE_PT', coordinate_unit='pt',
                     page_width_pt=round(page.rect.width, 3), page_height_pt=round(page.rect.height, 3),
                     page_idx=number - 1, pdf_page=number, printed_page=mapping['printed_page'],
                     document_id=document['id'], document_version=document['document_version'],
                     parse_run_id=run_id, reading_order=order, parser_version=PARSER_VERSION,
                     parser=metadata, cleaning_log=edits, review_state='UNVERIFIED',
                     content_kind=mapping['content_kind'])
        identity = {key: block[key] for key in ('document_version', 'pdf_page', 'type', 'bbox', 'raw_text', 'parser_version')}
        block['block_id'] = 'block-' + fingerprint(identity)[:24]
        block['raw_content_sha256'] = sha256(block['raw_text'].encode()).hexdigest()
        if re.search(r'(?<=\d)[OlI](?=\d)|\d[，,]\d{3}\b', text):
            block.setdefault('issues', []).append('POSSIBLE_NUMERIC_GLYPH_REQUIRES_CHECK')
    confidence_values = [r['confidence'] for r in lines if r.get('confidence') is not None]
    low = [r for r in lines if r.get('confidence') is not None and r['confidence'] < .85]
    if low:
        issues.append({'code': 'LOW_CONFIDENCE_LINES', 'count': len(low), 'message': '部分识别行置信分低，仅用于定位问题。'})
    footer_candidates = [row for row in lines if row['bbox'][1] > page.rect.height * .88
                         and re.fullmatch(r'[·•.\-—\s]*([0-9]{1,4}|[IVXLCDMivxlcdm]{1,12})[·•.\-—\s]*', row['text'])]
    printed_candidate = None
    if len(footer_candidates) == 1:
        printed_candidate = re.sub(r'[·•.\-—\s]', '', footer_candidates[0]['text'])
    content = '\n'.join(row['text'] for row in lines)
    content_kind_candidate = ('COMMENTARY' if '条文说明' in re.sub(r'\s', '', content) else 'UNKNOWN')
    table_count = sum(b['type'] == 'TABLE' for b in blocks)
    if table_count:
        issues.append({'code': 'TABLES_UNVERIFIED', 'count': table_count, 'message': '表格结构已保留，尚未作为正式规则。'})
    state = 'NEEDS_REVIEW' if any(i['code'] != 'BLANK_PAGE' for i in issues) else 'SUCCESS'
    result = {'schema_version': 1, 'document_id': document['id'], 'document_version': document['document_version'],
              'source_sha256': document['sha256'], 'parse_run_id': run_id,
              'pdf_page': number, 'page_idx': number - 1, 'printed_page': mapping['printed_page'],
              'printed_page_candidate': printed_candidate, 'content_kind_candidate': content_kind_candidate,
              'rotation': page.rotation, 'width_pt': page.rect.width, 'height_pt': page.rect.height,
              'state': state, 'parser': metadata, 'parser_version': PARSER_VERSION,
              'native_probe': raw.get('native_probe', {}), 'issues': issues,
              'blocks': blocks, 'blocks_sha256': fingerprint(blocks),
              'mean_line_confidence': sum(confidence_values) / len(confidence_values) if confidence_values else None,
              'raw_artifact': raw_path.relative_to(folder).as_posix(),
              'raw_artifact_sha256': sha256(raw_path.read_bytes()).hexdigest(),
              'image_artifact': image_path.relative_to(folder).as_posix(),
              'elapsed_seconds': round(time.monotonic() - started, 3), 'created_at': now(), 'cloud_calls': 0}
    relative = Path('runs') / run_id / 'pages' / f'{number:04}.json'
    atomic_json(folder / relative, result)
    return result, relative.as_posix()


def repeated_margin_candidates(pages):
    occurrences = {}
    for page in pages:
        for block in page['blocks']:
            text = re.sub(r'\s+', '', block['raw_text'])
            if (2 <= len(text) <= 60 and block['type'] == 'TEXT'
                    and (block['bbox'][3] < page['height_pt'] * .1 or block['bbox'][1] > page['height_pt'] * .9)
                    and not re.search(r'[%‰≤≥=]', text) and not re.fullmatch(r'\W*\d+\W*', text)):
                occurrences.setdefault(text, []).append({'pdf_page': page['pdf_page'], 'block_id': block['block_id'],
                                                          'y_ratio': round(block['bbox'][1] / page['height_pt'], 4)})
    return [{'text': text, 'occurrences': refs, 'action': 'CANDIDATE_ONLY_NOT_REMOVED'}
            for text, refs in occurrences.items() if len({r['pdf_page'] for r in refs}) >= 3
            and max(r['y_ratio'] for r in refs) - min(r['y_ratio'] for r in refs) < .025]
