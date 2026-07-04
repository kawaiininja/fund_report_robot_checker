"""提取规则导入器 —— 从 UFA Excel 提取规则导入到 extraction_rule 表。

依据：
- docs/规则统一治理实施方案-策略A.md §2.6.3（UFA 提取规则映射键：report_type + table_name + column_hash）
- backend/app/services/ufa/config/extraction_rules.py（Excel 加载逻辑）
- backend/app/services/ufa/config/models.py（ExtractRule 字段定义）

幂等：相同 report_type + table_name + column_hash 的规则不重复导入，仅更新元数据。
错误行收集到 parse_errors 不中断整体导入（R8 预防）。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    UnifiedRule, ExtractionRule as ExtractionRuleModel, RuleCategory,
)


@dataclass
class ImportResult:
    """导入结果。"""
    total_rows: int = 0
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    import_batch_id: uuid.UUID | None = None


def _column_hash(column_names: list[str]) -> str:
    """列名列表的稳定 hash，用于幂等检测。"""
    content = "|".join(column_names)
    return hashlib.md5(content.encode("utf-8")).hexdigest()[:16]


def _fingerprint(report_type: str, table_name: str, column_names: list[str]) -> str:
    """生成 source_fingerprint = report_type + table_name + column_hash。"""
    return f"{report_type}:{table_name}:{_column_hash(column_names)}"


def _get_or_create_category(
    db: Session, code: str
) -> RuleCategory | None:
    """按 code 查找分类节点。"""
    return db.query(RuleCategory).filter(RuleCategory.code == code).first()


def import_extraction_rules_from_ufa(
    db: Session,
    extraction_rules_obj: Any,
    *,
    import_batch_id: uuid.UUID | None = None,
) -> ImportResult:
    """从已加载的 UFA ExtractionRules 对象导入提取规则到 DB。

    Args:
        db: 数据库会话
        extraction_rules_obj: UFA ExtractionRules 实例（有 rule_map 属性）
        import_batch_id: 导入批次 ID，None 则自动生成

    Returns:
        ImportResult
    """
    batch_id = import_batch_id or uuid.uuid4()
    result = ImportResult(import_batch_id=batch_id)

    # 分类节点
    cat_table = _get_or_create_category(db, "字段抽取规则.表格数据")
    cat_text = _get_or_create_category(db, "字段抽取规则.文本段落")

    rule_map: dict[str, dict[str, Any]] = extraction_rules_obj.rule_map

    for report_type, tables in rule_map.items():
        for table_name, ufa_rule in tables.items():
            result.total_rows += 1
            try:
                # 校验必填字段（R8：错误行收集不中断）
                if not table_name or not str(table_name).strip():
                    raise ValueError("table_name 为空")
                if not report_type or not str(report_type).strip():
                    raise ValueError("report_type 为空")

                column_names = list(ufa_rule.column_names)
                fingerprint = _fingerprint(report_type, table_name, column_names)
                code = f"EXT-{report_type}-{table_name}"

                # 幂等检查：按 code 查找已有规则
                existing = db.query(UnifiedRule).filter(
                    UnifiedRule.code == code,
                    UnifiedRule.rule_kind == "extraction",
                ).first()

                has_split = ufa_rule.split_col is not None
                category = cat_text if has_split else cat_table

                if existing:
                    # 幂等：fingerprint 相同则跳过，不同则更新
                    if existing.source_fingerprint == fingerprint:
                        result.skipped += 1
                        continue
                    # 更新元数据
                    existing.name = f"{report_type}-{table_name}"
                    existing.source_fingerprint = fingerprint
                    existing.import_batch_id = batch_id
                    existing.category_id = category.id if category else None

                    # 更新子表
                    sub = db.query(ExtractionRuleModel).filter(
                        ExtractionRuleModel.rule_id == existing.id
                    ).first()
                    if sub:
                        sub.report_type = report_type
                        sub.table_name = table_name
                        sub.total_cols = str(ufa_rule.total_cols)
                        sub.item_col = ufa_rule.item_col
                        sub.data_start_col = ufa_rule.data_start_col
                        sub.item_start_row = ufa_rule.item_start_row
                        sub.column_names = {"columns": column_names}
                        sub.split_col = ufa_rule.split_col
                        sub.split_keyword = ufa_rule.split_keyword
                    result.updated += 1
                else:
                    # 新建
                    rule_id = uuid.uuid4()
                    ur = UnifiedRule(
                        id=rule_id,
                        category_id=category.id if category else None,
                        rule_kind="extraction",
                        code=code,
                        name=f"{report_type}-{table_name}",
                        description=f"UFA 提取规则：{report_type} {table_name}",
                        severity="info",
                        enabled=True,
                        status="draft",
                        source="excel_import",
                        engine_type="regex",
                        import_batch_id=batch_id,
                        priority=0,
                        source_fingerprint=fingerprint,
                    )
                    db.add(ur)

                    sub = ExtractionRuleModel(
                        rule_id=rule_id,
                        report_type=report_type,
                        table_name=table_name,
                        total_cols=str(ufa_rule.total_cols),
                        item_col=ufa_rule.item_col,
                        data_start_col=ufa_rule.data_start_col,
                        item_start_row=ufa_rule.item_start_row,
                        column_names={"columns": column_names},
                        split_col=ufa_rule.split_col,
                        split_keyword=ufa_rule.split_keyword,
                    )
                    db.add(sub)
                    result.imported += 1

            except Exception as e:
                result.errors.append({
                    "report_type": report_type,
                    "table_name": table_name,
                    "error": str(e),
                })

    db.commit()
    return result


def import_extraction_rules_from_excel(
    db: Session,
    excel_path: Path | str,
    *,
    import_batch_id: uuid.UUID | None = None,
) -> ImportResult:
    """从 Excel 文件路径导入提取规则。

    直接读取 Excel，不依赖 UFA 加载器，便于独立运行。
    """
    from app.services.ufa.config.extraction_rules import ExtractionRules

    extraction_rules = ExtractionRules(Path(excel_path).parent)
    extraction_rules.load()
    return import_extraction_rules_from_ufa(
        db, extraction_rules, import_batch_id=import_batch_id
    )
