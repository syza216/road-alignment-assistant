"""JSON v1/v2, mapped CSV and existing CAD results -> one design contract."""
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import PurePosixPath
import re

from design_schema import DesignData, FactBasis, METRICS, normalize_design, known
from course_rules import DesignCase

CONDITION_FIELDS = ('design_speed_kmh', 'normal_conditions', 'elevation_m', 'icy_snow_region',
                    'segment_context', 'approved_exception', 'length_unit')
CSV_FIELDS = ('case_id', 'title', 'mode', 'measurement_id', 'metric', 'value', 'unit',
              *CONDITION_FIELDS, 'deflection_angle_deg', 'includes_transitions', 'grade_segment_kind',
              'description', 'source_json', 'unit_basis_json', 'provenance_json', 'detail_settings_json')
REQUIRED_COLUMNS = ('measurement_id', 'metric', 'value', 'unit')
ALIASES = {
    '编号': 'measurement_id', '对象编号': 'measurement_id', '指标': 'metric', '数值': 'value',
    '单位': 'unit', '设计速度': 'design_speed_kmh', '速度': 'design_speed_kmh',
    '项目编号': 'case_id', '名称': 'title', '模式': 'mode', '海拔': 'elevation_m',
    '正常条件': 'normal_conditions', '冰雪地区': 'icy_snow_region', '路段类型': 'segment_context',
    '采用例外': 'approved_exception', '转角': 'deflection_angle_deg', '包含缓和段': 'includes_transitions',
    '长度单位': 'length_unit',
    '坡段类别':'grade_segment_kind',
}
METRIC_ALIASES = {**{title: key for key, title in METRICS.items()},
                  '圆曲线半径': 'horizontal_radius', '平曲线长度': 'horizontal_curve_length',
                  '最大纵坡': 'max_grade', '最小坡长': 'min_grade_length',
                  '凸形竖曲线半径': 'crest_radius', '凹形竖曲线半径': 'sag_radius',
                  '竖曲线长度': 'vertical_curve_length'}


def filename(value):
    return PurePosixPath(str(value).replace('\\', '/')).name[:180] or 'design.json'


def basis(kind, ref):
    return {'kind': kind, 'evidence_ref': ref if kind != 'UNKNOWN' else None}


def adapt_legacy(data, name='design-v1.json', file_sha=None):
    old = DesignCase.model_validate(data).model_dump()
    ref = filename(name)
    conditions = old['conditions'] | {'length_unit': 'UNKNOWN'}
    return {'schema_version': 2, 'case_id': 'legacy-' + (file_sha or sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())[:16],
            'title': old['title'], 'description': old['description'], 'mode': 'SIMULATION',
            'conditions': conditions,
            'provenance': {'conditions.' + k: basis('ASSUMED' if known(v) else 'UNKNOWN', ref + ': conditions.' + k)
                           for k, v in conditions.items()},
            'measurements': [{**m, 'unit_basis': basis('FILE_DECLARED' if m['unit'] != 'UNKNOWN' else 'UNKNOWN', ref + ': ' + m['id']),
                              'source': {'kind': 'JSON', 'file_name': ref, 'sha256': file_sha}}
                             for m in old['measurements']]}


def strict_json(text):
    def duplicate_pairs(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError('JSON字段重复：' + key)
            out[key] = value
        return out
    return json.loads(text.lstrip('\ufeff'), object_pairs_hook=duplicate_pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('不接受' + value)))


def import_json(text, name='design.json'):
    data = strict_json(text)
    if not isinstance(data, dict):
        raise ValueError('JSON根节点必须是对象。')
    version = data.get('schema_version', 1)
    if type(version) is not int:
        raise ValueError('schema_version必须是数字版本。')
    if version == 1:
        data = adapt_legacy(data, name, sha256(text.encode()).hexdigest())
    elif version != 2:
        raise ValueError('仅支持schema_version 1或2。')
    return normalize_design(data)


def csv_rows(text):
    reader = csv.reader(StringIO(text.lstrip('\ufeff'), newline=''), strict=True)
    try:
        headers = [h.strip() for h in next(reader)]
    except StopIteration:
        raise ValueError('CSV文件为空。') from None
    if not headers or len(headers) > 40 or any(not h for h in headers) or len(set(headers)) != len(headers):
        raise ValueError('CSV表头不能为空、不能重复，最多40列。')
    if any(len(h) > 100 for h in headers):
        raise ValueError('CSV表头过长。')
    rows = []
    previous_line = reader.line_num
    for values in reader:
        row_start = previous_line + 1
        previous_line = reader.line_num
        if not any(v.strip() for v in values):
            continue
        if len(values) != len(headers):
            raise ValueError('CSV第' + str(reader.line_num) + '行列数与表头不一致。')
        rows.append((row_start, dict(zip(headers, (v.strip() for v in values)))))
        if len(rows) > 200:
            raise ValueError('一份设计数据最多200项。')
    if not rows:
        raise ValueError('CSV没有测量数据。')
    return headers, rows


