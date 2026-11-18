"""Additional source-bound road details; recommendations stay distinct from limits."""
from copy import deepcopy


def highland_grade(module, item, facts, conditions, parents, value):
    from detail_checks import dec, fmt, bound, calculated, missing, outside, table_value

    p = module['parameters']
    speed = conditions.get('design_speed_kmh')
    altitude = conditions.get('elevation_m')
    if speed is None:
        return missing('填写设计速度。')
    if speed > p['maximum_speed']:
        return outside('8.2.2的高原折减适用于设计速度≤80 km/h。')
    if altitude is None:
        return missing('填写本路段海拔高度（m）。')
    elevation = dec(altitude)
    if elevation < dec(p['minimum_elevation_m']):
        return outside('本路段海拔低于3000m，不采用表8.2.2高原折减。')
    try:
        base, base_binding = table_value(parents['table-8.2.1'], 1, speed)
    except ValueError as error:
        return missing(str(error))
    cells = {(c['row'], c['col']): c for c in parents['table-8.2.2']['cells']}
    candidates = []
    comparisons = []
    bindings = [base_binding]
    for index, band in enumerate(p['bands'], start=1):
        lower = dec(band['lower_m'])
        upper = dec(band['upper_m']) if band.get('upper_m') is not None else None
        if elevation < lower or upper is not None and elevation > upper:
            continue
        cell = cells[1, index]
        reduction = dec(cell['resolved_value'])
        limit = max(dec(p['floor_percent']), base - reduction)
        label = cells[0, index]['resolved_value']
        comparison = bound(abs(dec(value)), '<=', limit, '%', '高原纵坡上限（'+label+'m）')
        comparison['requirement'] = 'MANDATORY'
        comparisons.append(comparison)
        bindings.append({'entry_id': 'table-8.2.2', 'range_cell': deepcopy(cells[0, index]), 'value_cell': deepcopy(cell)})
        candidates.append({'range': label, 'reduction_percentage_points': str(reduction),
                           'base_percent': str(base), 'maximum_percent': str(limit)})
    if not candidates:
        return missing('海拔高度没有对应的已登记折减区间。')
    explanation = f'海拔 {fmt(elevation)} m，设计速度 {speed} km/h；表8.2.1基础上限 {fmt(base)}%。'
    explanation += '；'.join(f'{c["range"]}m：减{fmt(c["reduction_percentage_points"])}个百分点，采用上限{fmt(c["maximum_percent"])}%' for c in candidates)
    explanation += '。折减后小于4%时采用4%；不是把原纵坡乘以折减比例。'
    answer = calculated(comparisons, explanation, bindings)
    answer['altitude_candidates'] = candidates
    reasons = []
    if len(candidates) > 1:
        answer['explanation'] += '原表相邻区间共享此海拔端点，现同时列出两行结果。'
        if len({c['meets'] for c in comparisons}) > 1:
            reasons.append('两种区间取值产生不同结论；补充该边界海拔的设计采用依据。')
        elif all(c['meets'] for c in comparisons):
            answer['explanation'] += '两种取值均满足，不依赖端点归列。'
        else:
            answer['explanation'] += '两种取值均超出，不依赖端点归列。'
    if conditions.get('icy_snow_region') is not False:
        reasons.append('本分支未叠加冰雪地区的专门纵坡要求；请补充冰雪条件及采用依据。')
    if conditions.get('approved_exception') is not False:
        reasons.append('确认是否采用经论证的特殊纵坡；本分支仅计算未放宽的基础折减值。')
    if reasons:
        answer.update(status='MISSING', reasons=reasons)
    return answer


