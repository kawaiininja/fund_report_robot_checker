"""Channel U — UFA 数据提取与 AST 勾稽校验闭环。

单通道模式：仅使用 fund_extractor（纯规则提取），不再降级到 fund_extraction。
配置缺失或管道异常时采用软失败策略（返回空字段 + warning issue）。
"""

from __future__ import annotations

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

import logging
import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from ..models.models import (
    AuditIssue,
    Report,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
    SystemConfig,
)
from .rule_models import IssueCandidate
from app.services.ufa.extract_pipeline_service import run_extract_pipeline
from app.services.ufa.extraction_fields import field_rows_for_persistence
from app.services.ufa.issue_presentation import (
    format_ufa_issue_description,
    format_ufa_issue_diff,
    format_ufa_issue_title,
    map_ufa_issue_severity,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from app.services.ufa.rules_manager import get_ufa_rules_manager
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule

logger = logging.getLogger(__name__)


@dataclass
class ChannelUResult:
    extract_run_id: uuid.UUID
    recon_run_id: uuid.UUID
    issues: list[IssueCandidate]
    summary: dict[str, int | str]


@dataclass
class ExtractionMeta:
    """轻量提取元信息，替代原 DocumentExtractionResult 在持久化中的角色。"""

    file_path: str
    source: str = "extract_pipeline"
    errors: list[str] = field(default_factory=list)


def run_channel_u(
    *,
    db: Session,
    report: Report,
    file_path: str | Path,
    disabled_rule_codes: Iterable[str] | None = None,
    reconciliation_rules: Iterable[ReconciliationRule] | None = None,
) -> ChannelUResult | None:
    """执行 Channel U 闭环，返回需要并入审核管道的问题候选。"""
    path = Path(file_path)
    if path.suffix.lower() != ".docx":
        logger.info("[Channel U] 非 DOCX 文件，跳过 UFA 提取: %s", path)
        return None

    extracted_fields, meta, pipeline_summary = _extract_ufa_fields(db, report, path)
    extract_run = _persist_extraction_run(db, report, meta, pipeline_summary)
    field_count = _persist_field_values(db, report, extract_run, extracted_fields)

    rules_manager = get_ufa_rules_manager()
    rules = (
        list(reconciliation_rules)
        if reconciliation_rules is not None
        else rules_manager.get_reconciliation_rules("current")
    )
    cross_rules = rules_manager.get_reconciliation_rules("cross")
    fund = report.fund
    fund_type = (fund.type or "") if fund else ""
    is_new_fund = _is_new_fund(fund, report)
    data_loader = PostgresDataLoader(db)
    sink = PostgresReconciliationSink(db, report.id)

    tolerance_val = Decimal("0.01")
    tolerance_config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if tolerance_config:
        try:
            tolerance_val = Decimal(tolerance_config.value)
        except InvalidOperation:
            logging.warning(f"Invalid tolerance value {tolerance_config.value}, fallback to 0.01")

    engine = ReconciliationEngine(
        data_loader=data_loader,
        sink=sink,
        tolerance=tolerance_val,
        raw_text_resolver=data_loader.load_search_corpus,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="current",
        fund_type=fund_type,
        is_new_fund=is_new_fund,
        disabled_rule_codes=disabled_rule_codes,
        fund_registry=rules_manager.get_fund_registry(),
        ast_cache=rules_manager.get_ast_cache(),
    )
    cross_summary = None
    if cross_rules:
        cross_summary = engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=cross_rules,
            scope="cross",
            fund_type=fund_type,
            is_new_fund=is_new_fund,
            disabled_rule_codes=disabled_rule_codes,
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    engine.close()

    from app.services.ufa.accounting_recon import run_accounting_reconciliation
    run_accounting_reconciliation(db, report, extract_run)

    recon_run = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.id == summary.recon_run_id
    ).first()
    if recon_run is None:
        raise RuntimeError(f"reconciliation run missing: {summary.recon_run_id}")

    _append_extraction_issue_rows(db, recon_run, meta, field_count)
    recon_run_ids = [
        row.id for row in db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == extract_run.id
        ).all()
    ]
    from app.services.ufa.table_index import build_ufa_table_index_lookup
    table_lookup = build_ufa_table_index_lookup(db, extract_run.id)
    issues = _reconciliation_results_to_issues(
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
        .all(),
        table_lookup=table_lookup,
    )
    fund_code = (report.fund.code if report.fund else "").strip()
    report_type = _to_ufa_report_type(report.report_type or "")
    registry = rules_manager.get_fund_registry()
    matched_table_names = pipeline_summary.get("matched_table_names", [])
    raw_text = report.raw_text or ""
    section_titles = [
        s.get("title", "")
        for s in (report.parsed_structure or {}).get("sections", [])
        if isinstance(s, dict)
    ]
    issues.extend(
        _missing_collection_table_issues(
            fund_code, report_type, extracted_fields, registry,
            matched_table_names=matched_table_names,
            raw_text=raw_text,
            section_titles=section_titles,
            docx_blocks=_read_docx_blocks(path),
        )
    )

    attribution = _merge_attribution_stats([
        summary.attribution,
        cross_summary.attribution if cross_summary else None,
    ])
    extract_run.summary = {
        **(extract_run.summary or {}),
        "fields_persisted": field_count,
        "issues": len(issues),
        "reconciliation_engine": "ast",
        "extraction_engine": pipeline_summary.get("engine", "extract_pipeline"),
        **({"field_missing_attribution": attribution} if attribution else {}),
    }
    db.flush()

    logger.info(
        "[Channel U] AST 完成 report_id=%s fields=%s issues=%s",
        report.id,
        field_count,
        len(issues),
    )
    # 重跑（含部分重跑脚本）后清理本次未再检出的通道 U 旧问题单；
    # 全量管道的 persist_pipeline_issues 另有全源 diff，两者语义兼容。
    eliminate_stale_channel_u_issues(db, report.id, issues)
    db.flush()
    return ChannelUResult(
        extract_run_id=extract_run.id,
        recon_run_id=recon_run.id,
        issues=issues,
        summary={
            "fields_persisted": field_count,
            "rules_total": recon_run.rules_total,
            "rules_failed": recon_run.rules_failed,
            "rules_skipped": recon_run.rules_skipped,
            "status": recon_run.status,
        },
    )