def preview_csv(text):
    headers, rows = csv_rows(text)
    candidates = {}
    for header in headers:
        key = header if header in CSV_FIELDS else ALIASES.get(header)
        if key:
            candidates.setdefault(key, []).append(header)
    ambiguous = [k for k, v in candidates.items() if len(v) > 1]
    mapping = {k: v[0] for k, v in candidates.items() if len(v) == 1}
    return {'headers': headers, 'suggested_mapping': mapping, 'ambiguous_fields': ambiguous,
            'required_fields': list(REQUIRED_COLUMNS), 'fields': list(CSV_FIELDS),
            'row_count': len(rows), 'preview': [{'row': n, 'values': row} for n, row in rows[:5]]}


def numeric(text, field, row):
    if text == '' or text.lower() in ('null', 'unknown') or text == '未知':
        return None
    if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', text):
        raise ValueError(f'CSV第{row}行 {field} 不是明确数字；单位请放在unit列。')
    value = float(text)
    if not (-1e8 <= value <= 1e8):
        raise ValueError(f'CSV第{row}行 {field} 超出支持范围。')
    return value


def convert_csv_value(text, field, row):
    if text == '' or text.lower() in ('null', 'unknown') or text == '未知':
        return None
    if field=='grade_segment_kind':
        value={'普通坡段':'ORDINARY','缓和坡段':'RELIEF'}.get(text,text)
        if value not in ('ORDINARY','RELIEF'):raise ValueError(f'CSV第{row}行坡段类别请填ORDINARY、RELIEF或留空。')
        return value
    if field in ('normal_conditions', 'icy_snow_region', 'approved_exception', 'includes_transitions'):
        forms = {'true': True, 'false': False, '1': True, '0': False, '是': True, '否': False}
        if text.lower() not in forms:
            raise ValueError(f'CSV第{row}行 {field} 请填true、false或留空。')
        return forms[text.lower()]
    if field in ('value', 'elevation_m', 'deflection_angle_deg', 'design_speed_kmh'):
        value = numeric(text, field, row)
        if field == 'design_speed_kmh' and value is not None:
            if not value.is_integer():
                raise ValueError(f'CSV第{row}行设计速度必须是整数。')
            return int(value)
        return value
    return text


def import_csv(text, name, mapping, mode):
    headers, rows = csv_rows(text)
    if mode not in ('SIMULATION', 'ACTUAL'):
        raise ValueError('请选择CSV数据模式。')
    if set(mapping) - set(CSV_FIELDS) or any(not isinstance(v, str) or v not in headers for v in mapping.values()):
        raise ValueError('字段映射含未知字段或不存在的列。')
    if len(set(mapping.values())) != len(mapping):
        raise ValueError('同一CSV列不能映射到多个字段。')
    if any(k not in mapping for k in REQUIRED_COLUMNS):
        raise ValueError('必须映射measurement_id、metric、value、unit四列。')
    common, locations, measurements = {}, {}, []
    file_sha = sha256(text.encode()).hexdigest()
    for n, row in rows:
        values = {k: convert_csv_value(row[column], k, n) for k, column in mapping.items()}
        for key in ('case_id', 'title', 'mode', 'description', 'provenance_json', 'detail_settings_json', *CONDITION_FIELDS):
            value = values.get(key)
            if not known(value) or value == '':
                continue
            if key in common and (type(common[key]) != type(value) or common[key] != value):
                raise ValueError(f'CSV第{n}行 {key} 与第{locations[key]}行冲突；请拆分不同设计条件的文件。')
            common[key] = value; locations[key] = n
        metric = values['metric'] or ''
        unit = values['unit'] or 'UNKNOWN'
        source = {'kind': 'CSV', 'file_name': filename(name), 'sha256': file_sha, 'row': n}
        if values.get('grade_segment_kind'):
            source['role_basis']=basis('FILE_DECLARED',f'{filename(name)}:{n}:grade_segment_kind')
        unit_basis = basis('FILE_DECLARED' if unit != 'UNKNOWN' else 'UNKNOWN', f'{filename(name)}:{n}:unit')
        # Optional traceability columns preserve upstream spreadsheet references on CSV round trips.
        # They are still declarations from the input, never an independent verification grant.
        for key, model in (('source_json', None), ('unit_basis_json', FactBasis)):
            if values.get(key):
                try:
                    parsed = strict_json(values[key])
                    if model:
                        unit_basis = model.model_validate(parsed).model_dump()
                    else:
                        from design_schema import MeasurementSource
                        source = MeasurementSource.model_validate(parsed).model_dump()
                except (ValueError, TypeError) as error:
                    raise ValueError(f'CSV第{n}行 {key} 不是有效的来源对象。') from error
        measurements.append({'id': values['measurement_id'], 'metric': METRIC_ALIASES.get(metric, metric),
            'value': values['value'], 'unit': unit,
            'unit_basis': unit_basis, 'source': source,
            'deflection_angle_deg': values.get('deflection_angle_deg'),
            'includes_transitions': values.get('includes_transitions'),
            'grade_segment_kind':values.get('grade_segment_kind')})
    if common.get('mode', mode) != mode:
        raise ValueError('CSV中的mode与所选模式不一致。')
    conditions = {k: common[k] for k in CONDITION_FIELDS if k in common}
    provenance = {'conditions.' + k: basis('ASSUMED' if mode == 'SIMULATION' else 'FILE_DECLARED',
                    f'{filename(name)}:{locations[k]}:{k}') for k in conditions}
    if common.get('provenance_json'):
        try:
            provenance = strict_json(common['provenance_json'])
            if not isinstance(provenance, dict):
                raise ValueError('来源记录必须是对象。')
        except (ValueError, TypeError) as error:
            raise ValueError('CSV provenance_json 不是有效的条件来源对象。') from error
    return normalize_design({'schema_version': 2, 'case_id': common.get('case_id', 'csv-' + file_sha[:16]),
        'title': common.get('title', filename(name)), 'mode': mode, 'conditions': conditions,
        'description': common.get('description', ''),
        'provenance': provenance, 'measurements': measurements,
        'detail_settings': strict_json(common['detail_settings_json']) if common.get('detail_settings_json') else None})


