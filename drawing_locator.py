"""Read-only links from frozen report items to their original CAD objects."""
from functools import lru_cache
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import math
import re

import ezdxf
from ezdxf.math import Vec3
from cad_geometry import load, walk, primitives, text_record, TEXT, GEOMETRY
from cad_store import STORE
from retrieval_common import atomic_json, fingerprint
from runtime_paths import RUNTIME

VERSION = 'drawing-location-3'


def bounds(points):
    return [min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points)]


def source_path(source):
    return [part for part in source['entity_path'] if not part.startswith('DXF:')]


def rectangular_frames(lines):
    """Use closed CAD rectangles for context, without assuming drawing layer names."""
    groups = defaultdict(list)
    for line in lines:
        groups[tuple(line['path'][:-1])].append(line)
    result = []
    for group in groups.values():
        if len(group) != 4 or any(len(line['points']) != 2 for line in group):
            continue
        points = [p for line in group for p in line['points']]
        extent = bounds(points)
        width, height = extent[2]-extent[0], extent[3]-extent[1]
        tolerance = max(width, height) * 1e-6
        if min(width, height) <= tolerance:
            continue
        if any(abs(line['points'][0][0]-line['points'][1][0]) > tolerance and
               abs(line['points'][0][1]-line['points'][1][1]) > tolerance for line in group):
            continue
        corners = {(round((x-extent[0])/width), round((y-extent[1])/height)) for x, y in points}
        if len(corners) == 4 and all(sum(math.dist(p,q) < tolerance for q in points) == 2 for p in points):
            result.append(extent)
    return result


def drawing_for(source, store=STORE):
    if source.get('kind') != 'CAD' or not source.get('sha256'):
        raise ValueError('此参数来自表格或手工数据，没有 CAD 原图坐标。')
    expected = [part[4:] for part in source['entity_path'] if part.startswith('DXF:')]
    with store.connect() as db:
        query = "SELECT id FROM drawings WHERE source_sha256=? AND status='READY'"
        args = [source['sha256']]
        if expected:
            query += ' AND dxf_sha256=?'
            args.append(expected[0])
        row = db.execute(query + ' ORDER BY rowid DESC LIMIT 1', args).fetchone()
    if row is None:
        raise ValueError('本机未找到这份报告对应的原始图纸。请导入同一文件后再查看。')
    record = store.get(row['id'])
    try:
        path = store.dxf(record['id'])
    except OSError as error:
        raise ValueError('原图文件在本机不可用，请重新导入同一文件。') from error
    if expected and expected != [record['dxf_sha256']]:
        raise ValueError('本机图纸的转换版本与报告不同，无法按原对象路径定位。')
    return record, path


@lru_cache(maxsize=4)
def object_layers(path, dxf_sha):
    return {tuple(item['path']): item['layer'] for item in walk(load(path))}


