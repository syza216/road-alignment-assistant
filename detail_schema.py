"""Optional, per-project details. Omitted settings preserve old input hashes."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DetailFacts(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    deflection_angle_deg: float | None = Field(default=None, ge=0, le=180, allow_inf_nan=False)
    includes_transitions: bool | None = None
    grade_segment_kind: Literal['ORDINARY', 'RELIEF', 'UNKNOWN'] | None = None
    grade_percent: float | None = Field(default=None, ge=-100, le=100, allow_inf_nan=False)
    restricted: bool | None = None
    justification: str = Field(default='', max_length=600)
    segment_context: Literal['OPEN_ROAD', 'BRIDGE', 'TUNNEL', 'UNKNOWN'] | None = None
    tunnel_length_m: float | None = Field(default=None, gt=0, le=100000, allow_inf_nan=False)
    spiral_in_m: float | None = Field(default=None, gt=0, le=100000, allow_inf_nan=False)
    circular_length_m: float | None = Field(default=None, gt=0, le=100000, allow_inf_nan=False)
    spiral_out_m: float | None = Field(default=None, gt=0, le=100000, allow_inf_nan=False)
    circular_radius_m: float | None = Field(default=None, gt=0, le=1000000, allow_inf_nan=False)
    basic_spiral_pair: bool | None = None
    next_straight_length_m: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    has_next_curve: bool | None = None
    adjacent_turn: Literal['SAME', 'OPPOSITE'] | None = None
    bridge_part: Literal['MAIN', 'APPROACH'] | None = None
    bridge_scale: Literal['LARGE_MEDIUM', 'OTHER', 'UNKNOWN'] | None = None
    mixed_traffic_busy: bool | None = None
    evidence_note: str = Field(default='', max_length=600)


class DetailSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: list[str] = Field(max_length=40)
    facts: dict[str, DetailFacts] = Field(default_factory=dict, max_length=200)

    @model_validator(mode='after')
    def unique_modules(self):
        if len(self.enabled) != len(set(self.enabled)):
            raise ValueError('细则模块不能重复选择。')
        return self
