"""Versioned adapter for the isolated local MinerU 4 Basic parser."""
from pathlib import Path
from html.parser import HTMLParser
import json
import os
import subprocess
import time

from runtime_paths import RUNTIME, SOURCE
from document_parse import finalize_page, native_lines, text_probe


class TableText(HTMLParser):
    """Extract table display cells without executing or displaying supplied HTML."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell = [], None, None
        self.cells = []
        self.occupied = set()
        self.column = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
            self.column = 0
        elif tag in ('td', 'th'):
            self.cell = []
            self.attrs = dict(attrs)
        elif tag == 'br' and self.cell is not None:
            self.cell.append('\n')

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            text = ''.join(self.cell).strip()
            if self.row is not None:
                while (len(self.rows), self.column) in self.occupied:
                    self.column += 1
                rowspan, colspan = int(self.attrs.get('rowspan', '1')), int(self.attrs.get('colspan', '1'))
                if not 1 <= rowspan <= 100 or not 1 <= colspan <= 100:
                    raise ValueError('表格合并跨度超出限制。')
                self.cells.append({'row': len(self.rows), 'column': self.column, 'raw_text': text, 'text': text,
                                   'row_span': rowspan, 'column_span': colspan})
                for r in range(len(self.rows), len(self.rows) + rowspan):
                    for c in range(self.column, self.column + colspan):
                        self.occupied.add((r, c))
                self.column += colspan
                self.row.append(text)
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def grid(self):
        if not self.cells:
            return []
        height = max(c['row'] + c['row_span'] for c in self.cells)
        width = max(c['column'] + c['column_span'] for c in self.cells)
        if height > 200 or width > 100:
            raise ValueError('表格行列超出限制。')
        output = [[None] * width for _ in range(height)]
        for cell in self.cells:
            output[cell['row']][cell['column']] = cell['text']
        return output


def parse_mineru_page(document, page, mapping, folder, run_id):
    started = time.monotonic()
    python = RUNTIME / 'parsers/mineru/.venv/Scripts/python.exe'
    if not python.is_file():
        raise ValueError('独立 MinerU 环境尚未准备，改用自动或本地OCR。')
    number = mapping['pdf_page']
    raw_path = folder / 'runs' / run_id / 'mineru' / f'{number:04}.json'
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
               MINERU_HOME=str(RUNTIME / 'parsers/mineru/home'), MINERU_MODEL_SOURCE='modelscope',
               MINERU_TABLE_DEVICE='cpu', HF_HUB_OFFLINE='1')
    # Local Basic has no LLM stage. Remove optional credentials inherited from another app.
    for name in list(env):
        if name.upper().endswith(('API_KEY', 'API_BASE', 'API_BASE_URL')) or name.upper() in ('MINERU_API_URL', 'MINERU_API_KEY'):
            env.pop(name)
    command = [str(python), '-B', str(SOURCE / 'mineru_bridge.py'), '--input', str(folder / 'original.pdf'),
               '--page', str(number), '--output', str(raw_path)]
    with (raw_path.parent / f'{number:04}.log').open('wb') as log:
        result = subprocess.run(command, cwd=SOURCE, env=env, stdout=log, stderr=log, timeout=600,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if result.returncode or not raw_path.is_file():
        raise ValueError('MinerU 本地解析失败，原始日志已保留。')
    raw = json.loads(raw_path.read_text(encoding='utf-8'))
    if not str(raw.get('version', '')).startswith('4.') or not isinstance(raw.get('content_list'), list):
        raise ValueError('MinerU 版本或内容结构不符合当前适配合同。')
    blocks, lines = [], []
    canonical_pages = raw['middle_json'].get('pages', [])
    if len(canonical_pages) != 1 or canonical_pages[0].get('page_idx') != number - 1:
        raise ValueError('MinerU 中间结构缺少正确的原始页面索引。')
    canonical_tables = [b for b in canonical_pages[0].get('blocks', []) if b.get('type') == 'table']
    table_index = 0
    metadata = {'engine': 'MinerU', 'version': raw['version'], 'tier': 'basic', 'cloud_calls': 0,
                'runtime': 'ISOLATED_LOCAL_ONNX'}
    for item in raw['content_list']:
        if item.get('page_idx', number - 1) != number - 1:
            raise ValueError('MinerU 原文页索引不一致，拒绝错误页码映射。')
        if not isinstance(item.get('bbox'), list) or len(item['bbox']) != 4:
            raise ValueError('MinerU 内容缺少可追溯的页面坐标。')
        # Official Content List V1 uses a 0..1000 normalized page bbox.
        x0, y0, x1, y1 = item['bbox']
        bbox = [x0 / 1000 * page.rect.width, y0 / 1000 * page.rect.height,
                x1 / 1000 * page.rect.width, y1 / 1000 * page.rect.height]
        kind = item.get('type', 'text')
        table_html = item.get('table_body', '') if kind == 'table' else None
        if kind == 'table':
            table = TableText()
            table.feed(table_html or '')
            text = '\n'.join('\t'.join(row) for row in table.rows)
            block = {'type': 'TABLE', 'raw_text': text, 'bbox': bbox, 'table_html': table_html,
                     'table_grid': table.grid(), 'table_cells': table.cells,
                     'table_captions': item.get('table_caption', []),
                     'table_footnotes': item.get('table_footnote', []),
                     'issues': ['TABLE_CELLS_REQUIRE_SOURCE_CHECK']}
            canonical = canonical_tables[table_index] if table_index < len(canonical_tables) else None
            table_index += 1
            # The canonical 4.x model carries precise caption/note regions (0..1).
            for label, field in [('CAPTION', 'table_caption'), ('NOTE', 'table_footnote')]:
                canonical_parts = [b for b in canonical.get('content', []) if b.get('type') == field] if canonical else []
                for part_index, entry in enumerate(item.get(field, [])):
                    part = canonical_parts[part_index] if part_index < len(canonical_parts) else None
                    location = part.get('bbox') if part else None
                    if not location or len(location) != 4:
                        raise ValueError('MinerU 附注或标题缺少精确原页定位。')
                    part_box = [location[0] * page.rect.width, location[1] * page.rect.height,
                                location[2] * page.rect.width, location[3] * page.rect.height]
                    blocks.append({'type': label, 'raw_text': str(entry), 'bbox': part_box,
                                   'table_html': None, 'issues': [], 'mineru_parent_table_index': table_index - 1})
        else:
            text = item.get('text', '')
            if kind == 'image':
                text = '\n'.join(item.get('image_caption', []) + item.get('image_footnote', []))
            block = {'type': {'text': 'TEXT', 'equation': 'EQUATION', 'image': 'IMAGE',
                             'header': 'HEADER', 'footer': 'FOOTER', 'page_number': 'PAGE_NUMBER'}.get(kind, 'TEXT'),
                     'raw_text': str(text), 'bbox': bbox, 'table_html': None, 'issues': []}
        blocks.append(block)
        lines.append({'text': text, 'bbox': bbox, 'confidence': None})
    blocks.sort(key=lambda b: (b['bbox'][1], b['bbox'][0]))
    raw['native_probe'] = text_probe('\n'.join(row['text'] for row in native_lines(page)))
    issues = [{'code': 'OCR_SEMANTICS_UNVERIFIED', 'message': 'MinerU本地解析结果，需对照原页核查数字、条件及附注。'}]
    return finalize_page(document, page, mapping, folder, run_id, lines=lines, metadata=metadata,
                         raw=raw, issues=issues, started=started, blocks=blocks)
