"""Versioned detail modules: fixed Python handlers, source-bound data, no eval."""
from copy import deepcopy
from decimal import Decimal
from html import escape
import json

from design_schema import digest
from runtime_paths import SOURCE

VERSION = 'detail-checks-2'
INACTIVE_MODULES = frozenset({'small_angle', 'relief_grade', 'highland_grade', 'bridge_grade', 'tunnel_grade'})
LABELS = {'MEETS': '达到本项取值要求', 'VIOLATION': '未达到本项取值要求', 'ADVISORY': '数值项已过，长度比例见说明',
          'MISSING': '缺少采用条件', 'NOT_APPLICABLE': '不适用此分支',
          'UNAVAILABLE': '规范来源需更新', 'DISABLED': '本次未启用'}
TONES = {'MEETS': 'good', 'VIOLATION': 'bad', 'ADVISORY': 'warning', 'MISSING': 'pending',
         'NOT_APPLICABLE': 'pending', 'UNAVAILABLE': 'pending', 'DISABLED': 'pending'}
LEGACY_LABELS = tuple(LABELS)
LABELS.update(ADVICE_MET='达到建议值', ADVICE_BELOW='未达到建议值')
TONES.update(ADVICE_MET='good', ADVICE_BELOW='warning')


def catalog():
    modules = []
    for path in sorted((SOURCE / 'rule_modules').glob('*.json')):
        pack = json.loads(path.read_text(encoding='utf-8'))
        if pack['schema_version'] != 1:
            raise ValueError('不支持的细则模块格式。')
        for module in pack['modules']:
            if module['handler'] not in HANDLERS:
                raise ValueError('未知细则计算器：' + module['handler'])
            if module['id'] not in INACTIVE_MODULES:
                modules.append(module)
    if len({m['id'] for m in modules}) != len(modules):
        raise ValueError('细则模块编号重复。')
    return {'version': VERSION, 'modules': modules, 'sha256': digest(modules)}


def source_fingerprint(parent):
    """Stable across re-parses; exact PDF, table/text and source page images."""
    return digest({k: parent.get(k) for k in ('entry_id', 'document_version', 'curated_text', 'table_grid')} | {
        'cells': [{k: c.get(k) for k in ('row', 'col', 'raw_value', 'resolved_value', 'inherited_from')} for c in parent.get('cells', [])],
        'locations': [{k: loc[k] for k in ('pdf_page', 'printed_page', 'page_image_sha256')}
                      for loc in parent['source_locations']]})


def validate_settings(settings):
    if settings is not None:
        unknown = set(settings['enabled']) - {m['id'] for m in catalog()['modules']} - INACTIVE_MODULES
        if unknown:
            raise ValueError('未安装这些细则模块：' + '、'.join(sorted(unknown)))


def dec(value):
    return Decimal(str(value))


def fmt(value):
    # Display rounding never participates in a comparison.
    return format(dec(value).quantize(Decimal('.000001')).normalize(), 'f')


def bound(value, operator, limit, unit, name):
    a, b = dec(value), dec(limit)
    passed = {'>': a > b, '>=': a >= b, '<': a < b, '<=': a <= b}[operator]
    return {'name': name, 'value': str(a), 'operator': operator, 'threshold': str(b),
            'unit': unit, 'meets': passed, 'difference': str(a - b),
            'text': f'{name} {fmt(a)} {unit} {operator} {fmt(b)} {unit}：' + ('满足' if passed else '不满足')}


def table_value(parent, row, speed):
    cells = {(c['row'], c['col']): c for c in parent['cells']}
    matches = [c for c in parent['cells'] if c['row'] == 0 and c['resolved_value'] == str(speed)]
    if len(matches) != 1:
        raise ValueError('设计速度未提供或表中没有对应列。')
    speed_cell = matches[0]
    value_cell = cells[row, speed_cell['col']]
    return dec(value_cell['resolved_value']), {'speed_cell': deepcopy(speed_cell), 'value_cell': deepcopy(value_cell), 'entry_id': parent['entry_id']}


def missing(*reasons):
    return {'status': 'MISSING', 'reasons': list(reasons), 'comparisons': []}


def outside(reason):
    return {'status': 'NOT_APPLICABLE', 'reasons': [reason], 'comparisons': []}


def calculated(comparisons, explanation, bindings=None):
    return {'status': 'MEETS' if all(c['meets'] for c in comparisons) else 'VIOLATION',
            'reasons': [], 'comparisons': comparisons, 'explanation': explanation,
            'cell_bindings': bindings or []}