@lru_cache(maxsize=4)
def scene_data(path, dxf_sha, focus_layer):
    """Cache only source drawing geometry; values and conclusions stay in reports."""
    key = fingerprint([VERSION, dxf_sha, focus_layer])
    cache = RUNTIME / 'drawing-previews' / (key + '.json')
    if cache.exists():
        import json
        saved = json.loads(cache.read_text(encoding='utf-8'))
        if saved.get('sha256') == fingerprint(saved.get('scene')):
            return saved['scene']
    if sha256(Path(path).read_bytes()).hexdigest() != dxf_sha:
        raise ValueError('图纸内容发生变化，请重新读取。')
    lines, texts = [], []
    for item in walk(load(path)):
        if not item['visible'] or item['blocked_reason']:
            continue
        entity = item['entity']; kind = entity.dxftype()
        if kind in TEXT:
            try:
                text = text_record(item)
            except (ValueError, AttributeError, ezdxf.DXFError):
                continue
            if not text['text'].strip():
                continue
            x, y = text['insert_wcs'][:2]; h = text['height_raw']
            rotation = float(entity.get_rotation() if kind == 'MTEXT' else entity.dxf.get('rotation', 0))
            direction = item['matrix'].transform_direction(Vec3(math.cos(math.radians(rotation)), math.sin(math.radians(rotation)), 0))
            angle = -math.degrees(math.atan2(direction.y, direction.x))
            # Render the original text at its own anchor, including rotated station labels.
            anchor, baseline = 'start', 'auto'
            if kind == 'MTEXT':
                attachment = int(entity.dxf.get('attachment_point', 1)) - 1
                anchor = ['start', 'middle', 'end'][attachment % 3]
                baseline = ['hanging', 'central', 'auto'][attachment // 3]
            elif kind in ('TEXT', 'ATTRIB'):
                alignment, point, _ = entity.get_placement()
                position = item['matrix'].transform(entity.ocs().to_wcs(point))
                x, y = position.x, position.y
                anchor = {1: 'middle', 2: 'end'}.get(int(entity.dxf.get('halign', 0)), 'start')
                baseline = {1: 'text-after-edge', 2: 'central', 3: 'hanging'}.get(int(entity.dxf.get('valign', 0)), 'auto')
            width = max(2, max(map(len, text['text'].splitlines() or ['']))) * h * .65
            height = h * max(1, len(text['text'].splitlines())) * 1.3
            left = {'start': 0, 'middle': -width/2, 'end': -width}[anchor]
            top = {'hanging': 0, 'central': -height/2}.get(baseline, -height)
            radians = math.radians(angle)
            corners = [[x+dx*math.cos(radians)-dy*math.sin(radians), -y+dx*math.sin(radians)+dy*math.cos(radians)]
                       for dx, dy in [(left, top), (left+width, top), (left+width, top+height), (left, top+height)]]
            texts.append({'path': item['path'], 'text': text['text'], 'x': x, 'y': -y,
                          'height': h, 'rotation': angle, 'anchor': anchor, 'baseline': baseline,
                          'color': item['color_hex'], 'layer': item['layer'], 'bounds': bounds(corners)})
        elif kind in GEOMETRY and (focus_layer is None or item['layer'] == focus_layer):
            try:
                for index, segment in primitives(entity, item['matrix']):
                    points = [[x, -y] for x, y in segment['preview_points']]
                    lines.append({'path': item['path'] + ['segment:'+str(index)], 'points': points,
                                  'color': item['color_hex'], 'layer': item['layer'], 'bounds': bounds(points)})
            except (ValueError, AttributeError, ZeroDivisionError, ezdxf.DXFError):
                continue
    if focus_layer and lines:
        extent = bounds([p for line in lines for p in [line['bounds'][:2], line['bounds'][2:]]])
        pad = max(extent[2]-extent[0], extent[3]-extent[1])*.03
        texts = [t for t in texts if extent[0]-pad <= t['x'] <= extent[2]+pad and extent[1]-pad <= t['y'] <= extent[3]+pad
                 and re.search(r'(?:[A-Z]*K\d+\+|[A-Z]{2}\s*\d+\+|^\s*(?:ZH|HY|YH|HZ)\s*$)', t['text'], re.I)]
    if not lines and not texts:
        raise ValueError('未找到可显示的图线或文字。')
    if len(lines) > 100000:
        raise ValueError('图纸对象较多，请按图幅拆分后定位。')
    extent = bounds([p for feature in lines+texts for p in [feature['bounds'][:2], feature['bounds'][2:]]])
    scene = {'key': key, 'version': VERSION, 'lines': lines, 'texts': texts, 'bounds': extent, 'frames': rectangular_frames(lines),
             'context': '原图路线图层与桩号' if focus_layer else '原图图线与标注'}
    atomic_json(cache, {'scene': scene, 'sha256': fingerprint(scene)})
    return scene


def locate(report, item_id, store=STORE):
    row = next((r for r in report['results'] if r['id'] == item_id), None)
    if row is None:
        raise ValueError('所选参数不属于这份报告。')
    source = row.get('design_source', {})
    record, path = drawing_for(source, store)
    target_path = source_path(source)
    try:
        inv = store.inventory(record['id'])
    except OSError as error:
        raise ValueError('原图读取记录在本机不可用，请重新读取同一图纸。') from error
    text = next((t for t in inv['texts'] if t['source_path'] == target_path), None)
    layer = None
    line_path = None
    if text is None:
        line_path = target_path
    elif row['metric'] == 'horizontal_curve_length' and item_id.endswith('.length'):
        # The length points to its ZH annotation. Draw it with the paired route layer.
        radius_source = next((r['design_source'] for r in report['results'] if
                              r['id'] == item_id.removesuffix('.length') and r['metric'] == 'horizontal_radius'
                              and (r.get('design_source') or {}).get('sha256') == source['sha256']), None)
        if radius_source:
            line_path = source_path(radius_source)
    if line_path:
        object_path = [part for part in line_path if not part.startswith('segment:')]
        layer = object_layers(str(path), record['dxf_sha256']).get(tuple(object_path))
        if layer is None and text is None:
            raise ValueError('原图中未找到报告保存的对象路径。')
    scene = scene_data(str(path), record['dxf_sha256'], layer)
    features = scene['texts'] if text is not None else scene['lines']
    matched = [feature for feature in features if feature['path'] == target_path or
               (not any(p.startswith('segment:') for p in target_path) and feature['path'][:-1] == target_path)]
    if not matched:
        raise ValueError('已找到来源记录，但该对象尚不能绘制。')
    extent = bounds([p for feature in matched for p in [feature['bounds'][:2], feature['bounds'][2:]]])
    frames = [frame for frame in scene['frames'] if frame[0] <= extent[0] and frame[1] <= extent[1]
              and frame[2] >= extent[2] and frame[3] >= extent[3]
              and frame[2]-frame[0] > (extent[2]-extent[0])*2 and frame[3]-frame[1] > (extent[3]-extent[1])*8]
    context_bounds = min(frames, key=lambda f:(f[2]-f[0])*(f[3]-f[1])) if frames else None
    annotation = text['text'] if text else ''
    derivation = ''
    if text and row['metric'] == 'vertical_curve_length':
        from cad_semantics import clean, NUM
        tangent = re.search(r'(?:T|切线长)[=:\-]('+NUM+r')', clean(annotation), re.I)
        if tangent:
            derivation = '长度由标注中的 T 计算：L = 2T；换算后为 ' + str(row['input_value']) + ' ' + row['input_unit'] + '。'
    target = {'item_id': item_id, 'title': row['title'], 'value': row['input_value'], 'unit': row['input_unit'],
              'filename': record['filename'], 'drawing_id': record['id'], 'source_sha256': source['sha256'],
              'kind': 'ANNOTATION' if text else 'GEOMETRY', 'layer': text['layer'] if text else layer,
              'paths': [feature['path'] for feature in matched], 'bounds': extent, 'context_bounds': context_bounds,
              'annotation': annotation, 'derivation': derivation, 'scene_key': scene['key'],
              'location_note': '黄色框标出该参数的原始标注；周围保留原图图线。' if text else '黄色高亮的是本次读取半径的原始圆弧。'}
    return scene, target
