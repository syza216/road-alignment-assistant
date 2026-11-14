"""A narrow general-radius check; candidate rules never issue final verdicts."""
import math
import json
from hashlib import sha256


def content_digest(card):
    content = {k:v for k,v in card.items() if k not in ('state','human_review')}
    return sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False).encode()).hexdigest()


def validate_rule(card):
    if card.get('parameter') != 'circular_curve_radius' or card.get('comparator') != '>=' or card.get('unit') != 'm':
        raise ValueError('规则参数、单位或比较方式不受支持。')
    if card.get('basis') != 'general_normal_conditions':
        raise ValueError('本版仅支持正常情况下的一般值核对。')
    source = card['source']
    if (len(source['sha256']) != 64 or not source.get('clause') or not source.get('table')
            or source.get('pdf_page',0) < 1 or not source.get('printed_page')):
        raise ValueError('规则来源或页码不完整。')
    if not card.get('limitations') or not card.get('applicability'):
        raise ValueError('缺少适用条件和限制。')
    for speed, threshold in card['thresholds_m_by_speed_kmh'].items():
        if int(speed) <= 0 or isinstance(threshold,bool) or not math.isfinite(threshold) or threshold <= 0:
            raise ValueError('规则阈值无效。')
    if card.get('state') not in ('UNVERIFIED','VERIFIED'):
        raise ValueError('规则审核状态无效。')
    review = card.get('human_review')
    if card['state'] == 'VERIFIED' and (not isinstance(review,dict) or not all(review.get(k) for k in ('reviewer','reviewed_at','confirmed_source_sha256','confirmed_content_sha256'))):
        raise ValueError('VERIFIED 规则缺少真实的审核记录。')
    if card['state'] == 'VERIFIED' and (card['human_review']['confirmed_source_sha256'] != source['sha256']
            or card['human_review']['confirmed_content_sha256'] != content_digest(card)):
        raise ValueError('规则内容或来源与审核记录不一致。')


def evaluate_curve(curve, card, speed, *, mode='scenario', unit_confirmed=False,
                   role_confirmed=False, normal_conditions_confirmed=False):
    reasons = []
    threshold = None
    try:
        validate_rule(card)
    except (ValueError,KeyError,TypeError,OverflowError):
        reasons.append('候选规则结构或来源不完整。')
    else:
        if card['state'] != 'VERIFIED':
            reasons.append('规则仍为 UNVERIFIED，尚无人工审核记录。')
        if speed is None:
            reasons.append('缺少设计速度，不能选择表格列。')
        else:
            threshold = card['thresholds_m_by_speed_kmh'].get(str(speed))
            if threshold is None:
                reasons.append('该设计速度未包含在本规则中。')
    radius = curve.get('radius_m_inferred')
    if isinstance(radius,bool) or not isinstance(radius,(int,float)) or not math.isfinite(radius) or radius <= 0:
        reasons.append('没有可用的米制半径。'); radius = None
    if mode != 'confirmed':
        reasons.append('当前为假设条件演示，未确认本项目真实设计条件。')
    if not unit_confirmed:
        reasons.append('米制为证据推断，尚未记录人工确认。')
    if not role_confirmed:
        reasons.append('中心线用途尚未记录人工确认。')
    if not normal_conditions_confirmed:
        reasons.append('尚未确认适用正常情况下的一般值。')
    calculation = None
    if radius is not None and threshold is not None:
        meets = radius >= threshold
        calculation = {'radius_m':radius, 'threshold_m':threshold, 'comparator':'>=',
                       'difference_m':radius-threshold,
                       'relation':'EQUAL' if radius == threshold else 'ABOVE' if meets else 'BELOW',
                       'outcome':'MEETS_GENERAL_VALUE' if meets else 'BELOW_GENERAL_VALUE',
                       'label':'达到一般值' if meets else '低于一般值',
                       'is_formal_conclusion':not reasons}
    return {'curve_id':curve.get('curve_id'), 'handle':curve.get('handle'),
            'layer':curve.get('layer'), 'rule_id':card.get('rule_id'),
            'rule_state':card.get('state','UNVERIFIED'),
            'result':'NEEDS_REVIEW' if reasons else 'PASS' if calculation['outcome']=='MEETS_GENERAL_VALUE' else 'FAIL',
            'review_reasons':reasons, 'conditional_calculation':calculation,
            'scope':'仅核对表 7.3.2 正常情况下的圆曲线半径一般值；低于一般值需另核极限值及适用条件，不能直接据此判定违法或整条道路不合规。',
            'source':card.get('source')}