def small_angle(module, item, facts, conditions, parents, value):
    angle = facts.get('deflection_angle_deg', item.get('deflection_angle_deg'))
    if angle is None:
        return missing('填写完整平曲线的交点转角。')
    if angle <= 0 or angle > 7:
        return outside('本分支只检查 0°＜转角≤7°；转角大于7°时查看基础规则。')
    transitions = facts.get('includes_transitions', item.get('includes_transitions'))
    if transitions is not True:
        return missing('本项必须是包括两端缓和曲线的完整平曲线长度。')
    p = module['parameters']; speed = conditions.get('design_speed_kmh')
    if speed not in p['speeds']:
        return missing('填写表7.8.2所列的设计速度。')
    index = p['speeds'].index(speed); effective = max(dec(angle), dec(p['min_angle']))
    coefficient = dec(p['coefficients'][index]); general = coefficient / effective
    minimum = dec(p['minimums'][index])
    restricted = facts.get('restricted')
    if restricted is None and conditions.get('normal_conditions') is True:
        restricted = False
    if restricted is None:
        return missing('选择正常条件或受限条件。')
    if restricted and not facts.get('evidence_note', '').strip():
        return missing('填写采用受限条件最小值的资料出处。')
    comparison = bound(value, '>=' if restricted else '>', minimum if restricted else general, 'm', '完整平曲线长度')
    if not restricted:
        # Cross multiplication avoids treating a rounded repeating quotient as exact.
        comparison['meets'] = dec(value) * effective > coefficient
        comparison['text'] = f'长度×采用转角 = {fmt(dec(value)*effective)}，应 > {fmt(coefficient)}：' + ('满足' if comparison['meets'] else '不满足')
    comparisons = [comparison]; bindings = []
    if not restricted:
        base, cells = table_value(parents['table-7.8.1'], 1, speed)
        comparisons.append(bound(value, '>=', base, 'm', '表7.8.1平曲线一般值'))
        bindings.append(cells)
    answer = calculated(comparisons, f'转角 {fmt(angle)}°，计算采用 {fmt(effective)}°；表7.8.2一般值 {fmt(coefficient)}/{fmt(effective)}≈{fmt(general)} m，受限最小值 {fmt(minimum)} m。当前采用' + ('受限最小值，允许相等。' if restricted else f'正常条件：同时满足表7.8.1一般值≥{fmt(base)} m及表7.8.2严格大于计算值的要求。'), bindings)
    answer['formula'] = {'coefficient': str(coefficient), 'angle_deg': str(effective), 'general_m': str(general), 'minimum_m': str(minimum), 'comparison_method': 'CROSS_MULTIPLICATION' if not restricted else 'DECIMAL'}
    return answer


def relief_grade(module, item, facts, conditions, parents, value):
    kind = facts.get('grade_segment_kind', item.get('grade_segment_kind'))
    if kind == 'ORDINARY':
        return outside('普通独立坡段按基础最小坡长规则检查。')
    if kind != 'RELIEF':
        return missing('明确本项是否为连续上坡中的缓和坡段。')
    speed = conditions.get('design_speed_kmh')
    try:
        limit, cells = table_value(parents['table-8.3.1'], 1, speed)
    except ValueError as error:
        return missing(str(error))
    comparisons = [bound(value, '>', limit, 'm', '缓和坡段长度')]
    p = module['parameters']; maximum = p['low_speed_max_grade'] if speed <= p['speed_break'] else p['high_speed_max_grade']
    grade = facts.get('grade_percent')
    if grade is not None:
        comparisons.append(bound(abs(dec(grade)), '<=', maximum, '%', '缓和坡段纵坡绝对值'))
    answer = calculated(comparisons, f'长度应严格大于 {fmt(limit)} m；该速度下纵坡绝对值应≤{fmt(maximum)}%。尚未检查缓和坡段的间距和设置位置。', [cells])
    if grade is None:
        answer.update(status='MISSING', reasons=['填写这一个缓和坡段的纵坡（%）；坡长已单独比较。'])
    return answer


def vertical_limits(module, item, facts, conditions, parents, value):
    rows = module['parameters']['rows'][item['metric']]
    try:
        general, a = table_value(parents['table-8.6.1'], rows[0], conditions.get('design_speed_kmh'))
        limit, b = table_value(parents['table-8.6.1'], rows[1], conditions.get('design_speed_kmh'))
    except ValueError as error:
        return missing(str(error))
    restricted = facts.get('restricted')
    if restricted is None and conditions.get('normal_conditions') is True:
        restricted = False
    comparisons = [bound(value, '>=', general, 'm', '一般值比较'), bound(value, '>=', limit, 'm', '极限值比较')]
    answer = calculated(comparisons, f'一般值 {fmt(general)} m，极限值 {fmt(limit)} m；采用极限值需条件受限及技术经济论证依据。', [a, b])
    if restricted is None:
        answer.update(status='MISSING', reasons=['选择正常或受限条件；两行数值比较已列出。'])
    elif restricted and not facts.get('justification', '').strip():
        answer.update(status='MISSING', reasons=['填写受限条件下采用极限值的技术经济论证资料出处。'])
    else:
        selected = 1 if restricted else 0
        answer.update(status='MEETS' if comparisons[selected]['meets'] else 'VIOLATION', selected_level='LIMIT' if restricted else 'GENERAL')
        answer['explanation'] += '当前采用' + ('极限值；论证记录：' + facts['justification'] if restricted else '一般值。')
    return answer