# 通道 U 自产问题单标题标识（format_ufa_issue_title 全形态 + 采集清单缺失）。
# 用于重跑后的作用域消除：仅这些标题的「待处理 + data_validator」行允许置
# 已消除；DBValidator 行（净值/份额跨期等）与其他来源（channel_l/manual）
# 及任何已人工处理的行永不触碰。
_CHANNEL_U_TITLE_MARKERS = (
    "数据稽核：",
    "[提取缺失] 应采集表未找到：",
)


def eliminate_stale_channel_u_issues(db: Session, report_id, new_issues: list) -> int:
    """重跑后消除通道 U 不再检出的旧问题单（作用域 diff，置「已消除」）。

    本函数 merge key 为 (section, title, severity, description)；Phase 1a 起
    result_aggregator.persist_pipeline_issues 按
    (issue_source, section, title, severity, description) 合并（来源隔离：
    同一内容在不同来源下是不同问题）。两者刻意不同——本函数只消除
    issue_source=data_validator 的通道 U 行，无需来源字段参与比对。
    仅 flush，由调用方 commit。
    """
    new_keys = {
        (
            getattr(c, "section_id", None) or "数据稽核",
            getattr(c, "title", "") or "",
            getattr(c, "severity", None) or "warning",
            getattr(c, "description", None) or "",
        )
        for c in new_issues
    }
    candidates = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.report_id == report_id,
            AuditIssue.issue_source == "data_validator",
            AuditIssue.status == "待处理",
        )
        .all()
    )
    eliminated = 0
    for row in candidates:
        title = row.title or ""
        if not any(marker in title for marker in _CHANNEL_U_TITLE_MARKERS):
            continue
        key = (
            row.section or "数据稽核",
            title,
            row.severity or "warning",
            row.description or "",
        )
        if key not in new_keys:
            row.status = "已消除"
            eliminated += 1
    if eliminated:
        logger.info(
            "[Channel U] 消除过期问题单 report_id=%s: %d 条置已消除",
            report_id, eliminated,
        )
    return eliminated


