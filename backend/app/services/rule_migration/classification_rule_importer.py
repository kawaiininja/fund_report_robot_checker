"""分类规则导入器 —— 将 filename_parser 中的分类逻辑提取为可配置规则，落库到 classification_rule 表。

依据：
- docs/规则统一治理实施方案-策略A.md §2.3 classification_rule / §1.2 阶段二交付物
- backend/app/utils/filename_parser.py（FUZZY_REPORT_TYPE_MAP / FUND_TYPE_FOLDER_MAP / QUARTER_PATTERNS）

分类规则有两类（classify_target）：
- report_type：从文件名关键词识别报告类型（年报/半年报/季报）
- fund_type：基金类型识别（混合型/债券型/货币型/ETF指数型等）

production_enabled 默认 false（R3/R4 预防，阶段二仅灰度预览，生产启用需黄金文件名集回归通过）。
幂等：classify_target + output_value + keywords_hash 作为 fingerprint。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    UnifiedRule, ClassificationRule as ClassificationRuleModel, RuleCategory,
)


@dataclass
class ClassImportResult:
    """分类规则导入结果。"""
    total_rows: int = 0
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    import_batch_id: uuid.UUID | None = None


def _keywords_hash(keywords: list[str]) -> str:
    """关键词列表的稳定 hash。"""
    content = "|".join(sorted(keywords))
    return hashlib.md5(content.encode("utf-8")).hexdigest()[:16]


def _fingerprint(classify_target: str, output_value: str, keywords: list[str]) -> str:
    """生成 source_fingerprint = classify_target:output_value:keywords_hash。"""
    return f"{classify_target}:{output_value}:{_keywords_hash(keywords)}"


def _get_category(db: Session, code: str) -> RuleCategory | None:
    return db.query(RuleCategory).filter(RuleCategory.code == code).first()


def _upsert_classification_rule(
    db: Session,
    *,
    code: str,
    name: str,
    classify_target: str,
    keywords: list[str],
    output_value: str,
    priority: int,
    production_enabled: bool,
    category_id: uuid.UUID | None,
    import_batch_id: uuid.UUID,
    fingerprint: str,
) -> tuple[bool, bool]:
    """upsert 单条分类规则。返回 (is_new, is_updated)。"""
    existing = db.query(UnifiedRule).filter(
        UnifiedRule.code == code,
        UnifiedRule.rule_kind == "classification",
    ).first()

    if existing:
        if existing.source_fingerprint == fingerprint:
            return False, False  # 跳过
        existing.name = name
        existing.source_fingerprint = fingerprint
        existing.import_batch_id = import_batch_id
        existing.category_id = category_id

        sub = db.query(ClassificationRuleModel).filter(
            ClassificationRuleModel.rule_id == existing.id
        ).first()
        if sub:
            sub.classify_target = classify_target
            sub.keywords = {"all": keywords}
            sub.output_value = output_value
            sub.priority = priority
            sub.production_enabled = production_enabled
        return False, True  # 更新

    rule_id = uuid.uuid4()
    ur = UnifiedRule(
        id=rule_id,
        category_id=category_id,
        rule_kind="classification",
        code=code,
        name=name,
        description=f"分类规则：{classify_target} → {output_value}",
        severity="info",
        enabled=True,
        status="draft",
        source="db",
        engine_type="regex",
        import_batch_id=import_batch_id,
        priority=priority,
        source_fingerprint=fingerprint,
    )
    db.add(ur)
    sub = ClassificationRuleModel(
        rule_id=rule_id,
        classify_target=classify_target,
        keywords={"all": keywords},
        output_value=output_value,
        priority=priority,
        production_enabled=production_enabled,
    )
    db.add(sub)
    return True, False  # 新建


def import_classification_rules(
    db: Session,
    *,
    import_batch_id: uuid.UUID | None = None,
) -> ClassImportResult:
    """从 filename_parser 提取分类规则，导入到 classification_rule 表。

    规则来源：
    1. FUZZY_REPORT_TYPE_MAP：关键词 → 报告类型（report_type）
    2. QUARTER_PATTERNS：季度细分关键词 → 具体季度（report_type）
    3. FUND_TYPE_FOLDER_MAP：基金类型关键词 → 基金类型（fund_type）
    """
    from app.utils.filename_parser import (
        FUZZY_REPORT_TYPE_MAP, QUARTER_PATTERNS, FUND_TYPE_FOLDER_MAP,
        REPORT_TYPE_LABELS,
    )

    batch_id = import_batch_id or uuid.uuid4()
    result = ClassImportResult(import_batch_id=batch_id)

    cat_fund_type = _get_category(db, "报告分类规则.基金类型识别")
    cat_report_type = _get_category(db, "报告分类规则.报告类型识别")

    # 1. 报告类型分类规则（FUZZY_REPORT_TYPE_MAP）
    #    合并同义关键词（如"年度报告"和"年报"都映射到 annual）
    report_type_groups: dict[str, list[str]] = {}
    for keyword, (rtype, _label, _md) in FUZZY_REPORT_TYPE_MAP.items():
        report_type_groups.setdefault(rtype, []).append(keyword)

    for rtype, keywords in report_type_groups.items():
        result.total_rows += 1
        try:
            label = REPORT_TYPE_LABELS.get(rtype, rtype)
            code = f"CLS-RT-{rtype}"
            fingerprint = _fingerprint("report_type", rtype, keywords)
            is_new, is_updated = _upsert_classification_rule(
                db,
                code=code,
                name=f"报告类型识别：{label}",
                classify_target="report_type",
                keywords=keywords,
                output_value=rtype,
                priority=10,
                production_enabled=False,  # R3/R4 预防
                category_id=cat_report_type.id if cat_report_type else None,
                import_batch_id=batch_id,
                fingerprint=fingerprint,
            )
            if is_new:
                result.imported += 1
            elif is_updated:
                result.updated += 1
            else:
                result.skipped += 1
        except Exception as e:
            result.errors.append({"code": f"CLS-RT-{rtype}", "error": str(e)})

    # 2. 季度细分规则（QUARTER_PATTERNS）
    for i, (pattern, qr, qmd) in enumerate(QUARTER_PATTERNS):
        result.total_rows += 1
        try:
            # 从正则提取关键词（简化处理，用 pattern.pattern 的字面量）
            raw = pattern.pattern
            # 提取可读关键词
            keywords = [raw]
            label = REPORT_TYPE_LABELS.get(qr, qr)
            code = f"CLS-RT-Q-{qr}"
            fingerprint = _fingerprint("report_type", qr, keywords)
            is_new, is_updated = _upsert_classification_rule(
                db,
                code=code,
                name=f"季度细分识别：{label}",
                classify_target="report_type",
                keywords=keywords,
                output_value=qr,
                priority=20 + i,  # 季度细分优先级高于通用季度
                production_enabled=False,
                category_id=cat_report_type.id if cat_report_type else None,
                import_batch_id=batch_id,
                fingerprint=fingerprint,
            )
            if is_new:
                result.imported += 1
            elif is_updated:
                result.updated += 1
            else:
                result.skipped += 1
        except Exception as e:
            result.errors.append({"code": f"CLS-RT-Q-{qr}", "error": str(e)})

    # 3. 基金类型分类规则（FUND_TYPE_FOLDER_MAP）
    #    合并同义关键词（如"ETF指数型"和"指数型"都映射到"指数型"目录）
    fund_type_groups: dict[str, list[str]] = {}
    for keyword, folder in FUND_TYPE_FOLDER_MAP.items():
        fund_type_groups.setdefault(folder, []).append(keyword)

    for folder, keywords in fund_type_groups.items():
        result.total_rows += 1
        try:
            code = f"CLS-FT-{folder}"
            fingerprint = _fingerprint("fund_type", folder, keywords)
            is_new, is_updated = _upsert_classification_rule(
                db,
                code=code,
                name=f"基金类型识别：{folder}",
                classify_target="fund_type",
                keywords=keywords,
                output_value=folder,
                priority=10,
                production_enabled=False,
                category_id=cat_fund_type.id if cat_fund_type else None,
                import_batch_id=batch_id,
                fingerprint=fingerprint,
            )
            if is_new:
                result.imported += 1
            elif is_updated:
                result.updated += 1
            else:
                result.skipped += 1
        except Exception as e:
            result.errors.append({"code": f"CLS-FT-{folder}", "error": str(e)})

    db.commit()
    return result