def tunnel_grade(module, item, facts, conditions, parents, value):
    context = facts.get('segment_context') or conditions.get('segment_context')
    if context in ('OPEN_ROAD', 'BRIDGE'):
        return outside('本分支只用于隧道内纵坡。')
    if context != 'TUNNEL':
        return missing('明确这一个纵坡参数所在的路段类型。')
    length = facts.get('tunnel_length_m')
    if length is None:
        return missing('填写所属隧道全长（m），不是本坡段长度。')
    p = module['parameters']
    if length < p['minimum_length']:
        return outside('隧道短于100m，不适用本条0.3%～3%的基础范围；应另核设计依据。')
    if conditions.get('approved_exception') is not False:
        return missing('确认未采用经论证的隧道纵坡放宽条件；放宽分支尚未接入。')
    return calculated([bound(abs(dec(value)), '>', p['lower'], '%', '纵坡下界'), bound(abs(dec(value)), '<', p['upper'], '%', '纵坡上界')], '按纵坡绝对值比较，两端均为严格不等式；0.3%或3%恰好相等也不满足。')


def spiral_composition(module, item, facts, conditions, parents, value):
    speed = conditions.get('design_speed_kmh')
    if speed is None:
        return missing('填写设计速度。')
    if speed < 60:
        return outside('9.2.4第1款的本项采用范围为设计速度≥60 km/h。')
    if facts.get('basic_spiral_pair') is not True:
        return missing('确认本项是同一圆曲线两端的回旋线—圆曲线—回旋线组合。')
    keys = ('spiral_in_m', 'circular_length_m', 'spiral_out_m')
    if any(facts.get(k) is None for k in keys):
        return missing('补齐前回旋线、圆曲线、后回旋线三段长度（m）。')
    left, center, right = (dec(facts[k]) for k in keys)
    total = left + center + right
    if abs(total - dec(value)) > Decimal('.003'):
        return missing(f'三段之和 {fmt(total)} m 与本项完整平曲线长度 {fmt(value)} m 不一致；检查对象对应及单位。0.003m仅用于三位小数桩号的内部一致性核对。')
    # Basic clothoids connect the same circle: A²=R*Ls. Compare squares exactly.
    square_ratio = max(left, right) / min(left, right)
    parameter_ratio = square_ratio.sqrt()
    comparison = bound(square_ratio, '<=', dec(module['parameters']['maximum_parameter_ratio']) ** 2, '', '参数比平方')
    comparison['text'] = f'较大A/较小A≈{fmt(parameter_ratio)}，要求≤2；等价检验较长Ls≤4×较短Ls：' + ('满足' if comparison['meets'] else '不满足')
    # Avoid a rounded quotient deciding a boundary.
    comparison['meets'] = max(left, right) <= 4 * min(left, right)
    ratio = [str(left / center), '1', str(right / center)]
    answer = calculated([comparison], f'三段长度 {fmt(left)} : {fmt(center)} : {fmt(right)} m；以圆曲线为1，比例约 {fmt(left/center)} : 1 : {fmt(right/center)}。原文要求“长度以大致接近为宜”，没有规定必须1:1:1，也没有给出允许偏差。此处列出实际比例，不设置自造的合格阈值。')
    if comparison['meets']:
        answer['status'] = 'ADVISORY'
    answer['length_relationship'] = {'lengths_m': [str(left), str(center), str(right)], 'ratio_to_circle': ratio,
        'maximum_to_minimum': str(max(left, center, right)/min(left, center, right)),
        'requirement_kind': 'RECOMMENDATION_WITHOUT_NUMERIC_TOLERANCE', 'numeric_pass_fail': None}
    answer['parameter_relationship'] = {'formula': 'A^2=R*Ls; max(A)/min(A)=sqrt(max(Ls)/min(Ls))',
        'ratio': str(parameter_ratio), 'maximum_ratio': 2, 'same_circle': True}
    radius = facts.get('circular_radius_m')
    if radius is not None:
        answer['parameter_relationship'].update(A_in_m=str((dec(radius)*left).sqrt()), A_out_m=str((dec(radius)*right).sqrt()))
        answer['explanation'] += f' 按A²=R×Ls计算：A前≈{fmt((dec(radius)*left).sqrt())} m，A后≈{fmt((dec(radius)*right).sqrt())} m。'
    if module['version'] >= 2:
        names = ('前回旋线', '圆曲线', '后回旋线')
        lengths = (left, center, right)
        longest = '、'.join(name for name, length in zip(names, lengths) if length == max(lengths))
        shortest = '、'.join(name for name, length in zip(names, lengths) if length == min(lengths))
        spread = max(lengths) - min(lengths)
        observation = ('三段等长。' if spread == 0 else
                       f'{longest}最长，{shortest}最短；最长是最短的{fmt(max(lengths)/min(lengths))}倍，相差{fmt(spread)} m。')
        answer['length_relationship'].update(
            display_check=True, requirement_text='回旋线—圆曲线—回旋线的长度以大致接近为宜。',
            equal_length_reference='1 : 1 : 1', spread_m=str(spread),
            shares_percent=[str(length/total*100) for length in lengths], observation=observation,
            summary=f'三段长度 {fmt(left)} : {fmt(center)} : {fmt(right)} m；比例 {fmt(left/center)} : 1 : {fmt(right/center)}。'+observation)
        answer['explanation'] = '检查一：三段长度接近性，见长度比例图与差异。检查二：两端回旋线参数比，单独按≤2比较。'
    return answer


