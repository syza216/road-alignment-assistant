"""Executed only by the isolated MinerU 4 environment; local Basic, no cloud LLM."""
from pathlib import Path
import argparse
import json
import os
from importlib.metadata import version


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--page', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    from mineru.parser import parse
    from mineru.render import render, RenderFormat
    result = parse(str(args.input), tier='basic', ocr_mode='ocr', page_range=str(args.page))
    items = render(result.middle_json, RenderFormat.CONTENT_LIST)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'engine': 'MinerU', 'version': version('mineru'),
              'tier': 'basic', 'cloud_calls': 0, 'pdf_page': args.page,
              'content_list': items, 'middle_json': result.to_dict()}, ensure_ascii=False), encoding='utf-8')
