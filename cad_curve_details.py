"""Read labelled ZH/HY/YH/HZ chains and bind them to a selected CAD arc.

Association uses text geometry and independent along-route distances; ambiguous
labels or station breaks produce no automatic composition.
"""
import math
import re
from collections import defaultdict

STATION = re.compile(r'\s*([A-Za-z]?K)(\d+)\+(\d+(?:\.\d+)?)\s*', re.I)


def compositions(route, inventory, units, endpoint_evidence, geometry_segments=None):
    result = {'curves': [], 'issues': [], 'method': 'LABELLED_STATIONS_AND_SELECTED_ARC', 'cloud_calls': 0}
    factor = units.get('factor_to_m')
    ends = endpoint_evidence.get('endpoint_matches', [])
    if factor is None or len(ends) != 2 or not all(ends) or endpoint_evidence.get('issues'):
        result['issues'].append('完整曲线读取需要明确长度单位、两端桩号及无断链的路线。')
        return result
    if ends[0]['prefix'] != ends[1]['prefix'] or abs(route['length_raw']*factor - abs(ends[1]['station_m']-ends[0]['station_m'])) > .03:
        result['issues'].append('路线长度与端点桩号未对应，不自动关联三段曲线。')
        return result
    start = ends[0 if route['start_choice'] == 'A' else 1]['station_m']
    finish = ends[1 if route['start_choice'] == 'A' else 0]['station_m']
    direction = 1 if finish > start else -1
    texts = [t for t in inventory['texts'] if t.get('visible', True) and not t.get('text_truncated')]
    stations = []
    for text in texts:
        match = STATION.fullmatch(text['text'])
        if match and match[1].upper() == ends[0]['prefix']:
            stations.append((int(match[2])*1000+float(match[3]), text))
    anchors = []
    for label in texts:
        kind = label['text'].strip().upper()
        if kind not in ('ZH', 'HY', 'YH', 'HZ'):
            continue
        height = max(label.get('height_raw', 0), 1e-9)
        nearby = sorted([(math.dist(label['insert_wcs'][:2], t['insert_wcs'][:2]), n, t) for n, t in stations
                         if math.dist(label['insert_wcs'][:2], t['insert_wcs'][:2]) <= 4*height], key=lambda x:x[0])
        if not nearby or len(nearby) > 1 and nearby[1][0] - nearby[0][0] < .5*height:
            result['issues'].append(kind + '附近的桩号缺失或不唯一。')
            continue
        _, value, text = nearby[0]
        anchors.append({'kind': kind, 'station_m': value, 'label': label, 'station': text})
    groups = defaultdict(list)
    for anchor in anchors:
        groups[anchor['station_m']].append(anchor)
    anchors = [v[0] for v in groups.values() if len(v) == 1]
    anchors.sort(key=lambda x:x['station_m'])
    used = set()
    for i in range(len(anchors)-3):
        chain = anchors[i:i+4]
        if [a['kind'] for a in chain] != ['ZH', 'HY', 'YH', 'HZ']:
            continue
        zh, hy, yh, hz = (a['station_m'] for a in chain)
        if not min(start, finish) <= zh < hy < yh < hz <= max(start, finish):
            continue
        matches = []
        for curve in route['curves']:
            a = start + direction * curve['distance_start_raw'] * factor
            b = start + direction * curve['distance_end_raw'] * factor
            if abs(min(a,b)-hy) <= .03 and abs(max(a,b)-yh) <= .03:
                matches.append(curve)
        if len(matches) != 1 or matches[0]['segment_id'] in used:
            result['issues'].append(f'桩号{zh}～{hz}的圆曲线未唯一对应所选几何。')
            continue
        curve = matches[0]; used.add(curve['segment_id'])
        left, middle, right = (round(hy-zh, 6), round(yh-hy, 6), round(hz-yh, 6))
        refs = [t for a in chain for t in (a['label'], a['station'])]
        result['curves'].append({'segment_id':curve['segment_id'], 'length_m':round(hz-zh, 6),
            'spiral_in_m':left, 'circular_length_m':middle, 'spiral_out_m':right,
            'circular_radius_m':curve['radius_raw']*factor,
            'stations_m':{'ZH':zh,'HY':hy,'YH':yh,'HZ':hz},
            'evidence':[{'text':t['text'],'source_path':t['source_path']} for t in refs]})
    if geometry_segments is not None:
        _adjacent_straights(result, route, geometry_segments, factor, start, direction)
    return result


