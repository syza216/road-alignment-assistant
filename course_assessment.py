"""Course-use decisions derived from immutable reports, without inventing review events."""

VERSION = 'course-use-1'
NOTICE = '结果对应本次参数、设计条件和所列规则范围。模拟条件与来源信息随报告保存。'


def assess(report):
    rules = {(r['rule_id'], r['version']): r for r in report.get('rule_snapshot', [])}
    results = []
    for row in report['results']:
        binding = row.get('rule_binding')
        rule = rules.get((binding['rule_id'], binding['version'])) if binding else None
        ref = row.get('reference_comparison')
        reasons = []
        if not rule or not ref:
            hints = [p for p in row.get('pending', []) if p.startswith(('缺少设计值', '单位未知', '设计值或单位', '设计速度未知', '本指标没有', '规则与当前规范'))]
            reasons.extend(hints or ['缺少可计算的设计值、单位、设计速度或对应规则。'])
        if rule and not rule.get('source_current'):
            reasons.append('规则来源版本不一致，请更新资料。')
        if rule and rule.get('effective_state') == 'RETIRED':
            reasons.append('此规则已停用，请使用有效版本。')
        # Explicit withdrawal remains effective; absence of a review is not a course gate.
        if rule and rule.get('review_events') and rule['review_events'][-1]['action'] in ('DEACTIVATE', 'REVOKE', 'RETIRE'):
            reasons.append('此规则已被明确暂停或撤回。')
        applicability = row.get('applicability')
        if applicability and applicability['result'] != 'TRUE':
            reasons.extend(p for p in row.get('pending', []) if p.startswith(('条件未知', '条件不满足', '可替代条件')))
            if not reasons:
                reasons.append('当前条件不满足此规则的采用范围。')
        elif not applicability and row.get('outcome') == 'NEEDS_REVIEW':
            reasons.append('旧报告未记录完整采用条件，请重新检查。')
        state = 'INCOMPLETE' if reasons else 'PASS' if ref['meets_base_value'] else 'FAIL'
        assumptions = []
        if report.get('mode', report.get('input', {}).get('mode')) == 'SIMULATION':
            assumptions.append('采用本次模拟条件')
        if row.get('unit_basis', {}).get('kind') in ('INFERRED', 'ASSUMED'):
            assumptions.append('单位按本次推断或假设计算')
        source = row.get('design_source', {})
        if source.get('kind') == 'CAD' and source.get('role_basis', {}).get('kind') not in ('FILE_DECLARED', 'USER_RECORDED'):
            assumptions.append('按所选CAD对象计算，未独立确认中心线用途')
        results.append({'id': row['id'], 'result': state, 'reasons': list(dict.fromkeys(reasons)), 'assumptions': assumptions})
    counts = {s: sum(r['result'] == s for r in results) for s in ('PASS', 'FAIL', 'INCOMPLETE')}
    return {'version': VERSION, 'scope': 'COURSE_GIVEN_CONDITIONS', 'notice': NOTICE,
            'review_gate_required': False, 'summary': counts, 'results': results}
