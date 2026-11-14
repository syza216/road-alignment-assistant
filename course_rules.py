"""Explicitly simulated horizontal/vertical design-data checks, never approval."""
from pathlib import Path
from hashlib import sha256
import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from runtime_paths import RUNTIME
from evidence_search import fingerprint

LAB = RUNTIME / 'course-lab'


class Conditions(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    design_speed_kmh: int | None = Field(default=None, ge=1, le=200)
    normal_conditions: bool | None = None
    elevation_m: float | None = Field(default=None, ge=-500, le=9000, allow_inf_nan=False)
    icy_snow_region: bool | None = None
    segment_context: Literal['OPEN_ROAD', 'BRIDGE', 'TUNNEL', 'UNKNOWN'] = 'UNKNOWN'
    approved_exception: bool | None = None


class Measurement(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(min_length=1, max_length=60, pattern=r'^[\w.-]+$')
    metric: str = Field(min_length=1, max_length=60)
    value: float | None = Field(default=None, ge=-1e8, le=1e8, allow_inf_nan=False)
    unit: Literal['m', 'mm', '%', 'UNKNOWN'] = 'UNKNOWN'
    deflection_angle_deg: float | None = Field(default=None, ge=0, le=180, allow_inf_nan=False)
    includes_transitions: bool | None = None


class DesignCase(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=120)
    simulated: Literal[True]
    description: str = Field(default='', max_length=1200)
    conditions: Conditions
    measurements: list[Measurement] = Field(min_length=1, max_length=200)

    @model_validator(mode='after')
    def unique_ids(self):
        ids = [m.id for m in self.measurements]
        if len(ids) != len(set(ids)):
            raise ValueError('数据项编号不能重复。')
        return self


def load_catalog():
    catalog = json.loads((LAB / 'catalog-v1.json').read_text(encoding='utf-8'))
    if catalog.get('schema_version') != 1 or not catalog.get('rules'):
        raise ValueError('课程候选规则目录不完整。')
    for metric, rule in catalog['rules'].items():
        if (rule['metric'] != metric or rule['comparator'] not in ('>=', '<=')
                or rule['unit'] not in ('m', '%') or rule['state'] != 'UNVERIFIED'
                or not rule.get('scope') or not rule.get('note_id')
                or not rule['source'].get('printed_page') or rule['source']['pdf_page'] < 1):
            raise ValueError('课程候选规则的来源、状态或比较方式无效。')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
               for v in rule['thresholds'].values()):
            raise ValueError('课程规则阈值无效。')
    return catalog


def source_intact(catalog):
    try:
        registration = json.loads((RUNTIME / 'review-source.json').read_text(encoding='utf-8'))
        p = Path(registration['standard_source_file'])
        return sha256(p.read_bytes()).hexdigest() == catalog['source_sha256']
    except (OSError, ValueError, KeyError):
        return False


def check_case(case, catalog, *, source_ok=True):
    if not isinstance(case, DesignCase):
        case = DesignCase.model_validate(case)
    conditions = case.conditions
    results = []
    for item in case.measurements:
        rule = catalog['rules'].get(item.metric)
        reasons, threshold, normalized = [], None, None
        if not source_ok:
            reasons.append('登记的原规范文件缺失或摘要已变化。')
        if rule is None:
            reasons.append('这类指标尚无已实现的候选规则。')
        else:
            speed = conditions.design_speed_kmh
            threshold = rule['thresholds'].get(str(speed)) if speed is not None else None
            if threshold is None:
                reasons.append('设计速度未知，或不在本候选表格的列中。')
            if conditions.normal_conditions is not True:
                reasons.append('本实验仅实现正常条件的一般值/基础值。')
            if item.value is None:
                reasons.append('缺少设计值。')
            elif rule['unit'] == 'm' and item.unit in ('m', 'mm'):
                normalized = item.value / (1000 if item.unit == 'mm' else 1)
                if normalized <= 0:
                    reasons.append('长度或半径必须为正数。')
            elif rule['unit'] == '%' and item.unit == '%':
                normalized = abs(item.value)
            else:
                reasons.append('单位未知或与本指标不匹配。')
            if item.metric == 'horizontal_curve_length':
                if item.deflection_angle_deg is None or item.deflection_angle_deg <= 7:
                    reasons.append('转角未知或不大于7°，需另用7.8.2小转角规则。')
                if item.includes_transitions is not True:
                    reasons.append('平曲线长度应包括缓和曲线，不能用单个圆弧长度代替。')
            if item.metric == 'max_grade':
                if conditions.elevation_m is None or conditions.elevation_m >= 2000:
                    reasons.append('海拔未知或达到2000m工具边界，需核对高原及特殊条件。')
                if conditions.icy_snow_region is not False:
                    reasons.append('冰雪地区条件未知或成立，需另核限制。')
                if conditions.segment_context != 'OPEN_ROAD':
                    reasons.append('桥隧或未知路段需另核专门的纵坡规定。')
                if conditions.approved_exception is not False:
                    reasons.append('是否采用经论证的例外未知，当前只核对基础表值。')
        calculation = None
        outcome = 'NEEDS_REVIEW'
        if not reasons:
            meets = normalized >= threshold if rule['comparator'] == '>=' else normalized <= threshold
            outcome = 'MEETS' if meets else 'BELOW_MIN' if rule['comparator'] == '>=' else 'ABOVE_MAX'
            calculation = {'value': normalized, 'threshold': threshold, 'unit': rule['unit'],
                           'comparator': rule['comparator'], 'difference': normalized - threshold,
                           'outcome': outcome, 'is_formal_conclusion': False}
        results.append({'id': item.id, 'metric': item.metric,
                        'title': rule['title'] if rule else item.metric,
                        'input_value': item.value, 'input_unit': item.unit,
                        'outcome': outcome, 'calculation': calculation,
                        'pending': reasons, 'formal_result': 'NEEDS_REVIEW', 'rule_state': 'UNVERIFIED',
                        'source': rule['source'] if rule else None,
                        'scope': rule['scope'] if rule else '当前不支持此指标。'})
    return {'report_type': 'SIMULATED_MULTI_METRIC_CHECK', 'schema_version': 1,
            'title': case.title, 'input': case.model_dump(), 'catalog_sha256': fingerprint(catalog),
            'source_integrity': source_ok, 'formal_result': 'NEEDS_REVIEW',
            'scope_notice': '这是显式给定条件的课程仿真。所有规则由助手整理、待独立人工复核；单项一般值比较不代表整条路线合规。',
            'summary': {'total': len(results), 'meets': sum(r['outcome'] == 'MEETS' for r in results),
                        'outside': sum(r['outcome'] in ('BELOW_MIN', 'ABOVE_MAX') for r in results),
                        'needs_review': sum(r['outcome'] == 'NEEDS_REVIEW' for r in results)},
            'results': results}