def spiral_minimum(module, item, facts, conditions, parents, value):
    speed = conditions.get('design_speed_kmh')
    if speed is None:
        return missing('填写设计速度。')
    if speed <= 40:
        return outside('本模块适配设计速度≥60 km/h的基本回旋线；低速路线及四级公路过渡段另按所属等级处理。')
    speeds = module['parameters']['speeds']
    if speed not in speeds:
        return missing('填写表7.4.3中本模块适配的设计速度。')
    if facts.get('basic_spiral_pair') is not True:
        return missing('确认本项为回旋线—圆曲线—回旋线基本组合。')
    keys = ('spiral_in_m','circular_length_m','spiral_out_m')
    if any(facts.get(k) is None for k in keys):
        return missing('补齐三段长度，以核对当前完整平曲线的对应关系。')
    left, center, right = (dec(facts[k]) for k in keys)
    if abs(left + center + right - dec(value)) > Decimal('.003'):
        return missing('三段长度之和与完整平曲线长度不一致，请核对桩号及单位。')
    minimum = module['parameters']['minimums_m'][speeds.index(speed)]
    return calculated([bound(left, '>=', minimum, 'm', '前回旋线最小长度'),
                       bound(right, '>=', minimum, 'm', '后回旋线最小长度')],
                      f'设计速度{speed} km/h，表7.4.3的回旋线最小长度为{minimum} m，前后两段分别比较，允许相等。超高过渡段长度另行核对。')


def adjacent_straight(module, item, facts, conditions, parents, value):
    if facts.get('has_next_curve') is False:
        return outside('本曲线之后已无其他圆曲线；只在本次所选路线范围内判断，不检查不存在的相邻间隔。')
    speed = conditions.get('design_speed_kmh')
    if speed not in module['parameters']['speeds']:
        return missing('填写表列设计速度。')
    relation, length = facts.get('adjacent_turn'), facts.get('next_straight_length_m')
    if relation not in ('SAME','OPPOSITE') or length is None:
        return missing('补齐至下一完整曲线的直线长度和同向 / 反向关系；路线末段没有下一曲线时不计入本项。')
    multiplier = module['parameters']['same_multiplier' if relation=='SAME' else 'opposite_multiplier']
    comparison = bound(length, '>=', dec(speed)*multiplier, 'm', '本弯终点至下一弯起点的直线长度')
    comparison['requirement'] = 'RECOMMENDATION'
    answer = calculated([comparison], f'{"同向" if relation=="SAME" else "反向"}曲线，建议直线长度≥{multiplier}×{speed}={multiplier*speed} m。'+('设计速度≤40 km/h时参照该规定执行。' if speed<=40 else '')+'“为宜”作为建议项显示，不替代硬性规则结果。')
    answer['status'] = 'ADVICE_MET' if comparison['meets'] else 'ADVICE_BELOW'
    return answer


def maximum_grade_length(module, item, facts, conditions, parents, value):
    grade = facts.get('grade_percent'); speed = conditions.get('design_speed_kmh')
    p = module['parameters']
    if grade is None:
        return missing('补齐这个坡长所对应的纵坡（%），纵断面导入可自动关联。')
    if speed not in p['speeds']:
        return missing('填写表8.3.2所列的设计速度。')
    grade = abs(dec(grade)); col = p['speeds'].index(speed)
    available = [(dec(g), values[col]) for g, values in p['lengths_by_grade'].items() if values[col] is not None]
    exact = next(((g, v) for g, v in available if g==grade), None)
    if exact:
        g, limit = exact
        answer = calculated([bound(value,'<=',limit,'m','最大坡长')], f'纵坡绝对值{fmt(grade)}%，设计速度{speed} km/h；表8.3.2对应最大坡长{limit} m，允许相等。连续坡段布置和缓和段间距另行检查。')
        answer['transcribed_table_binding'] = {'table':'8.3.2','grade_percent':str(g),'speed_kmh':speed,'value_m':limit,'pdf_page':52,'binding':'MODULE_TABLE_AND_FULL_PAGE_IMAGE'}
        return answer
    smaller = [pair for pair in available if pair[0]<grade]; larger = [pair for pair in available if pair[0]>grade]
    if not smaller and grade < min(g for g,_ in available):
        return outside('该速度下，这一较小纵坡未列最大坡长值；仍检查最小坡长与连续线形布置。')
    if not smaller or not larger:
        return missing('表8.3.2没有可对应的坡度行；先核对最大纵坡及特殊采用条件，不外推坡长。')
    lower, upper = max(smaller), min(larger)
    comparison = bound(value,'<=',upper[1],'m','偏大坡度行的最大坡长预筛值')
    comparison['requirement'] = 'SCREENING'
    answer = calculated([comparison], f'本项{fmt(grade)}%介于表列{fmt(lower[0])}%（{lower[1]} m）与{fmt(upper[0])}%（{upper[1]} m）之间。先按偏大坡度行预筛；本页未规定插值方法，预筛结果不作为精确表间限值。')
    answer['status'] = 'ADVICE_MET' if comparison['meets'] else 'ADVICE_BELOW'
    answer['table_interval'] = {'lower_grade':str(lower[0]),'lower_limit_m':lower[1],'upper_grade':str(upper[0]),'upper_limit_m':upper[1],'interpolation_applied':False}
    return answer