def _extract_ufa_fields(
    db: Session,
    report: Report,
    path: Path,
) -> tuple[list, ExtractionMeta, dict[str, Any]]:
    """单通道提取：仅使用 fund_extractor ExtractPipeline（DB-backed 配置）。

    软失败策略：
    - fund_code 缺失 → 返回空字段 + error
    - 管道异常 → 返回空字段 + error
    - 管道返回空字段 → 正常返回（不降级）
    """
    rules_manager = get_ufa_rules_manager()
    snapshot = rules_manager.snapshot
    fund_code = (report.fund.code if report.fund else "").strip()
    report_type = _to_ufa_report_type(report.report_type or "")
    period = _period_for_report(report)

    if not fund_code:
        logger.warning("[Channel U] 基金代码缺失，无法执行提取")
        return [], ExtractionMeta(
            file_path=str(path),
            errors=["基金代码缺失，无法执行 fund_extractor 提取"],
        ), {"engine": "extract_pipeline", "errors": ["基金代码缺失"]}

    from app.services.ufa.db_config_loader import DbConfigLoader

    config_loader = DbConfigLoader(db)
    config_loader.load_all()

    try:
        pipeline_result = run_extract_pipeline(
            file_path=path,
            fund_code=fund_code,
            report_type=report_type,
            period=period,
            config_loader=config_loader,
        )
    except ValueError as e:
        logger.warning("[Channel U] 基金代码不在白名单中或管道拒绝: %s", e)
        return [], ExtractionMeta(
            file_path=str(path),
            errors=[f"提取管道拒绝: {e}"],
        ), {"engine": "extract_pipeline", "errors": [str(e)]}
    except Exception as e:
        logger.warning("[Channel U] extract_pipeline 执行失败: %s", e)
        return [], ExtractionMeta(
            file_path=str(path),
            errors=[f"提取管道异常: {e}"],
        ), {"engine": "extract_pipeline", "errors": [str(e)]}

    _validate_table_names_with_naming_rules(
        pipeline_result.fields, snapshot, report_type
    )
    meta = ExtractionMeta(
        file_path=str(path),
        errors=list(pipeline_result.errors),
    )
    summary = {
        **pipeline_result.summary,
        "engine": "extract_pipeline",
        "errors": pipeline_result.errors,
    }
    return pipeline_result.fields, meta, summary


def _validate_table_names_with_naming_rules(
    fields: list,
    snapshot,
    report_type: str,
) -> None:
    """用 naming_rules 校验提取的表名是否在配置的标准表名范围内。

    非阻塞式校验：仅在表名不在 naming_rules 已知列表中时记录 warning。
    """
    if not snapshot or not snapshot.extraction_rules:
        return
    naming = getattr(snapshot.extraction_rules, "naming_rules", None)
    if naming is None or naming.total_rules == 0:
        return

    from app.services.ufa.config.models import ReportType
    rt_map = {"年报": ReportType.ANNUAL, "中报": ReportType.SEMI_ANNUAL, "季报": ReportType.QUARTERLY}
    rt = rt_map.get(report_type)
    if rt is None:
        return

    known_names: set[str] = set()
    for rule in naming.get_rules(rt):
        known_names.update(rule.table_names)

    if not known_names:
        return

    unknown_tables: set[str] = set()
    for field in fields:
        table_name = getattr(field, "table_name", "")
        if table_name and table_name not in known_names:
            unknown_tables.add(table_name)

    if unknown_tables:
        logger.warning(
            "[Channel U] 以下提取表名不在 naming_rules 配置中（可能需更新配置）: %s",
            ", ".join(sorted(unknown_tables)[:10]),
        )


def _persist_extraction_run(
    db: Session,
    report: Report,
    meta: ExtractionMeta,
    pipeline_summary: dict[str, Any] | None = None,
) -> UFAExtractionRun:
    pipeline_summary = pipeline_summary or {}
    fund_code = (report.fund.code if report.fund else "") or ""
    report_type = _to_ufa_report_type(report.report_type or "")
    run = UFAExtractionRun(
        report_id=report.id,
        fund_code=fund_code,
        report_type=report_type,
        period=_period_for_report(report),
        source_file=meta.file_path,
        status="partial" if meta.errors else "success",
        summary={
            "source": meta.source,
            "errors": meta.errors,
            **{
                key: pipeline_summary[key]
                for key in (
                    "engine",
                    "tables_found",
                    "tables_named",
                    "fields_extracted",
                    "store_count",
                )
                if key in pipeline_summary
            },
        },
    )
    db.add(run)
    db.flush()
    return run