def export_csv(design):
    """Lossless v2 export, including declared source cells and unknown conditions."""
    model = DesignData.model_validate(design)
    data = model.model_dump()
    if model.detail_settings:
        data['detail_settings'] = model.detail_settings.model_dump(exclude_unset=True)
    out = StringIO(newline=''); writer = csv.DictWriter(out, fieldnames=CSV_FIELDS)
    writer.writeheader()
    compact = lambda value: json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    for item in data['measurements']:
        row = {k: data[k] for k in ('case_id', 'title', 'mode', 'description')}
        row.update(data['conditions'])
        row.update(measurement_id=item['id'], metric=item['metric'], value=item['value'], unit=item['unit'],
                   deflection_angle_deg=item['deflection_angle_deg'], includes_transitions=item['includes_transitions'],
                   grade_segment_kind=item.get('grade_segment_kind'),
                   source_json=compact(item['source']), unit_basis_json=compact(item['unit_basis']),
                   provenance_json=compact(data['provenance']),
                   detail_settings_json=compact(data['detail_settings']) if data.get('detail_settings') else '')
        writer.writerow({k: str(v).lower() if isinstance(v, bool) else v for k, v in row.items()})
    return out.getvalue()


def adapt_main_case(case):
    inferred = case['units']['assessment'] == 'CONSISTENT_WITH_METERS'
    source = case['source']; ref = source['filename'] + ': ' + case['units']['basis']
    if not case['curves']:
        raise ValueError('主案例未提取出可追踪的曲线。')
    return normalize_design({'schema_version': 2, 'case_id': case['case_id'], 'title': case['title'],
        'description': '现有CAD读取结果的统一格式适配；实际速度未知，对象用途与单位仍待复核。',
        'mode': 'ACTUAL', 'conditions': {'length_unit': 'm' if inferred else 'UNKNOWN'},
        'provenance': {'conditions.length_unit': basis('INFERRED' if inferred else 'UNKNOWN', ref)},
        'measurements': [{'id': c['curve_id'] + '.radius', 'metric': 'horizontal_radius',
            'value': c['radius_raw'], 'unit': 'm' if inferred else 'UNKNOWN',
            'unit_basis': basis('INFERRED' if inferred else 'UNKNOWN', ref),
            'source': {'kind': 'CAD', 'file_name': source['filename'], 'sha256': source['sha256'],
                       'entity_path': [c['handle']],
                       'role_basis': basis('INFERRED', case['road_role']['basis'])}}
            for c in case['curves']]})


