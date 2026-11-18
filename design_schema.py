"""Versioned design data. Normalization is local and never grants approval."""
from decimal import Decimal
from hashlib import sha256
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from course_rules import Conditions
from detail_schema import DetailSettings

NORMALIZER_VERSION = 'm0-1'
METRICS = {
    'horizontal_radius': '圆曲线半径一般值',
    'horizontal_curve_length': '平曲线最小长度一般值',
    'max_grade': '最大纵坡基础表值',
    'min_grade_length': '最小坡长',
    'crest_radius': '凸形竖曲线半径一般值',
    'sag_radius': '凹形竖曲线半径一般值',
    'vertical_curve_length': '竖曲线最小长度一般值',
}
KINDS = ('UNKNOWN', 'FILE_DECLARED', 'USER_RECORDED', 'INFERRED', 'ASSUMED')


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class FactBasis(StrictModel):
    kind: Literal['UNKNOWN', 'FILE_DECLARED', 'USER_RECORDED', 'INFERRED', 'ASSUMED'] = 'UNKNOWN'
    evidence_ref: str | None = Field(default=None, max_length=1200)

    @model_validator(mode='after')
    def reference_required(self):
        if self.kind != 'UNKNOWN' and not (self.evidence_ref or '').strip():
            raise ValueError('已知来源必须填写依据；来源记录不等于独立复核。')
        return self


class DesignConditions(Conditions):
    length_unit: Literal['m', 'mm', 'UNKNOWN'] = 'UNKNOWN'


class MeasurementSource(StrictModel):
    kind: Literal['JSON', 'CSV', 'CAD', 'USER_INPUT', 'SPREADSHEET']
    file_name: str = Field(min_length=1, max_length=180)
    sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    row: int | None = Field(default=None, ge=1)
    entity_path: list[str] = Field(default_factory=list, max_length=16)
    role_basis: FactBasis = Field(default_factory=FactBasis)

    @model_validator(mode='after')
    def traceable(self):
        if self.kind == 'CAD' and (not self.entity_path or any(not h.strip() or len(h) > 100 for h in self.entity_path)):
            raise ValueError('CAD测量项必须保留对象路径。')
        if self.kind == 'CSV' and self.row is None:
            raise ValueError('CSV测量项必须保留原始行号。')
        if self.kind == 'SPREADSHEET' and (self.row is None or not self.sha256
                or self.role_basis.kind == 'UNKNOWN'):
            raise ValueError('表格测量项必须保留文件摘要、行号及工作表/单元格依据。')
        return self


class DesignMeasurement(StrictModel):
    id: str = Field(min_length=1, max_length=60, pattern=r'^[\w.-]+$')
    metric: str = Field(min_length=1, max_length=60)
    value: float | None = Field(default=None, ge=-1e8, le=1e8, allow_inf_nan=False)
    unit: Literal['m', 'mm', '%', 'ratio', 'UNKNOWN'] = 'UNKNOWN'
    unit_basis: FactBasis = Field(default_factory=FactBasis)
    source: MeasurementSource
    deflection_angle_deg: float | None = Field(default=None, ge=0, le=180, allow_inf_nan=False)
    includes_transitions: bool | None = None
    grade_segment_kind: Literal['ORDINARY','RELIEF','UNKNOWN'] | None = None

    @model_validator(mode='after')
    def valid_value(self):
        if self.grade_segment_kind is not None and self.metric!='min_grade_length':
            raise ValueError('坡段类别仅用于最小坡长指标。')
        if self.unit != 'UNKNOWN' and self.unit_basis.kind == 'UNKNOWN':
            raise ValueError('已填写单位时必须记录单位来源。')
        if self.unit == 'UNKNOWN' and self.unit_basis.kind != 'UNKNOWN':
            raise ValueError('未知单位的来源状态也应为UNKNOWN。')
        if self.value is not None and self.metric in METRICS and self.metric != 'max_grade' and self.value <= 0:
            raise ValueError('半径和长度必须大于0；缺失值请填null。')
        if self.metric == 'max_grade' and self.unit not in ('%', 'ratio', 'UNKNOWN'):
            raise ValueError('坡度只接受%或ratio，不能使用长度单位。')
        if self.metric in METRICS and self.metric != 'max_grade' and self.unit not in ('m', 'mm', 'UNKNOWN'):
            raise ValueError('半径和长度只接受m或mm。')
        return self


def known(value):
    return value is not None and value != 'UNKNOWN'