def _adjacent_straights(result, route, geometry_segments, factor, start, direction):
    """Bind each station gap to actual collinear LINE geometry, never a chord."""
    geometry = {s['segment_id']: s for s in geometry_segments}
    curves = {c['segment_id']: c for c in route['curves']}
    station_segments = []
    for row in route['ordered_segments']:
        a = start + direction * row['distance_start_raw'] * factor
        b = start + direction * row['distance_end_raw'] * factor
        station_segments.append((min(a, b), max(a, b), row))
    station_segments.sort(key=lambda row: row[0])
    selected_range = sorted([start, start + direction * route['length_raw'] * factor])
    for part in result['curves']:
        tangents = []
        for key, edge in (('ZH', 1), ('HZ', 0)):
            station = part['stations_m'][key]
            candidates = [row[2] for row in station_segments
                          if abs(row[edge]-station) <= .03 and row[1]-row[0] > .5 and row[2]['type']=='LINE']
            if len(candidates) == 1:
                tangents.append(candidates[0])
        if len(tangents) == 2:
            vectors = [(row['end_raw'][0]-row['start_raw'][0], row['end_raw'][1]-row['start_raw'][1])
                       for row in tangents]
            (ax, ay), (bx, by) = vectors
            angle = math.degrees(math.atan2(abs(ax*by-ay*bx), ax*bx+ay*by))
            if abs(angle-7) > .01:
                part['deflection_angle_deg'] = angle
                part['deflection_evidence'] = [row['source_path'] for row in tangents]
        # Absence is established against every selected ARC, not only the
        # groups whose ZH/HY/YH/HZ labels happened to be recognized.
        following = [curve for curve in route['curves'] if curve['segment_id'] != part['segment_id']
                     and max(start + direction * curve['distance_start_raw'] * factor,
                             start + direction * curve['distance_end_raw'] * factor) > part['stations_m']['YH'] + .03]
        if route.get('connected_open_chain') and not following:
            part['has_next_curve'] = False
            part['adjacent_scope'] = {'scope':'SELECTED_ROUTE_ONLY','station_direction':'INCREASING',
                                     'selected_station_range_m':selected_range,
                                     'checked_curve_segment_ids':[curve['segment_id'] for curve in route['curves']]}
    # Compositions use increasing engineering station regardless of display direction.
    for left, right in zip(result['curves'], result['curves'][1:]):
        lower, upper = left['stations_m']['HZ'], right['stations_m']['ZH']
        if upper - lower <= .06:
            continue
        middle = [(a, b, row) for a, b, row in station_segments if b > lower + .03 and a < upper - .03]
        if not middle or any(row['type'] != 'LINE' for _, _, row in middle):
            continue
        if abs(middle[0][0] - lower) > .03 or abs(middle[-1][1] - upper) > .03:
            continue
        if any(abs(before[1] - after[0]) > .001 for before, after in zip(middle, middle[1:])):
            continue
        points = []
        for _, _, row in middle:
            endpoints = [row['start_raw'], row['end_raw']]
            if direction < 0:
                endpoints.reverse()
            points.extend([[p[0] * factor, p[1] * factor] for p in endpoints])
        origin, finish = points[0], points[-1]
        dx, dy = finish[0] - origin[0], finish[1] - origin[1]
        chord = math.hypot(dx, dy)
        geometric_length = math.fsum(row['length_raw'] * factor for _, _, row in middle)
        if not chord or abs(geometric_length - chord) > .001:
            continue
        # One millimetre is an extraction tolerance, not a normative allowance.
        if any(abs((p[0]-origin[0])*dy - (p[1]-origin[1])*dx) / chord > .001 for p in points):
            continue
        if abs(geometric_length - (upper - lower)) > .03:
            continue
        turns = []
        for part in (left, right):
            curve = curves.get(part['segment_id']); segment = geometry.get(part['segment_id'], {})
            sweep = segment.get('sweep_xy_rad')
            if curve is None or sweep is None or not math.isfinite(sweep) or abs(sweep) < 1e-12:
                break
            turns.append(sweep * (1 if curve['forward'] else -1) * direction)
        if len(turns) != 2:
            continue
        left['next_straight_length_m'] = round(upper - lower, 6)
        left['adjacent_turn'] = 'SAME' if turns[0] * turns[1] > 0 else 'OPPOSITE'
        left['has_next_curve'] = True
        left['adjacent_evidence'] = {
            'next_curve_segment_id': right['segment_id'],
            'start_station_m': lower, 'end_station_m': upper,
            'geometry_length_m': geometric_length, 'signed_sweeps_increasing_station': turns,
            'straight_segments': [{'segment_id': row['segment_id'], 'source_path': row['source_path']}
                                  for _, _, row in middle],
            'station_evidence': [left['evidence'][-2:], right['evidence'][:2]],
            'method': 'HZ_TO_NEXT_ZH_WITH_COLLINEAR_LINES_AND_SIGNED_ARCS',
            'station_match_tolerance_m': .03, 'collinear_tolerance_m': .001,
        }