def adapt_drawing(drawing, selected_handles):
    if not selected_handles or len(set(selected_handles)) != len(selected_handles):
        raise ValueError('请明确选择不重复的ARC对象编号。')
    items = {e['handle']: e for e in drawing['entities']}
    unit = {4: 'mm', 6: 'm'}.get(drawing['units']['insunits'], 'UNKNOWN')
    src = drawing['source']; measurements = []
    for handle in selected_handles:
        e = items.get(handle)
        if not e or e['type'] != 'ARC' or 'radius' not in e['raw'] or e.get('preview') is None:
            raise ValueError('选择的对象不是已成功读取的ARC：' + handle)
        measurements.append({'id': 'ARC.' + handle, 'metric': 'horizontal_radius',
            'value': e['raw']['radius'], 'unit': unit,
            'unit_basis': basis('FILE_DECLARED' if unit != 'UNKNOWN' else 'UNKNOWN', src['filename'] + ': $INSUNITS'),
            'source': {'kind': 'CAD', 'file_name': src['filename'], 'sha256': src['sha256'],
                       'entity_path': [handle], 'role_basis': basis('USER_RECORDED', '使用者选择对象用于半径参数读取；未完成工程用途复核。')}})
    return normalize_design({'schema_version': 2, 'case_id': 'cad-' + src['sha256'][:16],
        'title': src['filename'], 'mode': 'ACTUAL', 'conditions': {'length_unit': unit},
        'provenance': {'conditions.length_unit': basis('FILE_DECLARED' if unit != 'UNKNOWN' else 'UNKNOWN', src['filename'] + ': $INSUNITS')},
        'measurements': measurements})


def change_conditions(design, conditions, mode, evidence_note):
    old = normalize_design(design)['design']
    new = {**old, 'mode': mode, 'conditions': conditions}
    for k, v in conditions.items():
        key = 'conditions.' + k
        previous = old['provenance'].get(key, basis('UNKNOWN', None))
        if not known(v):
            new['provenance'][key] = basis('UNKNOWN', None)
        elif old['conditions'].get(k) != v or (mode == 'ACTUAL' and previous['kind'] not in ('FILE_DECLARED', 'USER_RECORDED')):
            new['provenance'][key] = basis('ASSUMED' if mode == 'SIMULATION' else 'USER_RECORDED',
                                          evidence_note.strip() or ('使用者在项目工作台录入，未附外部资料' if mode == 'ACTUAL' else '项目工作台明确设置的教学模拟条件'))
    old_unit, new_unit = old['conditions']['length_unit'], conditions.get('length_unit', 'UNKNOWN')
    for item in new['measurements']:
        if item['source']['kind'] != 'CAD':
            continue
        if item['metric'] == 'max_grade' or item['unit'] in ('%', 'ratio'):
            if mode == 'ACTUAL' and item['unit_basis']['kind'] == 'ASSUMED':
                item['unit_basis'] = basis('USER_RECORDED', evidence_note.strip() or '使用者在项目工作台确认原坡度单位。')
            continue
        # A CAD record may already contain converted annotation values. Re-labelling
        # a known length here would silently change its physical value (m -> mm).
        # Correct those units at the drawing reader, where the raw source is available.
        if old_unit != new_unit and item['unit'] != 'UNKNOWN' and item['unit'] != new_unit:
            raise ValueError('本项目已有明确单位的CAD长度参数，不能在条件页覆盖单位；请返回图纸读取页选择正确单位，重新读取并保存参数。')
        assigning_unknown = item['unit'] == 'UNKNOWN' and new_unit != 'UNKNOWN'
        confirming_assumption = (mode == 'ACTUAL' and item['unit_basis']['kind'] not in ('FILE_DECLARED', 'USER_RECORDED')
                                 and new_unit in ('m', 'mm') and item['unit'] == new_unit)
        if assigning_unknown or confirming_assumption:
            if assigning_unknown:
                item['unit'] = new_unit
            item['unit_basis'] = basis('ASSUMED' if mode == 'SIMULATION' else 'USER_RECORDED',
                                       evidence_note.strip() or ('使用者在项目工作台选择的CAD原始单位，未附外部资料' if mode == 'ACTUAL' else '项目工作台明确设置的模拟CAD原始单位'))
    return normalize_design(new)


def csv_template():
    out = StringIO(newline=''); writer = csv.writer(out)
    writer.writerow(['case_id', 'title', 'mode', *REQUIRED_COLUMNS, *CONDITION_FIELDS,
                     'deflection_angle_deg', 'includes_transitions'])
    writer.writerow(['example-001', '格式示例', 'SIMULATION', 'JD1.radius', 'horizontal_radius',
                     '200000', 'mm', '60', 'true', '100', 'false', 'OPEN_ROAD', 'false', 'mm', '', ''])
    writer.writerow(['example-001', '格式示例', 'SIMULATION', 'GRADE1', 'max_grade',
                     '-0.03', 'ratio', '60', 'true', '100', 'false', 'OPEN_ROAD', 'false', 'mm', '', ''])
    return out.getvalue()
