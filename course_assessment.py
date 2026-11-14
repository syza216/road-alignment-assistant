"""Readable diagnoses from frozen reports; original calculations remain unchanged."""
from decimal import Decimal, InvalidOperation

VERSION = 'course-use-2'
NOTICE = '数值比较与采用条件分别说明；低于一般值不等于低于极限值，达到极限值也不自动代表可以采用。结果仅覆盖所列单项。'
STATES = {
    'MEETS_REQUIREMENT': ('达到所用要求', 'good'),
    'BELOW_GENERAL': ('低于一般值', 'warning'),
    'BELOW_LIMIT': ('低于极限值', 'bad'),
    'BELOW_MINIMUM': ('低于最小值', 'bad'),
    'ABOVE_MAXIMUM': ('超过上限', 'bad'),
    'CONDITIONS_UNCONFIRMED': ('条件未确认', 'pending'),
    'OUT_OF_SCOPE': ('当前条件不适用', 'pending'),
    'DATA_INCOMPLETE': ('数据或依据不足', 'pending'),
}
LEGEND = [
    '达到所用要求：本项达到所选规则值，不代表整张图纸全部合格。',
    '低于一般值：未达到正常情况采用值；受限条件下能否采用，还需按表注核实。',
    '低于极限值 / 最小值、超过上限：越过相应界限，核对输入和适用条件后调整设计。',
    '条件未确认：缺少采用条件、单位依据，或正在使用模拟条件；数值比较仅作条件演示。',
]


