"""通道 C（文字 AI 审核）配置 REST API — Pydantic DTO

响应模型 snake_case（前端 mapXxx 负责转 camelCase）。
写接口 reason 统一 Optional + 路由层校验非空 → 400（Pydantic 缺字段默认 422，
不符合本域「缺 reason → 400」的约定）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

# ---- 执行参数白名单与范围（spec §3.6 / 设计约束 3） ----
# float 仅 confidence_downgrade_threshold，其余按 int 存取
EXEC_PARAM_SPECS: dict[str, dict] = {
    "confidence_downgrade_threshold": {"type": "float", "gt": 0.0, "lt": 1.0},
    "section_max_chars": {"type": "int", "ge": 1},
    "section_timeout_sec": {"type": "int", "ge": 1},
    "llm_call_timeout_sec": {"type": "int", "ge": 1},
    "section_max_retries": {"type": "int", "ge": 0},
    "cross_check_max_sections": {"type": "int", "ge": 1},
    "cross_check_excerpt_chars": {"type": "int", "ge": 1},
}


# ---- 规则 ----


class RuleCreate(BaseModel):
    rule_type: str = Field(..., description="dimension/section_requirement/banned_word")
    code: str
    name: str
    content: str
    default_severity: str = "warning"
    report_type: str | None = ""
    enabled: bool = True
    sort_order: int = 0
    reason: str | None = None


class RuleUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    content: str | None = None
    default_severity: str | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    expected_version: int | None = None
    reason: str | None = None


class RuleOut(BaseModel):
    id: str
    rule_type: str
    code: str
    name: str
    content: str
    default_severity: str
    report_type: str
    enabled: bool
    sort_order: int
    version: int
    effective: bool | None = None
    inherited: bool | None = None


class RuleListOut(BaseModel):
    report_type: str
    items: list[RuleOut]


class BatchImportRequest(BaseModel):
    text: str | None = None
    words: list[str] | None = None
    report_type: str | None = ""
    reason: str | None = None


class BatchImportOut(BaseModel):
    created: list[str]
    skipped: list[str]


# ---- Prompt 片段 ----


class SegmentCreate(BaseModel):
    segment_key: str = Field(
        ..., description="role_instruction/cross_check_instruction/dimension_extra"
    )
    dimension_code: str | None = ""
    template_text: str
    report_type: str | None = ""
    enabled: bool = True
    reason: str | None = None


class SegmentUpdate(BaseModel):
    segment_key: str | None = None
    dimension_code: str | None = None
    report_type: str | None = None
    template_text: str | None = None
    enabled: bool | None = None
    expected_version: int | None = None
    reason: str | None = None


class SegmentOut(BaseModel):
    id: str
    segment_key: str
    dimension_code: str
    template_text: str
    report_type: str
    enabled: bool
    version: int


class SegmentListOut(BaseModel):
    report_type: str
    items: list[SegmentOut]


# ---- 执行参数 ----


class ExecParamUpdateItem(BaseModel):
    key: str
    value: float
    expected_version: int | None = None

    @model_validator(mode="after")
    def _check_range(self) -> "ExecParamUpdateItem":
        spec = EXEC_PARAM_SPECS.get(self.key)
        if spec is None:
            return self  # 未知 key 由路由层 → 400
        value = self.value
        if spec["type"] == "int":
            if int(value) != value:
                raise ValueError(f"{self.key} 必须为整数")
            value = int(value)
        if "gt" in spec and not value > spec["gt"]:
            raise ValueError(f"{self.key} 必须 > {spec['gt']}")
        if "lt" in spec and not value < spec["lt"]:
            raise ValueError(f"{self.key} 必须 < {spec['lt']}")
        if "ge" in spec and not value >= spec["ge"]:
            raise ValueError(f"{self.key} 必须 >= {spec['ge']}")
        return self


class ExecParamsUpdate(BaseModel):
    updates: list[ExecParamUpdateItem] = Field(..., min_length=1)
    report_type: str | None = ""
    reason: str | None = None


class ExecParamOut(BaseModel):
    id: str
    key: str
    value: str
    report_type: str
    version: int
    description: str | None = None


class ExecParamListOut(BaseModel):
    report_type: str
    items: list[ExecParamOut]


# ---- 预览 / reload ----


class PreviewOut(BaseModel):
    prompt: str
    report_type: str
    section_id: str
    revision: int


class ReloadOut(BaseModel):
    reloaded: bool
    revision: int
    broadcast_ok: bool