class DesignData(StrictModel):
    schema_version: Literal[2] = 2
    case_id: str = Field(min_length=1, max_length=80, pattern=r'^[\w.-]+$')
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=1200)
    mode: Literal['SIMULATION', 'ACTUAL']
    conditions: DesignConditions
    provenance: dict[str, FactBasis] = Field(default_factory=dict)
    measurements: list[DesignMeasurement] = Field(min_length=1, max_length=200)
    detail_settings: DetailSettings | None = None

    @model_validator(mode='after')
    def complete_sources(self):
        ids = [m.id for m in self.measurements]
        if len(ids) != len(set(ids)):
            raise ValueError('测量项编号重复。')
        if self.detail_settings and set(self.detail_settings.facts) - set(ids):
            raise ValueError('细则参数引用了不存在的测量项。')
        fields = self.conditions.model_dump()
        allowed = {'conditions.' + k for k in fields}
        if set(self.provenance) - allowed:
            raise ValueError('provenance只接受已定义的conditions字段路径。')
        for name, value in fields.items():
            basis = self.provenance.get('conditions.' + name, FactBasis())
            if known(value) and basis.kind == 'UNKNOWN':
                raise ValueError('条件 ' + name + ' 已有值但没有来源。')
            if not known(value) and basis.kind != 'UNKNOWN':
                raise ValueError('未知条件 ' + name + ' 不能标为已知来源。')
        bases = list(self.provenance.values()) + [b for m in self.measurements for b in (m.unit_basis, m.source.role_basis)]
        if self.mode == 'ACTUAL' and any(b.kind == 'ASSUMED' for b in bases):
            raise ValueError('实际数据不能包含教学假设；请保留模拟模式或明确重新记录依据。')
        return self


def normalize_design(data):
    design = data if isinstance(data, DesignData) else DesignData.model_validate(data)
    canonical = design.model_dump()
    if canonical['detail_settings'] is None:
        canonical.pop('detail_settings')
    else:
        # New optional detail fields must not alter previously stored inputs.
        canonical['detail_settings']['facts'] = {identity: fields.model_dump(exclude_unset=True)
                                                for identity, fields in design.detail_settings.facts.items()}
    # Preserve exact old canonical records when the optional M4 field is absent.
    has_m4=any(m['grade_segment_kind'] is not None for m in canonical['measurements'])
    for item in canonical['measurements']:
        if item['grade_segment_kind'] is None:item.pop('grade_segment_kind')
    # Unknown facts are explicit; missing provenance keys have the same meaning.
    for name, value in canonical['conditions'].items():
        canonical['provenance'].setdefault('conditions.' + name, FactBasis().model_dump())
    rows, issues = [], []
    for item in design.measurements:
        unit, factor, number = 'UNKNOWN', None, None
        pending = []
        if item.value is None:
            pending.append('缺少设计值')
        if item.unit == 'UNKNOWN':
            pending.append('单位未知，未作换算')
        else:
            factor = Decimal('0.001') if item.unit == 'mm' else Decimal('100') if item.unit == 'ratio' else Decimal('1')
            unit = '%' if item.unit in ('%', 'ratio') else 'm'
            if item.value is not None:
                number = float(Decimal(str(item.value)) * factor)
        if item.metric not in METRICS:
            pending.append('当前规则未覆盖此指标')
        if item.source.kind == 'CAD' and item.source.role_basis.kind not in ('USER_RECORDED', 'FILE_DECLARED'):
            pending.append('CAD对象用途尚无明确人工记录')
        if item.unit_basis.kind == 'INFERRED':
            pending.append('单位来自程序推断，正式使用仍需复核')
        if item.grade_segment_kind in ('ORDINARY','RELIEF') and item.source.role_basis.kind not in ('USER_RECORDED','FILE_DECLARED'):
            pending.append('坡段类别缺少明确文件或使用者依据')
        rows.append({'id': item.id, 'metric': item.metric, 'raw_value': item.value,
                     'raw_unit': item.unit, 'value': number, 'unit': unit,
                     'factor': float(factor) if factor is not None else None,
                     'unit_basis': item.unit_basis.model_dump(), 'source': item.source.model_dump(),
                     'pending': pending})
        issues.extend({'path': 'measurements.' + item.id, 'message': p} for p in pending)
    for name, value in canonical['conditions'].items():
        if not known(value):
            issues.append({'path': 'conditions.' + name, 'message': '条件未知'})
    body = {'design': canonical, 'normalized_measurements': rows,
            'normalizer_version': 'm4-1' if has_m4 else NORMALIZER_VERSION}
    return {**body, 'content_sha256': digest(body), 'issues': issues,
            'formal_result': 'NEEDS_REVIEW'}


def course_input(normalized):
    """Adapter to the existing numerical calculator; its rules stay unverified."""
    design = normalized['design']
    originals = {m['id']: m for m in design['measurements']}
    return {'schema_version': 1, 'title': design['title'], 'simulated': True,
            'description': design['description'],
            'conditions': {k: v for k, v in design['conditions'].items() if k != 'length_unit'},
            'measurements': [{'id': row['id'], 'metric': row['metric'], 'value': row['value'],
                              'unit': row['unit'],
                              'deflection_angle_deg': originals[row['id']]['deflection_angle_deg'],
                              'includes_transitions': originals[row['id']]['includes_transitions']}
                             for row in normalized['normalized_measurements']]}