def bridge_grade(module, item, facts, conditions, parents, value):
    from detail_checks import dec, fmt, bound, calculated, missing, outside, table_value

    context = facts.get('segment_context') or conditions.get('segment_context')
    if context in ('OPEN_ROAD', 'TUNNEL'):
        return outside('本分支用于桥上及桥头引道路段。')
    if context != 'BRIDGE':
        return missing('明确本项是否位于桥上或桥头引道。')
    part = facts.get('bridge_part')
    busy = facts.get('mixed_traffic_busy')
    scale = facts.get('bridge_scale')
    if part not in ('MAIN', 'APPROACH'):
        return missing('选择桥上或桥头引道。')
    if busy is None:
        return missing('明确是否位于城镇混合交通繁忙处。')
    if part == 'MAIN' and scale not in ('LARGE_MEDIUM', 'OTHER'):
        return missing('明确桥梁属于大中桥还是小桥等其他类型。')
    speed = conditions.get('design_speed_kmh')
    try:
        base, base_binding = table_value(parents['table-8.2.1'], 1, speed)
    except ValueError as error:
        return missing(str(error))
    p = module['parameters']
    comparisons = [bound(abs(dec(value)), '<=', base, '%', '路线基础最大纵坡')]
    comparisons[0]['requirement'] = 'MANDATORY'
    bindings = [base_binding]
    reasons = []
    explanation = '桥梁及引道仍受路线基础指标约束；桥梁建议值不会放宽路线最大纵坡。'
    altitude = conditions.get('elevation_m')
    if speed == p['fourth_class_speed'] and altitude is not None and dec(altitude) >= dec(p['fourth_class_altitude_m']):
        comparison = bound(abs(dec(value)), '<=', p['fourth_class_max'], '%', '四级公路海拔2000m以上最大纵坡')
        comparison['requirement'] = 'MANDATORY'
        comparisons.append(comparison)
        explanation += '表2.1.4中20 km/h仅对应四级公路；海拔≥2000m时另受8%的最大纵坡限制。'
    if speed <= p['highland']['maximum_speed']:
        if altitude is None:
            reasons.append('填写海拔高度，以确定是否还需叠加高原折减。')
        elif dec(altitude) >= dec(p['highland']['minimum_elevation_m']):
            highland = highland_grade({'parameters': p['highland']}, item, facts, conditions, parents, value)
            comparisons.extend(highland['comparisons'])
            bindings.extend(highland.get('cell_bindings', []))
            reasons.extend(highland['reasons'])
            explanation += highland.get('explanation', '')
    recommendation = None
    if part == 'APPROACH':
        recommendation = p['approach_recommended_max']
    elif scale == 'LARGE_MEDIUM':
        recommendation = p['main_recommended_max']
    else:
        explanation += '小桥纵坡随路线设计，不套用大中桥4%的建议值。'
    if recommendation is not None:
        comparison = bound(abs(dec(value)), '<=', recommendation, '%', '桥头引道建议纵坡' if part == 'APPROACH' else '大中桥建议纵坡')
        comparison['requirement'] = 'RECOMMENDATION'
        comparisons.append(comparison)
        explanation += f'本项不宜大于{fmt(recommendation)}%；这是建议值。'
    if busy:
        comparison = bound(abs(dec(value)), '<=', p['busy_max'], '%', '城镇混合交通繁忙处纵坡')
        comparison['requirement'] = 'MANDATORY'
        comparisons.append(comparison)
        explanation += f'城镇混合交通繁忙处，桥上和桥头引道均不得大于{fmt(p["busy_max"])}%。'
    if conditions.get('icy_snow_region') is not False:
        reasons.append('易结冰、积雪桥梁的桥上纵坡宜适当减小；原文没有固定折减数值，需补充该项设计取值。')
    if conditions.get('approved_exception') is not False:
        reasons.append('明确是否采用经论证的特殊纵坡；本项保留未放宽的路线基础上限。')
    answer = calculated(comparisons, explanation, bindings)
    hard = [c for c in comparisons if c['requirement'] == 'MANDATORY']
    advice = [c for c in comparisons if c['requirement'] == 'RECOMMENDATION']
    answer['hard_status'] = 'MEETS' if all(c['meets'] for c in hard) else 'VIOLATION'
    if reasons:
        answer.update(status='MISSING', hard_status='MISSING', reasons=list(dict.fromkeys(reasons)))
    elif answer['hard_status'] == 'VIOLATION':
        answer['status'] = 'VIOLATION'
    elif advice:
        answer['status'] = 'ADVICE_MET' if all(c['meets'] for c in advice) else 'ADVICE_BELOW'
    else:
        answer['status'] = 'MEETS'
    return answer


def visual_vertical(module, item, facts, conditions, parents, value):
    from detail_checks import fmt, bound, calculated, missing, outside

    speed = conditions.get('design_speed_kmh')
    p = module['parameters']
    if speed is None:
        return missing('填写设计速度。')
    if speed < min(p['speeds']):
        return outside('9.3.4第1款的视觉竖曲线建议用于设计速度≥60 km/h。')
    if speed not in p['speeds']:
        return missing('表9.3.4没有该设计速度的列，未进行插值。')
    if item['metric'] not in p['radii']:
        return outside('本分支只比较凸形或凹形竖曲线半径。')
    limit = p['radii'][item['metric']][p['speeds'].index(speed)]
    comparison = bound(value, '>=', limit, 'm', '视觉竖曲线建议半径')
    comparison['requirement'] = 'RECOMMENDATION'
    answer = calculated([comparison], f'有条件时宜采用不小于 {fmt(limit)} m 的视觉竖曲线半径；本项作为设计优化建议，不替代表8.6.1的一般值或极限值。')
    answer['status'] = 'ADVICE_MET' if comparison['meets'] else 'ADVICE_BELOW'
    answer['table_location'] = {'table': '9.3.4', 'pdf_page': 58, 'printed_page': '48',
                               'binding_kind': 'PAGE_IMAGE_TRANSCRIPTION'}
    return answer