def _persist_field_values(
    db: Session,
    report: Report,
    run: UFAExtractionRun,
    extracted_fields,
) -> int:
    rows = field_rows_for_persistence(extracted_fields)
    for row in rows:
        # Clean multi-line content from UFA address to prevent duplicate keys.
        # Extraction may include \n from multi-line table headers.
        clean_address = _clean_ufa_address(row.get("ufa_address", ""))
        if row.get("is_code_field"):
            numeric_value = None
        elif row.get("numeric_value") is not None:
            numeric_value = row["numeric_value"]
        else:
            numeric_value = _to_decimal(row["raw_value"])
        db.add(UFAFieldValue(
            run_id=run.id,
            report_id=report.id,
            category=row["category"],
            ufa_address=clean_address,
            label=row["label"],
            raw_value=row["raw_value"],
            numeric_value=numeric_value,
            source_table_index=row.get("source_table_index"),
            source_row=row.get("source_row"),
            source_col=row.get("source_col"),
            extra=row.get("extra"),
        ))
    db.flush()
    return len(rows)


def _clean_ufa_address(address: str) -> str:
    """Remove newlines, carriage returns, and normalize whitespace in UFA addresses.

    Multi-line table headers produce addresses containing \\n and date ranges
    like '国泰君安证券股份有限公司_本期\\n2025年1月1日至2025年12月31日'.
    This causes duplicate address variants for the same logical field.
    """
    if not address:
        return address
    # Replace newlines/tabs with single space, then collapse multiple spaces
    cleaned = address.replace("\n", " ").replace("\r", " ").replace("\t", " ")
    # Collapse consecutive spaces
    while "  " in cleaned:
        cleaned = cleaned.replace("  ", " ")
    return cleaned.strip()


def _append_extraction_issue_rows(
    db: Session,
    recon_run: UFAReconciliationRun,
    meta: ExtractionMeta,
    field_count: int = 0,
) -> None:
    if meta.errors:
        joined = "；".join(meta.errors)
        # Keep a diagnostic recon row for ops, but do not surface as auditor findings
        # (duplicate UFA keys / soft extract warnings → skipped, not issue list).
        db.add(UFAReconciliationResult(
            run_id=recon_run.id,
            rule_code="UFA-EXTRACT-001",
            rule_name="UFA 提取过程异常",
            formula="",
            status="skipped",
            severity="info",
            message=joined,
        ))
        recon_run.rules_total = (recon_run.rules_total or 0) + 1
        recon_run.rules_skipped = (recon_run.rules_skipped or 0) + 1
        recon_run.status = "partial"

    if field_count <= 0:
        db.add(UFAReconciliationResult(
            run_id=recon_run.id,
            rule_code="UFA-EXTRACT-002",
            rule_name="UFA 未提取到有效底稿数据",
            formula="",
            status="evaluation_failed",
            severity="warning",
            message="未能从报告中提取到可用于数据稽核的结构化字段",
        ))
        recon_run.rules_total = (recon_run.rules_total or 0) + 1
        recon_run.rules_skipped = (recon_run.rules_skipped or 0) + 1
        recon_run.status = "partial"
    db.flush()


# formula_parse_failed = rule-config block (semantic/parser); not an auditor finding.
_RECON_SKIP_STATUSES = {"pass", "skipped", "formula_parse_failed"}
# Extraction pipeline diagnostics — keep in recon results, not the audit issue list.
_RECON_NON_AUDITOR_RULE_CODES = {"UFA-EXTRACT-001"}


def _reconciliation_results_to_issues(
    rows: list[UFAReconciliationResult],
    *,
    table_lookup: dict[str, int] | None = None,
) -> list[IssueCandidate]:
    from app.services.ufa.table_index import resolve_table_index

    issues: list[IssueCandidate] = []
    for row in rows:
        if row.status in _RECON_SKIP_STATUSES:
            continue
        if (row.rule_code or "") in _RECON_NON_AUDITOR_RULE_CODES:
            continue
        node_id = f"table_{row.source_table_index}" if row.source_table_index is not None else ""
        if not node_id and table_lookup:
            missing = None
            if row.message and "缺失" in row.message:
                missing = [part.strip() for part in row.message.split(",") if part.strip()]
            idx = resolve_table_index(row.formula or "", missing, table_lookup)
            if idx is not None:
                node_id = f"table_{idx}"
        run_obj = getattr(row, "run", None)
        scope = getattr(run_obj, "scope", None) or "current"
        recon_detail = {
            "formula": row.formula or "",
            "leftValue": row.left_value,
            "rightValue": row.right_value,
            "status": row.status,
            "ruleCode": row.rule_code,
            "ruleName": row.rule_name or "",
            "scope": scope,
        }
        issues.append(IssueCandidate(
            rule_code=row.rule_code,
            severity=map_ufa_issue_severity(row),
            section_id=node_id or "数据稽核",
            title=format_ufa_issue_title(row),
            description=format_ufa_issue_description(row),
            diff_value=format_ufa_issue_diff(row),
            node_id=node_id,
            recon_detail=recon_detail,
            issue_source="data_validator",
            element_type="data",
        ))
    return issues


