"""规则相关 Schemas"""

from pydantic import BaseModel


class RuleOut(BaseModel):
    id: str
    parent_id: str | None = None
    category: str
    code: str
    name: str
    description: str | None = None
    expression: str | None = None
    severity: str = "warning"
    enabled: bool = True
    created_at: str | None = None

    model_config = {"from_attributes": True}


class RuleListOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[RuleOut]


class RuleCreate(BaseModel):
    category: str
    code: str
    name: str
    description: str | None = None
    expression: str | None = None
    severity: str = "warning"
    parent_id: str | None = None


# ============================================================
# 统一规则治理（策略 A）阶段一 DTO
# ============================================================


class UnifiedRuleOut(BaseModel):
    """统一规则输出 —— 聚合四来源的公共视图。"""
    id: str
    category_id: str | None = None
    category_code: str | None = None
    rule_kind: str
    code: str
    name: str
    description: str | None = None
    severity: str = "warning"
    enabled: bool = True
    status: str = "draft"
    source: str = "db"
    engine_type: str = "dsl"
    engine_ref: str | None = None
    priority: int = 0
    source_fingerprint: str | None = None
    current_version_id: str | None = None
    created_at: str | None = None

    model_config = {"from_attributes": True}


class UnifiedRuleListOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[UnifiedRuleOut]


class RuleCategoryNode(BaseModel):
    """分类树节点 —— 含真实规则计数。"""
    id: str
    code: str
    name: str
    icon: str | None = None
    rule_kind: str | None = None
    sort_order: int = 0
    count: int = 0
    children: list["RuleCategoryNode"] = []


class RuleCategoryTreeOut(BaseModel):
    """分类树输出 —— 含虚拟根节点 'all' 汇总。"""
    total: int
    nodes: list[RuleCategoryNode]


# 前向引用声明（RuleCategoryNode.children 自引用）
RuleCategoryNode.model_rebuild()


# ============================================================
# 统一规则详情（含子表扩展字段）
# ============================================================


class ExtractionRuleDetail(BaseModel):
    """抽取规则子表详情。"""
    report_type: str | None = None
    table_name: str | None = None
    total_cols: str | None = None
    item_col: str | None = None
    data_start_col: str | None = None
    item_start_row: int | None = None
    column_names: list[str] = []
    split_col: str | None = None
    split_keyword: str | None = None
    share_count: int | None = None


class ClassificationRuleDetail(BaseModel):
    """分类规则子表详情。"""
    classify_target: str | None = None
    keywords: list[str] = []
    output_value: str | None = None
    priority: int = 0
    production_enabled: bool = False


class ReconciliationRuleDetail(BaseModel):
    """勾稽规则子表详情。"""
    recon_scope: str | None = None
    formula: str | None = None
    raw_formula: str | None = None
    problem_type: str | None = None
    rule_sheet: str | None = None
    rule_no: str | None = None
    remark: str | None = None


class UnifiedRuleDetailOut(UnifiedRuleOut):
    """统一规则详情 —— 含子表扩展字段。"""
    extraction_detail: ExtractionRuleDetail | None = None
    classification_detail: ClassificationRuleDetail | None = None
    reconciliation_detail: ReconciliationRuleDetail | None = None


class RuleVersionOut(BaseModel):
    """版本快照输出。"""
    id: str
    rule_id: str
    version_no: int
    snapshot: dict | None = None
    change_summary: str | None = None
    changed_fields: list[str] | None = None
    created_at: str | None = None
    created_by: str | None = None

    model_config = {"from_attributes": True}


class RuleVersionListOut(BaseModel):
    rule_id: str
    versions: list[RuleVersionOut]


class RuleApprovalOut(BaseModel):
    """审批记录输出。"""
    id: str
    rule_id: str
    target_version_id: str | None = None
    action: str
    status: str
    requested_by: str | None = None
    approved_by: str | None = None
    reason: str | None = None
    created_at: str | None = None
    decided_at: str | None = None

    model_config = {"from_attributes": True}
