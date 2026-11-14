"""M4 declarative rule contract. No expressions, executable code or model decisions."""
import math
from typing import Any,Literal
from pydantic import BaseModel,ConfigDict,Field,model_validator

FIELDS={'conditions.normal_conditions','conditions.elevation_m','conditions.icy_snow_region',
        'conditions.segment_context','conditions.approved_exception','measurement.deflection_angle_deg',
        'measurement.includes_transitions','measurement.grade_segment_kind'}
METRICS=('horizontal_radius','horizontal_curve_length','max_grade','min_grade_length','crest_radius','sag_radius','vertical_curve_length')

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)

class Atom(Strict):
    field:str
    op:Literal['eq','gt','gte','lt','lte','in']
    value:Any
    reason:str=Field(min_length=1,max_length=500)
    source_entry_ids:list[str]=Field(min_length=1,max_length=16)
    kind:Literal['NORMATIVE','CONSERVATIVE_SCOPE']='CONSERVATIVE_SCOPE'

    @model_validator(mode='after')
    def whitelist(self):
        if self.field not in FIELDS:raise ValueError('采用条件字段不在白名单内。')
        scalar=lambda v:isinstance(v,(bool,str,int,float)) and not isinstance(v,(dict,list)) and not (isinstance(v,float) and not math.isfinite(v))
        if self.op=='in':
            if not isinstance(self.value,list) or not self.value or len(self.value)>20 or not all(scalar(v) for v in self.value):raise ValueError('in条件需要有限的标量列表。')
        elif not scalar(self.value):raise ValueError('采用条件只能使用有限标量。')
        values=self.value if self.op=='in' else [self.value]
        if self.field in ('conditions.normal_conditions','conditions.icy_snow_region','conditions.approved_exception','measurement.includes_transitions'):
            if any(type(v) is not bool for v in values):raise ValueError('布尔条件必须使用true或false。')
        elif self.field in ('conditions.segment_context','measurement.grade_segment_kind'):
            if any(type(v) is not str for v in values):raise ValueError('类别条件必须使用明确类别字符串。')
        elif any(isinstance(v,bool) or not isinstance(v,(int,float)) for v in values):raise ValueError('数值字段需要数值条件。')
        if self.op in ('gt','gte','lt','lte') and (isinstance(self.value,bool) or not isinstance(self.value,(int,float))):raise ValueError('数值条件需要数值。')
        return self

class Applicability(Strict):
    all:list[Atom]=Field(min_length=1,max_length=20)
    any:list[Atom]=Field(default_factory=list,max_length=20)

class Cell(Strict):
    entry_id:str
    row:int=Field(ge=0,le=500)
    col:int=Field(ge=0,le=100)
    raw_value:str|None
    resolved_value:str|None
    inherited_from:list[int]|None

class Threshold(Strict):
    speed_kmh:int=Field(ge=1,le=200)
    value:float=Field(gt=0,allow_inf_nan=False)
    value_cell:Cell
    speed_cell:Cell
    label_cells:list[Cell]=Field(min_length=1,max_length=4)

class RuleBody(Strict):
    schema_version:Literal[1]=1
    rule_id:str=Field(pattern=r'^(?:jtg-d20-2017|demo-road-001)\.[a-z_]+$')
    metric:Literal['horizontal_radius','horizontal_curve_length','max_grade','min_grade_length','crest_radius','sag_radius','vertical_curve_length']
    title:str=Field(min_length=1,max_length=160)
    level:Literal['GENERAL','BASIC','MINIMUM']
    comparator:Literal['>=','<=']
    unit:Literal['m','%']
    scope:str=Field(min_length=1,max_length=1800)
    limitations:list[str]=Field(min_length=1,max_length=12)
    applicability:Applicability
    required_conditions:list[str]=Field(min_length=1,max_length=24)
    document_id:str=Field(pattern=r'^doc-[0-9a-f]{24}$')
    document_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    chunks_revision:str=Field(pattern=r'^[0-9a-f]{64}$')
    table_entry_id:str
    table_parent_id:str
    source_entry_ids:list[str]=Field(min_length=1,max_length=32)
    source_chunk_ids:list[str]=Field(min_length=1,max_length=64)
    source_locations:list[dict[str,Any]]=Field(min_length=1,max_length=64)
    thresholds:list[Threshold]=Field(min_length=1,max_length=20)
    revision_note:str=Field(default='',max_length=1200)

    @model_validator(mode='after')
    def coherent(self):
        if self.rule_id not in ('jtg-d20-2017.'+self.metric,'demo-road-001.'+self.metric):raise ValueError('规则编号与指标不一致。')
        if len({t.speed_kmh for t in self.thresholds})!=len(self.thresholds):raise ValueError('速度列重复。')
        if len(set(self.source_entry_ids))!=len(self.source_entry_ids) or len(set(self.source_chunk_ids))!=len(self.source_chunk_ids):raise ValueError('来源编号重复。')
        atoms=self.applicability.all+self.applicability.any
        expected={a.field for a in atoms}|{'conditions.design_speed_kmh','measurement.value','measurement.unit'}
        if set(self.required_conditions)!=expected or len(expected)!=len(self.required_conditions):raise ValueError('必需条件与采用条件不一致。')
        if any(not set(a.source_entry_ids)<=set(self.source_entry_ids) for a in atoms):raise ValueError('采用条件缺少绑定条款。')
        if self.metric=='max_grade':
            if (self.comparator,self.unit,self.level)!=('<=','%','BASIC'):raise ValueError('纵坡采用基础上限和百分比。')
        elif self.comparator!='>=' or self.unit!='m':raise ValueError('长度、半径使用米制下限。')
        return self