# 空披露（负面声明）判定：与 fund_extractor.reconciliation.missing_field_attribution
# 的口径一致——短文本 + 负面词；「无」仅独立成句时命中，避免误伤「无形资产/无法」。
_NEGATIVE_DECLARATION_RE = re.compile(r"未持有|不适用|未发生|不存在|^无[。;；]?$|^无余额[。;；]?$")
_NEGATIVE_DECLARATION_MAX_LEN = 30


def _read_docx_blocks(path) -> list[str]:
    """按文档顺序提取 DOCX 正文块：段落文本 + 每张表的拼接文本。

    raw_text（markdown 化）会丢失表标题，sections 也可能为空；采集清单
    「无」披露兜底需要保序的「标题块 + 内容块」结构。失败时返回空列表，
    调用方按无证据保守处理（维持报缺失）。
    """
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        doc = docx.Document(str(path))
        blocks: list[str] = []
        for child in doc.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                blocks.append(Paragraph(child, doc).text)
            elif tag == "tbl":
                table = Table(child, doc)
                cells = [
                    cell.text.strip()
                    for row in table.rows
                    for cell in row.cells
                    if cell.text.strip()
                ]
                blocks.append(" ".join(cells)[:500])
        return blocks
    except Exception:
        logger.warning("[Channel U] DOCX 正文块提取失败: %s", path, exc_info=True)
        return []


def _docx_declares_table_empty(blocks: list[str], bare_name: str) -> bool:
    """DOCX 正文块证据：表名块紧随短负面声明 → 空披露（基金无此业务）。

    两种形态：标题与「无。」同块（「…项目构成 无。」）；或标题独立成块、
    随后第一个非空块为负面声明。第一个非空块不是负面声明即停止——防止
    把后面无关章节的「无。」错配给本表。
    """
    if not bare_name:
        return False
    for i, text in enumerate(blocks):
        if bare_name not in text:
            continue
        tail = text.split(bare_name, 1)[1].strip()
        if (
            tail
            and len(tail) <= _NEGATIVE_DECLARATION_MAX_LEN
            and _NEGATIVE_DECLARATION_RE.search(tail)
        ):
            return True
        for nxt_raw in blocks[i + 1 : i + 4]:
            nxt = nxt_raw.strip()
            if not nxt:
                continue
            return (
                len(nxt) <= _NEGATIVE_DECLARATION_MAX_LEN
                and bool(_NEGATIVE_DECLARATION_RE.search(nxt))
            )
    return False


