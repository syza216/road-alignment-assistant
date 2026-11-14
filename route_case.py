"""Read a configured local alignment case. Evidence inference is not approval."""
from collections import Counter
from hashlib import sha256
import math
from pathlib import Path
import re

import ezdxf


def build_route_case(path: Path, layer: str) -> dict:
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    texts = [{'handle': e.dxf.handle, 'layer': e.dxf.layer,
              'text': e.plain_text(), 'point': list(e.dxf.insert)[:2]}
             for e in model if e.dxftype() in ('TEXT', 'MTEXT')]
    segments, problems = [], []
    for e in model:
        if e.dxf.layer != layer:
            continue
        kind = e.dxftype()
        if kind not in ('ARC', 'LWPOLYLINE'):
            problems.append('路线图层含未支持对象 ' + kind)
            continue
        if list(e.dxf.extrusion) != [0, 0, 1]:
            problems.append('非默认 OCS：' + e.dxf.handle)
            continue
        if kind == 'ARC':
            if abs(e.dxf.center.z) > 1e-9 or e.dxf.radius <= 0:
                problems.append('非平面或无效圆弧：' + e.dxf.handle)
                continue
            span = (e.dxf.end_angle-e.dxf.start_angle) % 360
            if span < 1e-9:
                problems.append('零角度圆弧：' + e.dxf.handle)
                continue
            points = [[e.dxf.center.x + e.dxf.radius * math.cos(math.radians(e.dxf.start_angle+span*i/64)),
                       e.dxf.center.y + e.dxf.radius * math.sin(math.radians(e.dxf.start_angle+span*i/64))]
                      for i in range(65)]
            length = e.dxf.radius * math.radians(span)
        else:
            vertices = list(e.get_points('xyb'))
            if (len(vertices) < 2 or e.closed or abs(e.dxf.elevation) > 1e-9
                    or any(abs(p[2]) > 1e-12 for p in vertices)):
                problems.append('闭合、三维或含 bulge 的多段线：' + e.dxf.handle)
                continue
            points = [list(p[:2]) for p in vertices]
            length = sum(math.dist(a,b) for a,b in zip(points,points[1:]))
        if not math.isfinite(length) or not all(math.isfinite(v) for p in points for v in p):
            problems.append('非有限坐标：' + e.dxf.handle)
            continue
        segments.append({'handle': e.dxf.handle, 'type': kind, 'layer': layer,
                         'length_raw': length, 'points': points,
                         **({'radius_raw': float(e.dxf.radius)} if kind == 'ARC' else {})})
    nodes, links = [], []
    for index, segment in enumerate(segments):
        pair = []
        for p in (segment['points'][0], segment['points'][-1]):
            node = next((i for i,q in enumerate(nodes) if math.dist(p,q) < 1e-5), None)
            if node is None:
                node = len(nodes); nodes.append(p); links.append([])
            links[node].append(index); pair.append(node)
        segment['_nodes'] = pair
    ends = [i for i,l in enumerate(links) if len(l) == 1]
    chain_ok = bool(segments) and not problems and len(ends) == 2 and all(len(l) in (1,2) for l in links)
    # This manifest selects an already examined route layer; station labels are
    # evidence, not a universal layer-name heuristic for arbitrary CAD files.
    station_labels = []
    for text in texts:
        m = re.fullmatch(r'K(\d+)\+(\d+(?:\.\d+)?)', text['text'].strip(), re.I)
        if m:
            station_labels.append({**text, 'station_m': int(m[1])*1000+float(m[2])})
    ordered = []
    if chain_ok and station_labels:
        start_label = min(station_labels, key=lambda t:t['station_m'])
        node = min(ends, key=lambda i:math.dist(nodes[i],start_label['point']))
        used = set()
        while len(used) < len(segments):
            available = [i for i in links[node] if i not in used]
            if len(available) != 1:
                break
            index = available[0]; used.add(index)
            segment = segments[index]
            forward = segment['_nodes'][0] == node
            ordered.append({**segment, 'points': segment['points'] if forward else segment['points'][::-1]})
            node = segment['_nodes'][1 if forward else 0]
        chain_ok = len(used) == len(segments)
    else:
        chain_ok = False
    length = sum(s['length_raw'] for s in segments)
    label_start = min(station_labels, key=lambda t:t['station_m']) if station_labels else None
    label_end = max(station_labels, key=lambda t:t['station_m']) if station_labels else None
    station_length = label_end['station_m']-label_start['station_m'] if station_labels else None
    delta = length-station_length if station_length is not None else None
    unit_code = int(doc.header.get('$INSUNITS',0))
    meter_consistent = chain_ok and not problems and station_length > 0 and abs(delta) < 0.01 and unit_code in (0,6)
    curves, distance = [], 0.0
    for segment in ordered:
        segment.pop('_nodes', None)
        if segment['type'] == 'ARC':
            curves.append({'curve_id': 'JD'+str(len(curves)+1),
                           'handle': segment['handle'], 'layer': layer,
                           'radius_raw': segment['radius_raw'],
                           'radius_m_inferred': segment['radius_raw'] if meter_consistent else None,
                           'arc_length_raw': segment['length_raw'],
                           'route_distance_start_raw': distance,
                           'route_distance_end_raw': distance+segment['length_raw']})
        distance += segment['length_raw']
    if not chain_ok:
        ordered = [{k:v for k,v in s.items() if k != '_nodes'} for s in segments]
        problems.append('路线未形成一条连通且无分叉的开链，无法排列曲线顺序。')
    return {'case_id': 'liu-qili-plan', 'title': '本地道路平面图',
            'source': {'filename':path.name, 'sha256':sha256(path.read_bytes()).hexdigest()},
            'route_layer': layer, 'route_types':dict(Counter(s['type'] for s in segments)),
            'segment_count':len(segments), 'chain_connected':chain_ok,
            'length_raw':length, 'station_start':label_start, 'station_end':label_end,
            'station_length_m':station_length, 'length_difference_if_m':delta,
            'units': {'file_insunits':unit_code,
                      'assessment':'CONSISTENT_WITH_METERS' if meter_consistent else 'UNCONFIRMED',
                      'confirmed_by_user':False,
                      'basis':'连续路线几何总长与起终点工程桩号之差相符（容差 0.01）。' if meter_consistent else '证据不足。'},
            'road_role': {'assessment':'SUPPORTED_BY_ROUTE_EVIDENCE' if chain_ok else 'UNCONFIRMED',
                          'confirmed_by_user':False,
                          'basis':'已选图层的连续路线、QD/JD/ZD、R 与桩号标注；人工用途确认尚未记录。'},
            'design_speed_kmh':None, 'design_speed_source':None,
            'curves':curves, 'route_segments':ordered,
            'label_evidence':[t for t in texts if t['layer'] in ('canshu','要素桩')],
            'issues':problems,
            'limitations':['仅分析本案例已指定图层；不识别任意图纸中心线。',
                           '多段线仅作连续性和长度证据，未判定为满足回旋线要求。',
                           '桩号只用于米制一致性校核，尚未处理断链。',
                           '本图实际设计速度未知；条件演示不表示真实设计条件。']}
