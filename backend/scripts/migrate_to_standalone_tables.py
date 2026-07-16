"""一次性数据迁移脚本：将 Excel 数据和 DB 子表数据迁移到 8 张独立规则业务表。

使用方法：
    cd backend
    PYTHONPATH=. python scripts/migrate_to_standalone_tables.py           # 执行迁移
    PYTHONPATH=. python scripts/migrate_to_standalone_tables.py --verify   # 仅验证

对应设计文档：docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md §5.1
"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from pathlib import Path

import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

# Suppress SQLAlchemy SQL logging
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent  # backend/scripts/ → workspace root
EXCEL_DIR = REPO_ROOT / "docs" / "rule_engine"


def main():
    parser = argparse.ArgumentParser(description="迁移规则数据到独立 DB 表")
    parser.add_argument("--verify", action="store_true", help="仅验证数据，不执行迁移")
    args = parser.parse_args()

    from app.core.database import SessionLocal
    from app.models.models import (
        FundCategoryInfo, FundTableInfo,
        ExtElementRule, ExtNamingRule, ExtRule31,
        ReconAuditDetail, ReconCurrentRule, ReconCrossRule,
        ReconAuditReportRule, ReconAccountingDataRule,
        ExtractionRule as OldExtractionRule,
        ReconciliationRule as OldReconRule,
        UnifiedRule,
    )

    db = SessionLocal()

    try:
        if args.verify:
            verify_counts(db)
            return

        # 清空新表（安全重跑）
        logger.info("清空新表...")
        for model in [FundCategoryInfo, FundTableInfo, ExtElementRule, ExtNamingRule,
                      ExtRule31, ReconAuditDetail, ReconCurrentRule, ReconCrossRule,
                      ReconAuditReportRule, ReconAccountingDataRule]:
            db.query(model).delete()
        db.commit()

        # 1. 从 Excel 导入（无 DB 存量的表）
        import_fund_category_info(db)
        import_fund_table_info(db)
        import_ext_naming_rules(db)
        import_ext_rule_31(db)
        import_recon_current_rules(db)
        import_recon_cross_rules(db)
        import_recon_audit_report_rules(db)
        import_recon_accounting_data_rules(db)

        # 2. 从 DB 子表迁移（有存量的表）
        migrate_ext_element_rules(db, OldExtractionRule, UnifiedRule, ExtElementRule, ExtRule31)
        migrate_recon_audit_detail(db, OldReconRule, UnifiedRule, ReconAuditDetail)

        db.commit()
        logger.info("\n✅ 迁移完成！\n")
        verify_counts(db)

    except Exception as e:
        db.rollback()
        logger.error(f"\n❌ 迁移失败: {e}")
        raise
    finally:
        db.close()


# ---- Excel 导入函数 ----

def import_fund_category_info(db):
    from app.models.models import FundCategoryInfo
    xlsx = EXCEL_DIR / "基金信息表.xlsx"
    if not xlsx.exists():
        logger.warning(f"文件不存在: {xlsx}")
        return
    df = pd.read_excel(xlsx, sheet_name="基金类别信息", dtype={"基金代码": str})
    count = 0
    for _, row in df.iterrows():
        code = str(row.get("基金代码", "")).strip()
        if not code or code == "nan":
            continue
        fund_type_raw = str(row.get("基金类型", "")).strip()
        fund_type = fund_type_raw if fund_type_raw and fund_type_raw != "nan" else None
        db.add(FundCategoryInfo(
            fund_code=code,
            fund_name=str(row.get("基金名称", "")).strip(),
            fund_type=fund_type,
        ))
        count += 1
    logger.info(f"  fund_category_info: {count} 条（从 Excel 导入）")


def import_fund_table_info(db):
    from app.models.models import FundTableInfo
    xlsx = EXCEL_DIR / "基金信息表.xlsx"
    if not xlsx.exists():
        return
    df = pd.read_excel(xlsx, sheet_name="基金表格信息", dtype={"基金代码": str})
    count = 0
    for _, row in df.iterrows():
        code = str(row.get("基金代码", "")).strip()
        rt = str(row.get("报告类型", "")).strip()
        tables = str(row.get("采集到的sheet名称", "")).strip()
        if code and code != "nan" and rt and rt != "nan" and tables and tables != "nan":
            db.add(FundTableInfo(
                fund_code=code,
                report_type=rt,
                collected_sheet_names=tables,
            ))
            count += 1
    logger.info(f"  fund_table_info: {count} 条（从 Excel 导入）")


def import_ext_naming_rules(db):
    from app.models.models import ExtNamingRule
    xlsx = EXCEL_DIR / "表格提取规则表.xlsx"
    if not xlsx.exists():
        return
    try:
        df = pd.read_excel(xlsx, sheet_name="表格命名规则（关键词）", dtype=str)
    except Exception:
        return
    count = 0
    for _, row in df.iterrows():
        rt = str(row.get("报告类型", "")).strip()
        kw_raw = str(row.get("表格内容关键词", "")).strip()
        if not rt or not kw_raw or kw_raw == "nan":
            continue
        keywords = [k.strip() for k in kw_raw.split("&") if k.strip()]
        table_names = []
        for i in range(1, 7):
            val = str(row.get(f"表格名称{i}", "")).strip()
            if val and val != "nan":
                table_names.append(val)
        if keywords and table_names:
            db.add(ExtNamingRule(
                report_type=rt,
                keywords=keywords,
                table_names=table_names,
            ))
            count += 1
    logger.info(f"  ext_naming_rule: {count} 条（从 Excel 导入）")


def import_ext_rule_31(db):
    from app.models.models import ExtRule31
    xlsx = EXCEL_DIR / "表格提取规则表.xlsx"
    if not xlsx.exists():
        return
    try:
        df = pd.read_excel(xlsx, sheet_name="3.1 主要会计数据和财务指标提取规则", dtype=str)
    except Exception:
        return
    count = 0
    for _, row in df.iterrows():
        try:
            share_count = int(str(row.get("2.1 基金基本情况列数", "0")))
        except (ValueError, TypeError):
            continue
        column_names = []
        for i in range(1, 22):
            val = str(row.get(f"列名{i}", "")).strip()
            if val and val != "nan":
                column_names.append(val)
        if share_count >= 2 and column_names:
            db.add(ExtRule31(
                share_count=share_count,
                column_names=column_names,
            ))
            count += 1
    logger.info(f"  ext_rule_31: {count} 条（从 Excel 导入）")


def import_recon_current_rules(db):
    _import_recon_raw_rules(db, "当期勾稽", ReconCurrentRuleModel())


def import_recon_cross_rules(db):
    _import_recon_raw_rules(db, "跨期勾稽", ReconCrossRuleModel())


def import_recon_audit_report_rules(db):
    _import_recon_raw_rules(db, "审计报告勾稽", ReconAuditReportRuleModel())


def import_recon_accounting_data_rules(db):
    _import_recon_raw_rules(db, "账务数据勾稽", ReconAccountingDataRuleModel())


class ReconCurrentRuleModel:
    from app.models.models import ReconCurrentRule as Model
    model = Model


class ReconCrossRuleModel:
    from app.models.models import ReconCrossRule as Model
    model = Model


class ReconAuditReportRuleModel:
    from app.models.models import ReconAuditReportRule as Model
    model = Model


class ReconAccountingDataRuleModel:
    from app.models.models import ReconAccountingDataRule as Model
    model = Model


def _import_recon_raw_rules(db, sheet_name, model_holder):
    xlsx = EXCEL_DIR / "勾稽规则表.xlsx"
    if not xlsx.exists():
        return
    try:
        df = pd.read_excel(xlsx, sheet_name=sheet_name, dtype=str)
    except Exception:
        return
    count = 0
    for idx, row in df.iterrows():
        rule_no = str(row.get("序号", "")).strip()
        if not rule_no or rule_no == "nan":
            rule_no = str(idx + 1)
        formula = str(row.get("勾稽公式", "")).strip()
        if not formula or formula == "nan":
            continue
        db.add(model_holder.model(
            rule_no=rule_no,
            formula=formula,
            skip_new_fund=_is_yes(row.get("排除新基金") if "排除新基金" in row.index else row.get("不适用新基金")),
            skip_cross=_is_yes(row.get("不适用跨期")),
            applicable_fund_types=_split_list(row.get("适用基金类型")),
            excluded_fund_types=_split_list(row.get("不适用基金类型") if "不适用基金类型" in row.index else row.get("排除基金类型")),
            applicable_fund_codes=_split_list(row.get("适用基金代码")),
            excluded_fund_codes=_split_list(row.get("不适用基金代码") if "不适用基金代码" in row.index else row.get("排除基金代码")),
            applicable_report_types=_split_list(row.get("适用报告类型")),
            remark=str(row.get("备注", "")).strip() if "备注" in row.index and str(row.get("备注", "")).strip() != "nan" else None,
        ))
        count += 1
    logger.info(f"  {model_holder.model.__tablename__}: {count} 条（从 Excel '{sheet_name}' 导入）")


# ---- DB 子表迁移函数 ----

def migrate_ext_element_rules(db, OldExtractionRule, UnifiedRule, ExtElementRule, ExtRule31):
    """从 extraction_rule 子表迁移到 ext_element_rule / ext_rule_31。"""
    old_rules = db.query(OldExtractionRule).all()
    elem_count = 0
    rule31_count = 0

    for sub in old_rules:
        ur = db.query(UnifiedRule).filter(UnifiedRule.id == sub.rule_id).first()
        if ur is None:
            continue

        column_names = sub.column_names if isinstance(sub.column_names, dict) else {}
        col_list = column_names.get("columns", []) if column_names else []

        if sub.share_count is not None and sub.share_count >= 2:
            # → ext_rule_31
            db.add(ExtRule31(
                share_count=sub.share_count,
                column_names=col_list,
            ))
            rule31_count += 1
        else:
            # → ext_element_rule
            db.add(ExtElementRule(
                report_type=sub.report_type,
                table_name=sub.table_name,
                total_cols=sub.total_cols,
                item_col=sub.item_col,
                data_start_col=sub.data_start_col,
                item_start_row=sub.item_start_row,
                column_names=col_list,
                split_col=sub.split_col,
                split_keyword=sub.split_keyword,
            ))
            elem_count += 1

    logger.info(f"  ext_element_rule: {elem_count} 条（从 DB extraction_rule 子表迁移）")
    logger.info(f"  ext_rule_31: {rule31_count} 条（从 DB extraction_rule 子表迁移）")


def migrate_recon_audit_detail(db, OldReconRule, UnifiedRule, ReconAuditDetail):
    """从 reconciliation_rule 子表迁移到 recon_audit_detail。"""
    old_rules = db.query(OldReconRule).all()
    count = 0

    for sub in old_rules:
        ur = db.query(UnifiedRule).filter(UnifiedRule.id == sub.rule_id).first()
        if ur is None:
            continue

        applicable_types = ur.applicable_fund_types if isinstance(ur.applicable_fund_types, list) else []
        excluded_types = ur.excluded_fund_types if isinstance(ur.excluded_fund_types, list) else []

        db.add(ReconAuditDetail(
            rule_sheet=sub.rule_sheet or "当期勾稽",
            rule_no=sub.rule_no or "",
            standardized_formula=sub.formula,
            raw_formula=sub.raw_formula,
            problem_type=sub.problem_type,
            severity=ur.severity,
            applicable_fund_types=applicable_types,
            excluded_fund_types=excluded_types,
            applicable_report_types=None,
        ))
        count += 1

    logger.info(f"  recon_audit_detail: {count} 条（从 DB reconciliation_rule 子表迁移）")


# ---- 验证函数 ----

def verify_counts(db):
    from app.models.models import (
        FundCategoryInfo, FundTableInfo,
        ExtElementRule, ExtNamingRule, ExtRule31,
        ReconAuditDetail, ReconCurrentRule, ReconCrossRule,
        ReconAuditReportRule, ReconAccountingDataRule,
    )
    logger.info("\n📊 数据验证：")
    tables = [
        ("fund_category_info", FundCategoryInfo),
        ("fund_table_info", FundTableInfo),
        ("ext_element_rule", ExtElementRule),
        ("ext_naming_rule", ExtNamingRule),
        ("ext_rule_31", ExtRule31),
        ("recon_audit_detail", ReconAuditDetail),
        ("recon_current_rule", ReconCurrentRule),
        ("recon_cross_rule", ReconCrossRule),
        ("recon_audit_report_rule", ReconAuditReportRule),
        ("recon_accounting_data_rule", ReconAccountingDataRule),
    ]
    total = 0
    for name, model in tables:
        count = db.query(model).count()
        logger.info(f"  {name}: {count} 条")
        total += count
    logger.info(f"  ────────────")
    logger.info(f"  总计: {total} 条")


# ---- 辅助函数 ----

def _normalize_date(value: str) -> str | None:
    text = value.strip().replace("/", "-")
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    if len(digits) == 4:
        return f"{digits}-01-01"
    return None


def _is_yes(value) -> bool:
    return str(value).strip() == "是"


def _split_list(value) -> list[str] | None:
    text = str(value or "").strip()
    if not text or text == "nan":
        return None
    normalized = text.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
    items = [part.strip() for part in normalized.split(",") if part.strip()]
    return items if items else None


if __name__ == "__main__":
    main()