def _missing_collection_table_issues(
    fund_code: str,
    report_type: str,
    extracted_fields: list,
    registry,
    matched_table_names: list[str] | None = None,
    raw_text: str = "",
    section_titles: list[str] | None = None,
    docx_blocks: list[str] | None = None,
) -> list[IssueCandidate]:
    """Compare fund registry collection list vs extracted standard table names.

    Tables matched by naming rules but containing only "无" (empty data) are
    included via ``matched_table_names`` so they are not falsely flagged as
    missing. Additionally, when the raw_text is available, we check whether
    the table name appears in the report content — if it does, the table
    exists but has no extractable data (e.g. "无"), and we skip the issue.

    ``section_titles`` 兜底：raw_text 由 sections.full_text 拼接而成，"无。"章节
    正文只贡献 2 字符，章节标题不进 raw_text，导致 bare_name 查不到。需额外
    对照章节标题列表，命中也跳过（章节存在但内容为空）。
    """
    if not registry or not fund_code or not registry.has_fund(fund_code):
        return []

    from app.services.ufa.config.chapter_mapping import (
        normalize_collected_table,
        normalize_collected_table_fuzzy,
    )
    from app.services.ufa.config.models import ReportType

    rt_map = {"年报": ReportType.ANNUAL, "中报": ReportType.SEMI_ANNUAL, "季报": ReportType.QUARTERLY}
    rt = rt_map.get(report_type)
    if rt is None:
        return []

    expected = registry.get_tables(fund_code, rt)
    if not expected:
        return []

    extracted_categories = {
        normalize_collected_table(getattr(field, "table_name", ""), report_type)
        for field in extracted_fields
        if getattr(field, "table_name", "")
    }
    # Merge matched table names (includes "无" tables that produced no fields)
    if matched_table_names:
        for name in matched_table_names:
            norm_name = normalize_collected_table(name, report_type)
            if norm_name:
                extracted_categories.add(norm_name)

    issues: list[IssueCandidate] = []
    for table_name in expected:
        norm = normalize_collected_table(table_name, report_type)
        matched = normalize_collected_table_fuzzy(table_name, report_type, extracted_categories)
        if not matched:
            # Fallback 1: check if table name appears in raw text (indicates
            # table exists but has "无" content, not a true extraction gap)
            bare_name = table_name.split(" ", 1)[-1] if " " in table_name else table_name
            if raw_text and bare_name and bare_name in raw_text:
                continue  # Table exists in report but is empty
            # Fallback 2: check section titles — "无。"章节正文只有 2 字符，
            # raw_text 不含章节标题，需在标题列表中查找
            if section_titles and bare_name:
                if any(bare_name in (t or "") for t in section_titles):
                    continue
            # Fallback 3: DOCX 正文块证据——表名块紧随短负面声明（无。/未持有…）
            # 视为空披露。raw_text 会丢失表标题（markdown 化只留单元格），
            # sections 也可能为空，唯有原文段落/表格块保留「标题 + 无。」结构。
            if docx_blocks and _docx_declares_table_empty(docx_blocks, bare_name):
                continue
            issues.append(IssueCandidate(
                rule_code="UFA-SCOPE-MISSING",
                severity="warning",
                section_id="数据稽核",
                title=f"[提取缺失] 应采集表未找到：{table_name}",
                description=(
                    f"基金 {fund_code} 采集清单要求表「{table_name}」，"
                    f"本次 {report_type} 提取未命中该标准表名"
                ),
                recon_detail={
                    "status": "field_missing",
                    "ruleCode": "UFA-SCOPE-MISSING",
                    "ruleName": "采集清单缺失",
                    "formula": "",
                    "leftValue": None,
                    "rightValue": None,
                },
                issue_source="data_validator",
                element_type="data",
            ))
    return issues


def _is_new_fund(fund, report: Report) -> bool:
    if fund is None or fund.established_date is None or report.period_end is None:
        return False
    period_end = report.period_end
    return (period_end - fund.established_date).days < 365


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "None", "null"}:
        return None
    text = (
        text.replace(",", "")
        .replace("，", "")
        .replace("%", "")
        .replace("元", "")
        .replace("份", "")
        .strip()
    )
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _period_for_report(report: Report) -> str:
    period_end = report.period_end
    year = str(period_end.year)
    report_type = (report.report_type or "").lower()
    if report_type in {"q1", "1q", "一季报"} or "1季" in report_type:
        return f"{year}Q1"
    if report_type in {"q2", "2q", "二季报"} or "2季" in report_type:
        return f"{year}Q2"
    if report_type in {"q3", "3q", "三季报"} or "3季" in report_type:
        return f"{year}Q3"
    if report_type in {"q4", "4q", "四季报"} or "4季" in report_type or "季报" in report_type:
        quarter = ((period_end.month - 1) // 3) + 1
        return f"{year}Q{quarter}"
    return year


def _to_ufa_report_type(report_type: str) -> str:
    raw = (report_type or "").strip()
    value = raw.lower()
    mapping = {
        "annual": "年报",
        "yearly": "年报",
        "semi": "中报",
        "semiannual": "中报",
        "q1": "季报",
        "q2": "季报",
        "q3": "季报",
        "q4": "季报",
    }
    if value in mapping:
        return mapping[value]
    # Chinese labels (and 半年报 before 年报 — "年报" is a substring of "半年报")
    if raw in {"半年报", "半年度报告"} or "半年" in raw:
        return "中报"
    if raw in {"中报"}:
        return "中报"
    if raw in {"年报", "年度报告"}:
        return "年报"
    if raw in {"季报", "一季报", "二季报", "三季报", "四季报"} or "季报" in raw:
        return "季报"
    return raw


def _merge_attribution_stats(stats_list) -> dict | None:
    """合并 current/cross 两个 scope 的 field_missing 归因计数。

    两次调用均未启用归因（全 None）时返回 None，extract_run.summary 不写该键。
    """
    merged = {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
    seen = False
    for stats in stats_list:
        if not stats:
            continue
        seen = True
        for key in merged:
            merged[key] += int(stats.get(key, 0))
    return merged if seen else None
