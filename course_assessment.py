"""Readable diagnoses from frozen reports; original calculations remain unchanged."""
from decimal import Decimal, InvalidOperation
from detail_checks import detail_design_values, display_comparisons

VERSION = 'course-use-2.5'
NOTICE = '按本次设计条件逐项检查。每项列出规范值、差值、采用条件和原文出处。'
STATES = {
    'MEETS_REQUIREMENT': ('达到所用要求', 'good'),
    'BELOW_GENERAL': ('低于一般值', 'warning'),
    'BELOW_LIMIT': ('低于极限值', 'bad'),
    'BELOW_MINIMUM': ('低于最小值', 'bad'),
    'ABOVE_MAXIMUM': ('超过上限', 'bad'),
    'NOT_STRICTLY_ABOVE': ('未大于规定值', 'bad'),
    'NOT_STRICTLY_BELOW': ('未小于规定值', 'bad'),
    'ADVICE_NOT_MET': ('建议值需关注', 'warning'),
    'CONDITIONS_UNCONFIRMED': ('条件未确认', 'pending'),
    'OUT_OF_SCOPE': ('当前条件不适用', 'pending'),
    'DATA_INCOMPLETE': ('数据或依据不足', 'pending'),
}
LEGEND = [
    '达到所用要求：本项数值符合所选规则。',
    '低于一般值：小于正常情况采用值；受限条件下的取值要求见表下注释。',
    '低于极限值 / 最小值、超过上限：越过相应界限，核对输入和适用条件后调整设计。',
    '条件未确认：缺少本项需要的条件或单位，具体缺项在结果上方列出。',
    '建议值需关注：硬性数值要求已达到，建议性取值另列改进提示。',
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
            text += f'{"等于" if value == number(limit["value"]) else "高于"}{limit["label"]} {fmt(limit["value"])} {unit}。受限条件下的采用要求见表注。'
    if general and not limits:
        text += '报告中缺少极限值或受限最小值，请打开规范原表补充核对。'
    if row['metric'] == 'horizontal_radius' and not meets and limits:
        text += '圆曲线极限值按最大超高 i_max 分行。需从设计资料核对最大超高，再选取对应行。'
    advice = '保留本项输入和采用条件，其他指标仍需分别检查。'
    if status == 'BELOW_GENERAL':
        advice = '正常条件按一般值采用；受限情况按表注核对取值依据。'
        if (row.get('source') or {}).get('table') == '8.6.1':
            advice = '正常条件按一般值采用；受限条件下采用极限值，需有技术经济论证记录。'
    elif status in ('BELOW_LIMIT', 'BELOW_MINIMUM', 'ABOVE_MAXIMUM'):
        advice = '先核对图纸标注、单位和适用条件；若输入无误且该条款适用，应调整设计后重新检查。'
    result.update(comparison_status=status, comparison_label=result_label, explanation=text, advice=advice)
    return result


def selected_detail(report, row):
    """Use the chosen detailed branch in the main table; retain basic raw data."""
    design = report.get('input', {})
    item = next((m for m in design.get('measurements', []) if m['id'] == row['id']), {})
    facts = (design.get('detail_settings') or {}).get('facts', {}).get(row['id'], {})
    context = design.get('conditions', {})
    desired = None
    if row['metric'] == 'horizontal_curve_length':
        angle = facts.get('deflection_angle_deg', item.get('deflection_angle_deg'))
        if angle is not None and 0 < angle <= 7: desired = 'small_angle'
    elif row['metric'] == 'min_grade_length' and facts.get('grade_segment_kind', item.get('grade_segment_kind')) == 'RELIEF':
        desired = 'relief_grade'
    elif row['metric'] == 'max_grade' and (facts.get('segment_context') or context.get('segment_context')) == 'TUNNEL':
        desired = 'tunnel_grade'
    elif row['metric'] == 'max_grade' and (facts.get('segment_context') or context.get('segment_context')) == 'BRIDGE':
        desired = 'bridge_grade'
    elif row['metric'] == 'max_grade' and context.get('elevation_m') is not None and context['elevation_m']>=3000:
        desired = 'highland_grade'
    elif row['metric'] in ('crest_radius','sag_radius','vertical_curve_length') and facts.get('restricted') is True:
        desired = 'vertical_limits'
    details = report.get('detail_checks', {}).get('results', [])
    if row['metric']=='horizontal_curve_length':
        exceeded = next((d for d in details if d['item_id']==row['id'] and d['status']=='VIOLATION'
                         and (d['module_id']=='spiral_minimum' or
                              (d['module_id']=='spiral_composition' and d['module_version']>=2))),None)
        if exceeded:
            return exceeded
    if row['metric']=='min_grade_length':
        exceeded = next((d for d in details if d['item_id']==row['id'] and d['module_id']=='maximum_grade_length' and d['status']=='VIOLATION'),None)
        if exceeded:
            return exceeded
    return next((d for d in details
                 if d['module_id'] == desired and d['item_id'] == row['id']
                 and d['status'] not in ('DISABLED','NOT_APPLICABLE','UNAVAILABLE')), None)


def detail_diagnosis(detail):
    comparisons = display_comparisons(detail)
    if detail['module_id'] == 'vertical_limits' and detail.get('selected_level'):
        comparisons = comparisons[1:2] if detail['selected_level'] == 'LIMIT' else comparisons[:1]
    mandatory = [c for c in comparisons if c.get('requirement') not in ('RECOMMENDATION','SCREENING')]
    failed = next((c for c in mandatory if not c['meets']), None)
    status = ('NOT_STRICTLY_ABOVE' if failed['operator'] == '>' else 'NOT_STRICTLY_BELOW' if failed['operator'] == '<'
              else 'ABOVE_MAXIMUM' if failed['operator'] == '<=' else 'BELOW_GENERAL' if '一般值' in failed['name'] else 'BELOW_LIMIT' if detail['module_id'] == 'vertical_limits'
              else 'BELOW_MINIMUM') if failed else 'MEETS_REQUIREMENT' if comparisons else None
    if not failed and detail['status']=='ADVICE_BELOW' and detail.get('hard_status')=='MEETS':
        status = 'ADVICE_NOT_MET'
    if detail['module_id'] == 'vertical_limits' and len(detail['comparisons']) >= 2:
        general, limit = detail['comparisons'][:2]
        if not limit['meets']:
            status = 'BELOW_LIMIT'
        elif detail.get('selected_level') != 'LIMIT' and not general['meets']:
            status = 'BELOW_GENERAL'
    source = detail['source']
    spiral = detail['module_id'] == 'spiral_composition'
    explanation = '；'.join(c['text'] for c in comparisons)
    if not spiral:
        explanation = (detail.get('explanation','') + ' ' + explanation).strip()
    return {'comparison_status':status, 'comparison_label':STATES[status][0] if status else '暂不能比较',
        'explanation':explanation,
        'threshold_text':'；'.join(c['name']+' '+c['operator']+' '+fmt(c['threshold'])+' '+c['unit'] for c in comparisons) or '缺少采用条件',
        'limits':[], 'basis_text':f'JTG D20—2017 {source["table"]}；PDF 第 {source["pdf_page"]} 页 / 印刷第 {source["printed_page"]} 页',
        'source_note':detail['conditions_notice'], 'advice':'按上面的差值和比较方向核对本项。',
        'detail_module_id':detail['module_id'], 'display_title':'两端回旋线参数比' if spiral else detail['module_title'], 'source':source}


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
            if any(p.startswith(('缺少设计值', '单位未知')) for p in hints):
                hints = [p for p in hints if not p.startswith('设计值或单位')]
            speed_missing = any(p.startswith('设计速度未知') for p in hints)
            if speed_missing:
                hints = [p for p in hints if not p.startswith('设计速度未知')]
                if conditions.get('design_speed_kmh') is None:
                    reasons.append('设计速度未填写，无法选择规范表格列。')
                    blockers.append('CONDITIONS_UNCONFIRMED')
                else:
                    reasons.append(f'当前表格没有 {fmt(conditions["design_speed_kmh"])} km/h 这一列，请核对设计速度及适用规范。')
                    blockers.append('OUT_OF_SCOPE')
            if hints or not speed_missing:
                reasons.extend(hints or ['缺少可计算的设计值、单位或对应规则。'])
                blockers.append('DATA_INCOMPLETE')
        if rule and (not rule.get('source_current') or rule.get('effective_state') == 'RETIRED'
                     or rule.get('review_events') and rule['review_events'][-1]['action'] in ('DEACTIVATE', 'REVOKE', 'RETIRE')):
            reasons.append('规则来源已变化或该规则已停用，请更新规则后重算。')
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
        # Course comparisons accept explicitly chosen demonstration conditions.
        # Keep the frozen formal decision separate; missing numbers still block.
        if mode != 'SIMULATION' and row.get('unit_basis', {}).get('kind') in ('INFERRED', 'ASSUMED', 'UNKNOWN'):
            reasons.append('请核实长度或坡度单位后重新计算。')
            blockers.append('CONDITIONS_UNCONFIRMED')
        if rule and mode != 'SIMULATION':
            from rule_check import FACT_NAMES
            for field in rule['body'].get('required_conditions', []):
                if field.startswith('conditions.') and provenance.get(field, {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED'):
                    reasons.append(FACT_NAMES.get(field, field) + '的来源未填写，请补充设计说明或填写依据。')
                    blockers.append('CONDITIONS_UNCONFIRMED')
        diagnosis = numeric_diagnosis(report, row, rule)
        detail = selected_detail(report, row)
        if detail:
            diagnosis = detail_diagnosis(detail)
            diagnosis['design_value_text'] = '\n'.join(
                name + '：' + value for name, value in detail_design_values(detail, row))
            # Detailed applicability replaces the basic branch's exclusions.
            reasons = list(detail['reasons'])
            blockers = ['CONDITIONS_UNCONFIRMED'] if detail['status'] == 'MISSING' else []
            if mode != 'SIMULATION' and row.get('unit_basis', {}).get('kind') in ('INFERRED','ASSUMED','UNKNOWN'):
                reasons.append('请核实长度或坡度单位后重新计算。')
                blockers.append('CONDITIONS_UNCONFIRMED')
            if mode != 'SIMULATION' and '部分采用条件缺少资料来源记录' in detail['conditions_notice']:
                reasons.append('本项采用条件的资料来源尚未记录。')
                blockers.append('CONDITIONS_UNCONFIRMED')
        status = next((s for s in ('DATA_INCOMPLETE', 'OUT_OF_SCOPE', 'CONDITIONS_UNCONFIRMED') if s in blockers), diagnosis['comparison_status'] or 'DATA_INCOMPLETE')
        label, tone = STATES[status]
        if status == 'MEETS_REQUIREMENT':
            label = diagnosis['comparison_label']
        assumptions = []
        source = row.get('design_source', {})
        if source.get('kind') == 'CAD' and source.get('role_basis', {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED'):
            assumptions.append('对象类型按图纸标注和几何关系识别，原始标注如下。')
        annotation = source.get('role_basis', {}).get('evidence_ref', '')
        location = ' / '.join(str(v) for v in [source.get('file_name'), *source.get('entity_path', [])] if v)
        if status == 'CONDITIONS_UNCONFIRMED':
            diagnosis['advice'] = '补齐上面列出的设计条件或单位，再点击“按当前数据检查”。'
        elif status == 'OUT_OF_SCOPE':
            diagnosis['advice'] = '已填写的条件超出当前规则范围，请按对应的专门条款核对。'
        elif status == 'DATA_INCOMPLETE':
            diagnosis['advice'] = '补齐设计值、单位或规范依据后重新检查。'
        legacy = 'INCOMPLETE' if status in ('CONDITIONS_UNCONFIRMED', 'OUT_OF_SCOPE', 'DATA_INCOMPLETE') else 'PASS' if status in ('MEETS_REQUIREMENT','ADVICE_NOT_MET') else 'FAIL'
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
        condition_notice += '本次为模拟演示，按以上条件计算。'
    elif speed_basis == 'USER_RECORDED':
        condition_notice += '设计速度取自本次填写，可对照设计说明核实。'
    if conditions.get('length_unit') in ('m', 'mm'):
        condition_notice += '所选 CAD 单位：' + {'m': '米', 'mm': '毫米'}[conditions['length_unit']] + '。'
    return {'version': VERSION, 'scope': 'COURSE_GIVEN_CONDITIONS', 'notice': NOTICE,
            'review_gate_required': False, 'summary': counts, 'status_summary': status_counts,
            'summary_items': items, 'summary_text': ' · '.join(f'{x["label"]} {x["count"]} 项' for x in items),
            'condition_notice': condition_notice, 'legend': LEGEND, 'results': results,
            'required_actions': required_actions(report, results)}


def required_actions(report, results):
    """One visible list of real blockers, including enabled detailed checks."""
    entries = [(reason, row['id'], bool(row.get('detail_module_id'))) for row in results for reason in row['reasons']]
    entries += [(reason, row['item_id'], True)
                for row in report.get('detail_checks', {}).get('results', [])
                if row['status'] in ('MISSING', 'UNAVAILABLE') for reason in row['reasons']]
    grouped = {}
    for reason, item_id, detail in entries:
        target, label = ('detail-settings', '补充本项参数') if detail else ('conditions-section', '查看设计条件')
        if not detail and any(word in reason for word in ('来源', '资料来源')) and '规范' not in reason:
            target, label = 'condition-note', '填写条件出处'
        elif not detail and '单位' in reason:
            target, label = 'condition-unit', '设置长度单位'
        else:
            for words, field, name in [
                (('设计速度',), 'speed', '设计速度'),
                (('正常条件', '正常情况'), 'normal', '一般值采用条件'),
                (('海拔', '高原'), 'elevation', '海拔'),
                (('冰雪',), 'ice', '冰雪条件'),
                (('路段类型', '普通路段'), 'segment', '路段类型'),
                (('例外',), 'exception', '例外采用条件'),
            ]:
                if any(word in reason for word in words) and (not detail or field in ('speed', 'elevation', 'ice', 'exception')):
                    target, label = 'condition-' + field, '填写' + name
                    break
        # Per-object details open the matching editor rather than a different row.
        object_id = item_id if target == 'detail-settings' else None
        key = (reason, target, object_id)
        if key not in grouped:
            grouped[key] = {'reason': reason, 'target': target, 'label': label,
                            'item_id': object_id, 'affected_items': []}
        if item_id not in grouped[key]['affected_items']:
            grouped[key]['affected_items'].append(item_id)
    return [action | {'count': len(action['affected_items'])} for action in grouped.values()]