from detail_checks_extended import highland_grade, bridge_grade, visual_vertical
HANDLERS = {f.__name__: f for f in (small_angle, relief_grade, vertical_limits, tunnel_grade, spiral_composition, spiral_minimum,
                                   adjacent_straight, maximum_grade_length, highland_grade, bridge_grade, visual_vertical)}


def evaluate_details(normalized, snapshot, pack=None):
    pack = deepcopy(pack if pack is not None else catalog())
    if digest(pack['modules']) != pack['sha256']:
        raise ValueError('细则模块快照摘要不一致。')
    design = normalized['design']; parents = {p['entry_id']: p for p in snapshot['parents']}
    settings = design.get('detail_settings')
    enabled = settings['enabled'] if settings is not None else [m['id'] for m in pack['modules']]
    if set(enabled) - {m['id'] for m in pack['modules']} - INACTIVE_MODULES:
        raise ValueError('项目选择了当前快照中不存在的细则模块。')
    extras = settings['facts'] if settings else {}
    originals = {m['id']: m for m in design['measurements']}
    rows = []; coverage = []
    for module in pack['modules']:
        source_ok = all(e in parents and source_fingerprint(parents[e]) == h and parents[e]['document_version'] == module['document_sha256'] for e, h in module['entry_hashes'].items())
        applicable_rows = [m for m in normalized['normalized_measurements'] if m['metric'] in module['metrics']]
        start = len(rows)
        for normalized_item in applicable_rows:
            item = originals[normalized_item['id']]
            facts = dict(extras.get(item['id'], {}))
            row = {'module_id': module['id'], 'module_title': module['title'], 'module_version': module['version'],
                   'item_id': item['id'], 'metric': item['metric'], 'formal_result': 'NEEDS_REVIEW',
                   'rule_review_state': module['review_state'], 'facts': deepcopy(facts),
                   'evidence_entry_ids': list(module['entry_hashes']), 'source_current': source_ok,
                   'source': {'document_id': parents.get(module['location_entry'], {}).get('document_id', ''),
                              'document_sha256': module['document_sha256'], 'entry_id': module['location_entry'], 'table': module['table'], **module['location']}}
            if module['id'] not in enabled:
                result = {'status': 'DISABLED', 'reasons': ['项目设置中已关闭此模块。'], 'comparisons': []}
            elif not source_ok:
                result = {'status': 'UNAVAILABLE', 'reasons': ['当前规范片段与模块登记版本不一致。'], 'comparisons': []}
            elif normalized_item['value'] is None or normalized_item['unit'] != ('%' if item['metric'] == 'max_grade' else 'm'):
                result = missing('先补齐设计值与单位，再运行细则检查。')
            else:
                exact = dec(normalized_item['raw_value']) * dec(normalized_item['factor'])
                result = HANDLERS[module['handler']](module, item, facts, design['conditions'], parents, exact)
            row.update(result)
            row.update(label=LABELS[row['status']], tone=TONES[row['status']])
            if row.get('length_relationship', {}).get('display_check'):
                row['label'] = '长度接近性已对照 · 参数比满足' if row['status']=='ADVISORY' else '回旋线参数比超限'
            if row.get('table_interval'):
                row['label'] = '坡长预筛有余量' if row['status']=='ADVICE_MET' else '坡长预筛需关注'
            required_conditions = [] if module['handler'] == 'tunnel_grade' else ['design_speed_kmh']
            if module['handler'] == 'tunnel_grade':
                required_conditions.append('approved_exception')
                if not facts.get('segment_context'):
                    required_conditions.append('segment_context')
            if module['handler'] in ('small_angle', 'vertical_limits') and facts.get('restricted') is None:
                required_conditions.append('normal_conditions')
            if module['handler'] in ('highland_grade', 'bridge_grade'):
                required_conditions += ['elevation_m','icy_snow_region','approved_exception']
                if not facts.get('segment_context'):
                    required_conditions.append('segment_context')
            missing_basis = [field for field in required_conditions if design['provenance'].get('conditions.'+field, {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED')]
            input_clear = (normalized_item['unit_basis']['kind'] in ('FILE_DECLARED', 'USER_RECORDED')
                           and (item['source']['kind'] != 'CAD' or item['source']['role_basis']['kind'] in ('FILE_DECLARED', 'USER_RECORDED')))
            accepted = module['review_state'] == 'VERIFIED'
            decision = row.get('hard_status',row['status'])
            if accepted and design['mode'] == 'ACTUAL' and input_clear and not missing_basis and decision in ('MEETS', 'VIOLATION'):
                row['formal_result'] = 'PASS' if decision == 'MEETS' else 'FAIL'
            row['conditions_notice'] = '模拟条件下的数值核对。' if design['mode'] == 'SIMULATION' else '按本次填写条件进行数值核对。'
            if normalized_item['unit_basis']['kind'] in ('INFERRED', 'ASSUMED'):
                row['conditions_notice'] += '单位仍为推断或假设。'
            if missing_basis:
                row['conditions_notice'] += '部分采用条件缺少资料来源记录。'
            row['conditions_notice'] += '规则复核：已过。' if accepted else '规则复核：待核。'
            if row.get('hard_status'):
                row['conditions_notice'] += '硬性要求与建议项分别列示。'
            rows.append(row)
        statuses = [r['status'] for r in rows[start:]]
        coverage.append({'id': module['id'], 'title': module['title'], 'enabled': module['id'] in enabled,
                         'source_current': source_ok, 'input_count': len(applicable_rows),
                         'compared': sum(s in ('MEETS', 'VIOLATION', 'ADVISORY', 'ADVICE_MET','ADVICE_BELOW') for s in statuses),
                         'missing': statuses.count('MISSING'), 'scope': module['scope'], 'not_covered': module['not_covered']})
    evidence_ids = {e for m in pack['modules'] for e in m['entry_hashes']}
    gaps = [('clause-2.1.4', '公路等级与设计速度组合', '尚未按公路等级自动校验速度选取。'),
            ('clause-7.2.2', '相邻圆曲线间直线长度', '同向6倍速度、反向2倍速度尚未接入。'),
            ('clause-9.2.3', '圆曲线受限采用及超高', '基础半径已比较；极限值的最大超高选行、视距及平纵组合尚未接入。'),
            ('clause-8.2.1', '最大纵坡特殊分支', '基础表值已比较；四级公路特殊上限、经论证增加1%的分支尚未接入。'),
            ('clause-8.2.2', '高原纵坡折减', '尚未自动选择高原区间及折减后4%的下限。'),
            ('clause-8.2.4', '桥上和引道纵坡', '桥型、城镇混合交通和冰雪条件的分支尚未接入。'),
            ('clause-9.3.2', '低纵坡排水', '小于0.3%或平坡时的专门排水设计尚未检查。'),
            ('clause-9.3.4.1', '视觉所需竖曲线半径', '基础半径已比较；表9.3.4的视觉建议值尚未接入。')]
    if pack['version'] != 'detail-checks-1':
        implemented = {'clause-7.2.2','clause-8.2.2','clause-8.2.4','clause-9.3.4.1'}
        gaps = [g for g in gaps if g[0] not in implemented]
        gaps += [('clause-8.3.3','连续纵坡与缓和段的布置','已检查单段最大坡长；连续上坡的设置位置、间距与长陡下坡组合尚未接入。'),
                 ('clause-9.2.4.1','回旋线其他组合','已接入基本组合；S形、卵形、凸形等其他组合尚未接入。')]
    remaining = [{'entry_id': e, 'title': title, 'detail': detail,
                  'locations': [{k: loc[k] for k in ('pdf_page', 'printed_page')} for loc in parents[e]['source_locations']]}
                 for e, title, detail in gaps if e in parents]
    return {'version': pack['version'], 'catalog_sha256': pack['sha256'], 'module_snapshot': pack,
            'results': rows, 'coverage': coverage, 'whole_drawing_certification': False,
            'remaining_requirements': remaining,
            'evidence_snapshot': [deepcopy(p) for e, p in parents.items() if e in evidence_ids],
            'summary': {s: sum(r['status'] == s for r in rows) for s in (LEGACY_LABELS if pack['version']=='detail-checks-1' else LABELS)},
            'scope_notice': '基础规则与细则分支分别列示。本次只检查已读取参数；未提取的图纸对象、未接入条款不计为通过。',
            'cloud_calls': 0}


def ask_detail_button(row):
    return ('<button type="button" class="ai-row-question" data-ai-item="' + escape(row['item_id'], quote=True)
            + '" data-ai-module="' + escape(row['module_id'], quote=True) + '" data-ai-title="'
            + escape(row['module_title'], quote=True) + '">问这条</button>')


def render_spiral_lengths(rows, object_labels, interactive):
    selected = [row for row in rows if row.get('length_relationship', {}).get('lengths_m')]
    if not selected:
        return ''
    source = selected[0]['source']
    url = '/documents?document=' + source['document_id'] + '&page=' + str(source['pdf_page'])
    if source.get('entry_id'):
        url += '&entry=' + source['entry_id']
    h = ('<section class="spiral-length-check"><h3>线形建议 · 三段长度宜大致接近</h3>'
         '<p>'
         '<a target="_blank" rel="noopener" href="' + escape(url, quote=True) + '">9.2.4 第1款 · PDF ' + str(source['pdf_page'])
         + ' / 印刷 ' + escape(str(source['printed_page'])) + '</a></p>'
         '<p>色条按图纸长度绘制，右侧比例以中间圆曲线为 1。规范未给出三段长度的允许偏差。</p>'
         '<div class="scroll"><table><thead><tr><th>弯道与三段实际长度</th><th>三段长度比例</th></tr></thead><tbody>')
    for row in selected:
        relationship = row['length_relationship']
        values = relationship['lengths_m']
        ratio = relationship['ratio_to_circle']
        h += '<tr><td><strong>' + escape(object_labels.get(row['item_id'], row['item_id'])) + '</strong><div class="spiral-length-bars" aria-hidden="true">'
        shares = relationship.get('shares_percent')
        if shares is None:
            total = sum(map(dec, values))
            shares = [dec(v) * 100 / total for v in values]
        for i, share in enumerate(shares):
            h += '<span class="spiral-segment segment-' + str(i) + '" style="width:' + fmt(share) + '%"></span>'
        h += '</div><p class="spiral-length-values">前回旋线 ' + fmt(values[0]) + ' m · 圆曲线 ' + fmt(values[1]) + ' m · 后回旋线 ' + fmt(values[2]) + ' m</p></td>'
        h += '<td><strong>' + ' : '.join(fmt(v) for v in ratio) + '</strong>'
        if relationship.get('observation'):
            h += '<p>' + escape(relationship['observation']) + '</p>'
        ask = ask_detail_button(row) if interactive else ''
        h += ask + '</td></tr>'
    return h + '</tbody></table></div></section>'


def detail_display(row):
    """Display severity without changing the saved calculation or review state."""
    if row['module_id'] == 'spiral_composition' and row['comparisons']:
        return ('参数比满足', 'good') if row['comparisons'][0]['meets'] else ('参数比超限', 'bad')
    if row['module_id'] == 'vertical_limits' and len(row['comparisons']) >= 2 and row['status'] in ('MEETS', 'VIOLATION'):
        general, limit = row['comparisons'][:2]
        if not limit['meets']:
            return '低于极限值', 'bad'
        if row.get('selected_level') == 'LIMIT':
            return '达到所用极限值', 'good'
        if not general['meets']:
            return '低于一般值，达到极限值', 'warning'
        return '达到一般值', 'good'
    return row['label'], row['tone']


def format_at_limit(value, limit):
    """Show enough digits to keep a near-limit value on the correct side."""
    rounded = fmt(value)
    if value != limit and dec(rounded) == limit:
        places = 1 - abs(value - limit).adjusted()
        return f'{value:.{places}f}'
    return rounded


def display_comparisons(row):
    comparisons = row['comparisons']
    if row['module_id'] != 'spiral_composition' or not comparisons:
        return comparisons
    # Historic snapshots store the comparison in squared units. Keep its decision.
    squared = comparisons[0]
    ratio = dec(squared['value']).sqrt()
    limit = dec(squared['threshold']).sqrt()
    actual = format_at_limit(ratio, limit)
    upper = fmt(limit)
    return [dict(squared, name='参数比上限', value=actual, threshold=upper,
                 difference=str(ratio - limit),
                 text=f'两端回旋线参数比 {actual}，规范上限 {upper}。')]


def detail_design_values(row, original=None):
    """Read the design side of each frozen comparison, including older reports."""
    module = row['module_id']
    facts = row.get('facts', {})
    comparisons = row['comparisons']
    values = []
    if module in ('adjacent_straight', 'spiral_minimum'):
        fields = ([('本弯终点至下一弯起点的直线长度', 'next_straight_length_m')]
                  if module == 'adjacent_straight' else
                  [('前回旋线长度', 'spiral_in_m'), ('后回旋线长度', 'spiral_out_m')])
        for index, (label, field) in enumerate(fields):
            value = comparisons[index]['value'] if index < len(comparisons) else facts.get(field)
            values.append((label, value, 'm'))
    elif module == 'spiral_composition':
        ratios = display_comparisons(row)
        return [('两端回旋线参数比（较大 A / 较小 A）', ratios[0]['value'] if ratios else '暂无数值')]
    else:
        metric = row.get('metric')
        label = {'horizontal_curve_length':'完整平曲线长度', 'min_grade_length':'坡段长度',
                 'crest_radius':'凸形竖曲线半径', 'sag_radius':'凹形竖曲线半径',
                 'vertical_curve_length':'竖曲线长度', 'max_grade':'纵坡绝对值'}.get(metric, '设计值')
        for c in comparisons:
            name = '缓和坡段纵坡绝对值' if module == 'relief_grade' and c['unit'] == '%' else label
            values.append((name, c['value'], c['unit']))
        if not values and original:
            values.append(('纵坡' if metric == 'max_grade' else label, original['input_value'], original['input_unit']))
        elif original and original['input_unit'] == 'mm' and any(unit == 'm' for _, _, unit in values):
            values.append(('图纸标注', original['input_value'], 'mm'))
    # Identical upper/lower checks use one design value. Equal front and rear lengths are separate inputs.
    return list(dict.fromkeys((name, (fmt(value) + ' ' + unit).strip() if value is not None else '暂无数值')
                              for name, value, unit in values))


def render_details(details, measurements=None, show_locator=True, object_labels=None):
    if not details:
        return ''
    rows = [row for row in details['results'] if row['status'] not in ('DISABLED', 'NOT_APPLICABLE')]
    if not rows:
        return ''
    h = '<section class="detail-results"><h2>本次细则检查</h2>'
    object_labels = object_labels or {}
    spiral_limit = next((m['parameters']['maximum_parameter_ratio']
                         for m in details.get('module_snapshot', {}).get('modules', [])
                         if m['id'] == 'spiral_composition'), None)
    inputs = {row['id']: row for row in (measurements or [])}
    h += '<div class="scroll"><table class="detail-comparison-table"><tr><th>对象 / 细则</th><th>本项设计值</th><th>规范要求</th><th>差值与结果</th><th>规范依据</th></tr>'
    for row in rows:
        source = row['source']
        url = '/documents?document=' + source['document_id'] + '&page=' + str(source['pdf_page'])
        if source.get('entry_id'):
            url += '&entry=' + source['entry_id']
        citation = f'JTG D20—2017 {source["table"]}；PDF {source["pdf_page"]} / 印刷 {source["printed_page"]} 页'
        label, tone = detail_display(row)
        original = inputs.get(row['item_id'])
        locate = ('<button type="button" class="drawing-locate" data-locate-item="' + escape(row['item_id'], quote=True) + '">在原图中查看</button>'
                  if show_locator and original and original.get('design_source', {}).get('kind') == 'CAD' else '')
        spiral = row['module_id'] == 'spiral_composition'
        title = '两端回旋线参数比' if spiral else row['module_title']
        h += '<tr data-detail-item="' + escape(row['item_id'], quote=True) + '" data-detail-module="' + escape(row['module_id'], quote=True) + '"><td>' + escape(object_labels.get(row['item_id'], row['item_id'])) + '<br>' + escape(title) + locate + '</td><td>'
        comparisons = display_comparisons(row)
        values = detail_design_values(row, original)
        h += ''.join('<small>' + escape(name) + '</small><strong>' + escape(value) + '</strong>' for name, value in values) or '暂无数值'
        adjacent = row['module_id'] == 'adjacent_straight'
        h += '</td><td>' + ''.join('<p>' + escape(('建议下限' if adjacent else c['name'].removesuffix('比较')) + ' ' + {'>=':'≥','<=':'≤'}.get(c['operator'],c['operator']) + ' ' + fmt(c['threshold']) + ' ' + c['unit']) + '</p>' for c in comparisons)
        if spiral and not comparisons and spiral_limit is not None and row['status'] == 'MISSING':
            h += '<p>参数比上限 ≤ ' + fmt(spiral_limit) + '（适用条件待核）</p>'
        h += '</td><td><span class="result-badge ' + tone + '">' + escape(label) + '</span>'
        for c in comparisons:
            if spiral:
                continue
            difference = dec(c['difference'])
            word = '低于' if difference < 0 else '高于' if difference > 0 else '等于'
            delta = (' ' + fmt(abs(difference)) + ' ' + ('个百分点' if c['unit'] == '%' else c['unit'])) if difference else ''
            difference_text = word + '建议下限' + delta if adjacent else c['name'] + '：' + word + '要求值' + delta
            h += '<p>' + escape(difference_text) + '</p>'
        h += '<p>' + escape('；'.join(row['reasons'])) + '</p><details><summary>采用条件与计算过程</summary>'
        if spiral and comparisons:
            squared = row['comparisons'][0]
            square_limit = dec(squared['threshold'])
            square_value = format_at_limit(dec(squared['value']), square_limit)
            h += ('<p>两端连接同一圆曲线，A² = R × L。参数比的平方等于较长缓和曲线长度除以较短缓和曲线长度。</p>'
                  '<p>本弯参数比的平方为 ' + square_value + '，上限的平方为 ' + fmt(square_limit) + '。</p>')
        else:
            h += '<p>' + escape(row.get('explanation', '')) + '</p>'
        notice = row['conditions_notice']
        if notice.startswith('模拟条件下的数值核对。'):
            notice = notice.replace('部分采用条件缺少资料来源记录。', '')
        if not adjacent and not spiral:
            h += ''.join('<p>' + escape(c['text']) + '</p>' for c in comparisons)
        ask = ask_detail_button(row) if show_locator else ''
        h += '<p>' + escape(notice) + '</p></details>' + ask + '</td><td><a target="_blank" rel="noopener" href="' + escape(url, quote=True) + '">' + escape(citation) + '</a></td></tr>'
    return h + '</table></div>' + render_spiral_lengths(rows, object_labels, show_locator) + '</section>'
