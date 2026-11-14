"""Inspect top-level DXF entities; no normative interpretation or modification."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import math
from pathlib import Path

import ezdxf

MAX_ENTITIES = 50_000
UNITS = {1: ('英寸', 'in', 0.0254), 2: ('英尺', 'ft', 0.3048),
         4: ('毫米', 'mm', 0.001), 5: ('厘米', 'cm', 0.01), 6: ('米', 'm', 1.0)}
SUPPORTED = {'ARC', 'LINE', 'TEXT', 'MTEXT'}


class DrawingError(ValueError):
    pass


def number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('非有限数值')
    return result


def point(value):
    return [number(v) for v in value]


def read_drawing(path: Path, filename: str) -> dict:
    try:
        document = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError, UnicodeError, ValueError, IndexError) as error:
        raise DrawingError('无法读取这份 DXF。请在 CAD 中另存为 DXF 后重试。') from error
    try:
        unit_code = int(document.header.get('$INSUNITS', 0))
    except (TypeError, ValueError):
        unit_code = 0
    unit_name, symbol, factor = UNITS.get(unit_code,
        ('未声明单位' if unit_code == 0 else '暂不支持的单位', '', None))
    entities = []
    counts = Counter()
    unsupported = Counter()
    for index, entity in enumerate(document.modelspace()):
        if index >= MAX_ENTITIES:
            raise DrawingError('模型空间对象超过 50,000 个，请先导出需要检查的局部图纸。')
        kind = entity.dxftype()
        counts[kind] += 1
        item = {'handle': str(entity.dxf.get('handle', '')),
                'type': kind, 'layer': str(entity.dxf.get('layer', '0')),
                'raw': {}, 'normalized_m': {}, 'preview': None,
                'extraction_state': 'READ', 'issues': [],
                'road_role': 'UNCONFIRMED', 'unit_confirmed': False}
        if kind not in SUPPORTED:
            unsupported[kind] += 1
            item['issues'].append('此对象类型暂未解析；保留编号和图层供核对。')
        else:
            try:
                if kind == 'ARC':
                    center = point(entity.dxf.center)
                    radius = number(entity.dxf.radius)
                    start = number(entity.dxf.start_angle)
                    end = number(entity.dxf.end_angle)
                    extrusion = point(entity.dxf.extrusion)
                    if radius <= 0:
                        raise ValueError('半径必须大于零')
                    item['raw'] = {'radius': radius, 'center_ocs': center,
                                   'start_angle_deg': start, 'end_angle_deg': end,
                                   'extrusion': extrusion}
                    standard_plane = all(abs(a-b) < 1e-9 for a,b in zip(extrusion, [0,0,1]))
                    planar = abs(center[2]) < 1e-9
                    span = (end-start) % 360
                    if not standard_plane or not planar:
                        item['issues'].append('圆弧具有非默认 OCS 或三维位置；本版保留原始属性，暂不换算或投影。')
                    elif span < 1e-9:
                        item['issues'].append('圆弧起止角相同，需要核对其几何含义。')
                    else:
                        if factor is not None:
                            item['normalized_m'] = {'radius': number(radius * factor),
                                'center': [number(v * factor) for v in center]}
                        points = [[number(center[0]+radius*math.cos(math.radians(start+span*i/64))),
                                   number(center[1]+radius*math.sin(math.radians(start+span*i/64)))]
                                  for i in range(65)]
                        item['preview'] = {'points': points}
                elif kind == 'LINE':
                    a, b = point(entity.dxf.start), point(entity.dxf.end)
                    length = number(math.dist(a,b))
                    item['raw'] = {'start_wcs': a, 'end_wcs': b, 'length': length}
                    if abs(a[2]) < 1e-9 and abs(b[2]) < 1e-9:
                        item['preview'] = {'points': [a[:2], b[:2]]}
                        if factor is not None:
                            item['normalized_m'] = {'length': number(length * factor)}
                    else:
                        item['issues'].append('三维线段暂不投影到平面预览。')
                else:
                    text = entity.plain_text()
                    insertion = point(entity.dxf.insert)
                    item['raw'] = {'text': text[:2000], 'insert': insertion}
                    item['issues'].append('文字仅作属性展示，不自动当作半径、单位或设计条件。')
                    if len(text) > 2000:
                        item['issues'].append('文字超过 2,000 字符，显示内容已截断。')
            except (ValueError, TypeError, AttributeError, OverflowError, ezdxf.DXFError):
                item.update(raw={}, normalized_m={}, preview=None)
                item['issues'].append('对象属性缺失、无效或含非有限数值，未用于换算。')
            if factor is None and kind in ('ARC', 'LINE'):
                item['issues'].append('无法确定米制换算，请先核实图纸单位。')
        if item['issues']:
            item['extraction_state'] = 'NEEDS_REVIEW'
        entities.append(item)
    return {'schema_version': 1, 'stage': 'CAD_ATTRIBUTE_INSPECTION',
        'source': {'filename': filename, 'sha256': sha256(path.read_bytes()).hexdigest(),
                   'bytes': path.stat().st_size, 'dxf_version': document.dxfversion,
                   'space': 'MODELSPACE',
                   'read_at': datetime.now().astimezone().isoformat(timespec='seconds')},
        'units': {'insunits': unit_code, 'name': unit_name, 'symbol': symbol,
                  'meters_per_drawing_unit': factor, 'confirmed_by_user': False,
                  'basis': '$INSUNITS 文件声明；尚未由使用者确认'},
        'summary': {'total': len(entities), 'types': dict(counts),
                    'unsupported_types': dict(unsupported),
                    'arcs': counts.get('ARC', 0),
                    'review_needed': sum(e['extraction_state']=='NEEDS_REVIEW' for e in entities)},
        'entities': entities,
        'notes': ['当前只读取模型空间顶层对象，块内对象和多段线暂未展开。',
                  '预览为支持对象的示意图，不替代 CAD 原图。',
                  '长度换算依据文件声明；尚未判断哪个对象是道路中心线。',
                  '当前阶段没有接入规范规则，不给出合规结论。']}