def number(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def fmt(value):
    n = number(value)
    return format(n.normalize(), 'f') if n is not None else '未知'


def companion_limits(report, row, rule):
    """Bind explanatory limits to labelled cells in the SAME historical table.
    Do not create/activate rules or select a circular-radius i_max silently.
    """
    body = rule['body']
    if body.get('level') != 'GENERAL':
        return []
    binding = (row.get('rule_binding') or {}).get('threshold_binding', {})
    cell = binding.get('value_cell', {})
    parent = next((p for p in report.get('evidence_snapshot', [])
                   if p.get('entry_id') == body.get('table_entry_id')), None)
    if not parent or parent.get('document_version') != body.get('document_sha256'):
        return []
    cells = {(c['row'], c['col']): c for c in parent.get('cells', [])}
    col, r = cell.get('col'), cell.get('row')
    speed = cells.get((0, col), {})
    if (number(binding.get('value')) is None
            or number(cells.get((r, col), {}).get('resolved_value')) != number(binding['value'])
            or number(speed.get('resolved_value')) != number(binding.get('speed_kmh'))
            or binding.get('speed_cell', {}).get('col') != col):
        return []
    expected = {'horizontal_radius': ('table-7.3.2', 1),
                'horizontal_curve_length': ('table-7.8.1', 1),
                'crest_radius': ('table-8.6.1', 1), 'sag_radius': ('table-8.6.1', 3),
                'vertical_curve_length': ('table-8.6.1', 5)}.get(row['metric'])
    if expected != (parent['entry_id'], r):
        return []
    limits = []
    for index in (range(2, 6) if row['metric'] == 'horizontal_radius' else [r + 1]):
        c = cells.get((index, col), {})
        labels = [cells.get((index, j), {}).get('resolved_value') or '' for j in (0, 1)]
        label = '极限值' if any('极限值' in s for s in labels) else '最小值' if any('最小值' in s for s in labels) else None
        n = number(c.get('resolved_value'))
        if not label or n is None or n <= 0 or n > number(binding['value']):
            continue
        limits.append({'label': label, 'value': float(n), 'unit': body['unit'],
                       'condition': labels[1] if row['metric'] == 'horizontal_radius' else '',
                       'entry_id': parent['entry_id'], 'value_cell': c, 'speed_cell': speed,
                       'document_sha256': body['document_sha256'],
                       'table_content_sha256': parent.get('content_sha256'),
                       'use': 'EXPLANATORY_COMPARISON'})
    return limits


def numeric_diagnosis(report, row, rule):
    ref = row.get('reference_comparison')
    body = rule['body'] if rule else {}
    limits = companion_limits(report, row, rule) if rule and ref else []
    calc = ref or row.get('candidate_rule') or {}
    unit = calc.get('unit', '')
    general = body.get('level') == 'GENERAL'
    label = '一般值' if general else '上限' if calc.get('comparator') == '<=' else '最小值'
    thresholds = [f'{label} {fmt(calc["threshold"])} {unit}'] if 'threshold' in calc else []
    thresholds.extend(f'{v["label"]} {fmt(v["value"])} {v["unit"]}' + (f'（{v["condition"]}）' if v['condition'] else '') for v in limits)
    source = row.get('source') or {}
    note = next((p.get('curated_text', '') for p in report.get('evidence_snapshot', [])
                 if p.get('entry_id') == 'note-' + source.get('table', '')), '')
    citation = (f'{source.get("standard", "")} 表 {source.get("table", "")}；PDF 第 {source.get("pdf_page")} 页 / 印刷第 {source.get("printed_page")} 页') if source else '未保存可定位的规范依据。'
    result = {'comparison_status': None, 'comparison_label': '暂不能比较',
              'explanation': '尚无可计算的标准单位数值或对应速度列。',
              'threshold_text': '；'.join(thresholds) or '未选定规则值',
              'limits': limits, 'basis_text': citation, 'source_note': note,
              'advice': '补齐本项列出的缺失信息后重新检查。'}
    if not ref:
        return result
    value = number(ref.get('decimal', {}).get('value', ref['value']))
    threshold = number(ref.get('decimal', {}).get('threshold', ref['threshold']))
    if value is None or threshold is None:
        return result
    meets = value >= threshold if ref['comparator'] == '>=' else value <= threshold
    status = 'MEETS_REQUIREMENT' if meets else 'ABOVE_MAXIMUM' if ref['comparator'] == '<=' else 'BELOW_GENERAL' if general else 'BELOW_MINIMUM'
    result_label = '达到一般值' if meets and general else STATES[status][0]
    text = f'本项按标准单位计算为 {fmt(value)} {unit}，{label}为 {fmt(threshold)} {unit}。'
    text += f'满足 {ref["comparator"]} {fmt(threshold)} {unit}。' if meets else f'{"超出" if ref["comparator"] == "<=" else "相差"} {fmt(abs(value - threshold))} {"个百分点" if unit == "%" else unit}。'
    if general and limits and row['metric'] != 'horizontal_radius':
        limit = limits[0]
        if value < number(limit['value']):
            status = 'BELOW_LIMIT' if limit['label'] == '极限值' else 'BELOW_MINIMUM'
            result_label = STATES[status][0]
            text += f'同时低于表列{limit["label"]} {fmt(limit["value"])} {unit}，相差 {fmt(number(limit["value"]) - value)} {unit}。'
        elif not meets:
            text += f'{"等于" if value == number(limit["value"]) else "高于"}{limit["label"]} {fmt(limit["value"])} {unit}；不能仅凭这一点认定允许采用。'
    if general and not limits:
        text += '本报告未提供可核对的极限值或受限最小值，未作该项判定。'
    if row['metric'] == 'horizontal_radius' and not meets and limits:
        text += '圆曲线极限值随最大超高 i_max 变化；本次未确认该条件，不能从多行中任选一个极限值。'
    advice = '保留本项输入和采用条件，其他指标仍需分别检查。'
    if status == 'BELOW_GENERAL':
        advice = '正常条件下应按一般值调整设计；若确有受限条件，应按表注补充采用依据后另核，不能直接按通过处理。'
    elif status in ('BELOW_LIMIT', 'BELOW_MINIMUM', 'ABOVE_MAXIMUM'):
        advice = '先核对图纸标注、单位和适用条件；若输入无误且该条款适用，应调整设计后重新检查。'
    result.update(comparison_status=status, comparison_label=result_label, explanation=text, advice=advice)
    return result


def assess(report):
    rules = {(r['rule_id'], r['version']): r for r in report.get('rule_snapshot', [])}
    design = report.get('input', {})
    mode = report.get('mode', design.get('mode'))
    conditions, provenance = design.get('conditions', {}), design.get('provenance', {})
    results = []
    for row in report['results']:
        binding = row.get('rule_binding')
        rule = rules.get((binding['rule_id'], binding['version'])) if binding else None
        ref = row.get('reference_comparison')
        reasons, blockers = [], []
        if not rule or not ref:
            hints = [p for p in row.get('pending', []) if p.startswith(('缺少设计值', '单位未知', '设计值或单位', '设计速度未知', '本指标没有', '规则与当前规范'))]
            speed_missing = any(p.startswith('设计速度未知') for p in hints)
            if speed_missing:
                hints = [p for p in hints if not p.startswith('设计速度未知')]
                if conditions.get('design_speed_kmh') is None:
                    reasons.append('设计速度未填写，无法选择规范表格列。')
                    blockers.append('CONDITIONS_UNCONFIRMED')
                else:
                    reasons.append(f'本规则未收录 {fmt(conditions["design_speed_kmh"])} km/h 对应的速度列，不能擅自插值。')
                    blockers.append('OUT_OF_SCOPE')
            if hints or not speed_missing:
                reasons.extend(hints or ['缺少可计算的设计值、单位或对应规则。'])
                blockers.append('DATA_INCOMPLETE')
        if rule and (not rule.get('source_current') or rule.get('effective_state') == 'RETIRED'
                     or rule.get('review_events') and rule['review_events'][-1]['action'] in ('DEACTIVATE', 'REVOKE', 'RETIRE')):
            reasons.append('规则来源不一致或规则已被停用，不能据此判断本项。')
            blockers.append('DATA_INCOMPLETE')
        applicability = row.get('applicability')
        if applicability and applicability['result'] != 'TRUE':
            reasons.extend(p for p in row.get('pending', []) if p.startswith(('条件未知', '条件不满足', '可替代条件')))
            blockers.append('CONDITIONS_UNCONFIRMED' if applicability['result'] == 'UNKNOWN' else 'OUT_OF_SCOPE')
            if not reasons:
                reasons.append('当前条件不满足本规则的采用范围。')
        elif not applicability and row.get('outcome') == 'NEEDS_REVIEW':
            reasons.append('旧报告未记录完整采用条件，请重新检查。')
            blockers.append('CONDITIONS_UNCONFIRMED')
        if mode == 'SIMULATION':
            reasons.append('当前为模拟条件，尚未确认与原设计一致；以下数值仅作条件比较。')
            blockers.append('CONDITIONS_UNCONFIRMED')
        if row.get('unit_basis', {}).get('kind') in ('INFERRED', 'ASSUMED', 'UNKNOWN'):
            reasons.append('长度或坡度单位尚未明确，当前换算仅作条件比较。')
            blockers.append('CONDITIONS_UNCONFIRMED')
        if rule:
            from rule_check import FACT_NAMES
            for field in rule['body'].get('required_conditions', []):
                if field.startswith('conditions.') and provenance.get(field, {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED'):
                    reasons.append(FACT_NAMES.get(field, field) + '尚无文件或使用者明确记录。')
                    blockers.append('CONDITIONS_UNCONFIRMED')
        diagnosis = numeric_diagnosis(report, row, rule)
        status = next((s for s in ('DATA_INCOMPLETE', 'OUT_OF_SCOPE', 'CONDITIONS_UNCONFIRMED') if s in blockers), diagnosis['comparison_status'] or 'DATA_INCOMPLETE')
        label, tone = STATES[status]
        if status == 'MEETS_REQUIREMENT':
            label = diagnosis['comparison_label']
        assumptions = []
        source = row.get('design_source', {})
        if source.get('kind') == 'CAD' and source.get('role_basis', {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED'):
            assumptions.append('对象类别由图纸标注或几何关系识别；可对照原始标注核实。')
        annotation = source.get('role_basis', {}).get('evidence_ref', '')
        location = ' / '.join(str(v) for v in [source.get('file_name'), *source.get('entity_path', [])] if v)
        if status == 'CONDITIONS_UNCONFIRMED':
            diagnosis['advice'] = '先确认本项列出的设计条件或单位，再按实际条件重新检查；不要仅凭条件演示直接改图。'
        elif status == 'OUT_OF_SCOPE':
            diagnosis['advice'] = '当前规则未覆盖已填写的情况，应核对相应专门条款；这不等于已经发现图纸错误。'
        elif status == 'DATA_INCOMPLETE':
            diagnosis['advice'] = '补齐设计值、单位或有效规范依据后再检查，当前不能作数值结论。'
        legacy = 'INCOMPLETE' if status in ('CONDITIONS_UNCONFIRMED', 'OUT_OF_SCOPE', 'DATA_INCOMPLETE') else 'PASS' if status == 'MEETS_REQUIREMENT' else 'FAIL'
        results.append({'id': row['id'], 'result': legacy, 'status': status, 'label': label, 'tone': tone,
                        'reasons': list(dict.fromkeys(reasons)), 'assumptions': assumptions,
                        'annotation': annotation, 'location': location, **diagnosis})
    counts = {s: sum(r['result'] == s for r in results) for s in ('PASS', 'FAIL', 'INCOMPLETE')}
    status_counts = {s: sum(r['status'] == s for r in results) for s in STATES}
    items = [{'status': s, 'label': label, 'tone': tone, 'count': status_counts[s]}
             for s, (label, tone) in STATES.items() if status_counts[s]]
    speed = conditions.get('design_speed_kmh')
    speed_basis = provenance.get('conditions.design_speed_kmh', {}).get('kind')
    basis_name = {'FILE_DECLARED': '来自文件记录', 'USER_RECORDED': '由使用者填写', 'INFERRED': '程序推断', 'ASSUMED': '模拟假设'}.get(speed_basis, '来源未确认')
    condition_notice = f'设计速度：{fmt(speed)} km/h（{basis_name}）；' if speed is not None else '设计速度未提供；'
    condition_notice += '正常条件：' + {True: '已填写为正常条件', False: '已填写为非正常条件', None: '未确认'}.get(conditions.get('normal_conditions'), '未确认') + '。'
    if mode == 'SIMULATION':
        condition_notice += '本次为模拟演示，数值比较不作为原图结论。'
    elif speed_basis == 'USER_RECORDED':
        condition_notice += '按填写值计算，不表示程序已从图纸独立核实设计速度。'
    return {'version': VERSION, 'scope': 'COURSE_GIVEN_CONDITIONS', 'notice': NOTICE,
            'review_gate_required': False, 'summary': counts, 'status_summary': status_counts,
            'summary_items': items, 'summary_text': ' · '.join(f'{x["label"]} {x["count"]} 项' for x in items),
            'condition_notice': condition_notice, 'legend': LEGEND, 'results': results}
