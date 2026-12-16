"""审核 Pipeline 服务

从 reports.py 提取的核心审核管道逻辑，职责单一：
解析 → 预处理 → 结构化提取 → 通道 U/B + C 审核 → LLM 并发复核 → 结果入库

性能备注(2026-05): Pipeline 内部 CPU 密集操作已用 asyncio.to_thread() 包裹，
但同步 SQLAlchemy ORM 操作(db.query/commit)仍在事件循环中执行。
在当前并发量下（单 worker + BackgroundTasks）影响有限，
若未来需要高并发，应：(1) 迁移到 async SQLAlchemy session，或
(2) 将整个 pipeline 包装到 asyncio.to_thread() 中在线程池执行。
"""

import asyncio
import html as html_lib
import logging
import uuid
from types import SimpleNamespace
from datetime import datetime, timezone

from ..core.config import settings
from ..models.models import AuditSession, AuditSkill, AuditSkillVersion, Report, Rule
from . import integration_idempotency
from .pipeline_c_l import apply_quote_gate, compose_audit_verdict, should_persist_after_review
from .result_aggregator import persist_pipeline_issues
from .scanner import update_scan_log_stage

logger = logging.getLogger(__name__)

# ---- 并发信号量（per-process only）----
_NUMERIC_SEMAPHORE = asyncio.Semaphore(3)
_CHANNEL_C_SEMAPHORE = asyncio.Semaphore(1)

# ---- 通道 L filter 技能版本治理（LOCKED）----
# pipeline 生产契约：绑定 filter-non-ufa-issues 的固定系统版本 ID，
# 不跟随 published_version_id 指针浮动；升级 = 显式代码/配置变更，
# 普通发布/回滚绝不隐式改变生产行为。每次 pipeline 运行经台账记录
# 实际执行的 skill_version_id。与 scripts/seed_channel_l_skills.py
# 的 PIPELINE_FILTER_V1_VERSION_ID 必须保持一致。
PIPELINE_FILTER_SKILL_VERSION_ID = "00000000-0000-0000-0000-0000000000f1"
# pipeline 本地持有的治理常量：默认 filter 技能 slug
# （与 channel_l_runtime._DEFAULT_FILTER_SKILL_SLUG 同源，避免跨模块私有访问）
_PIPELINE_FILTER_SKILL_SLUG = "filter-non-ufa-issues"

# ---- 审核通道开关（system_config 键值；U/B/C/禁用词 fail-open，L fail-closed）----
_AUDIT_CHANNEL_FLAG_KEYS = {
    "u": "audit_channel_u_enabled",
    "b": "audit_channel_b_enabled",
    "c": "audit_channel_c_enabled",
    "l": "audit_channel_l_enabled",
}
# 确定性禁用词扫描独立开关（与通道 C 解耦：Task 3 起禁用词不再依赖文字 AI 审核）
_AUDIT_CHANNEL_FLAG_KEYS["banned_words"] = "audit_channel_banned_words_enabled"


def _read_channel_flags(db) -> dict[str, bool]:
    """读取审核通道开关。

    U/B/C/禁用词：只有值明确为 "false"（大小写不敏感、去空白）才关闭（fail-open，审核可用性优先）。
    L：只有值明确为 "true" 才开启（fail-closed，LLM 复核按需开启）；
    key 缺失、其他值或读取异常时，U/B/C/禁用词默认开、L 默认关。
    """
    flags = {ch: ch != "l" for ch in _AUDIT_CHANNEL_FLAG_KEYS}
    try:
        from ..models.models import SystemConfig

        rows = (
            db.query(SystemConfig)
            .filter(SystemConfig.key.in_(_AUDIT_CHANNEL_FLAG_KEYS.values()))
            .all()
        )
        values = {row.key: (row.value or "").strip().lower() for row in rows}
        for channel, key in _AUDIT_CHANNEL_FLAG_KEYS.items():
            raw = values.get(key)
            if channel == "l":
                flags[channel] = raw == "true"
            elif raw == "false":
                flags[channel] = False
    except Exception:
        logger.warning("[Pipeline] 读取审核通道开关失败，U/B/C/禁用词默认开、L 默认关", exc_info=True)
    return flags


def _attach_child(parent: dict, target_id: str, child: dict) -> bool:
    """递归将子节点挂载到文档树"""
    if parent["id"] == target_id:
        parent["children"].append(child)
        return True
    for sub in parent.get("children", []):
        if _attach_child(sub, target_id, child):
            return True
    return False


def _build_document_tree(sections) -> list[dict]:
    """由扁平 sections 构建层级文档树（顺序无关）。

    先建立 id→node 索引，再按 parent_id 挂载子节点，确保即使 sections
    顺序被打乱（子节点先于父节点出现）也能正确嵌套；parent_id 指向不
    存在的节点时，该节点作为根节点处理，避免层级坍塌。
    """
    nodes_by_id: dict[str, dict] = {}
    for sec in sections:
        nodes_by_id[sec.id] = {
            "id": sec.id,
            "title": sec.title,
            "level": sec.level,
            "children": [],
        }

    roots: list[dict] = []
    for sec in sections:
        node = nodes_by_id[sec.id]
        parent_id = getattr(sec, "parent_id", None)
        if parent_id and parent_id in nodes_by_id:
            nodes_by_id[parent_id]["children"].append(node)
        else:
            roots.append(node)
    return roots


def _resolve_pipeline_filter_version(db):
    """解析 pipeline 生产契约的 filter 技能版本（degrade-safe，绝不抛出）。

    - 固定 ID（PIPELINE_FILTER_SKILL_VERSION_ID）优先 —— 生产契约路径；
    - 未落库时（种子未运行，或存量库 v1 为随机 UUID）回退到
      filter-non-ufa-issues 的当前 published 指针并告警；
    - 模板守卫：published 版本带自定义 user_prompt_template 时拒绝回退
      （自定义模板 = 生产 prompt 变更，必须走固定 ID 显式升级，
      绝不由 published 指针隐式引入），logger.error 并返回 None；
    - 任何 DB 异常（如 code-before-migration 部署、audit_skill_version
      表缺失）→ logger.warning + 返回 None，降级为内置 prompt 路径，
      pipeline 不因此崩溃（与通道 C 的异常不阻塞口径一致）。
    """
    try:
        version = db.get(AuditSkillVersion, uuid.UUID(PIPELINE_FILTER_SKILL_VERSION_ID))
        if version is not None:
            return version
        logger.warning(
            "[Pipeline] 固定 filter 技能版本 %s 未落库，回退 %s 的 published 指针",
            PIPELINE_FILTER_SKILL_VERSION_ID,
            _PIPELINE_FILTER_SKILL_SLUG,
        )
        skill = (
            db.query(AuditSkill)
            .filter(AuditSkill.slug == _PIPELINE_FILTER_SKILL_SLUG)
            .first()
        )
        if skill is None or skill.published_version_id is None:
            return None
        published = db.get(AuditSkillVersion, skill.published_version_id)
        if published is None:
            return None
        if (published.user_prompt_template or "").strip():
            logger.error(
                "[Pipeline] %s 的 published 版本 %s 带自定义模板，"
                "拒绝作为 pipeline 回退版本（升级须改 PIPELINE_FILTER_SKILL_VERSION_ID）",
                _PIPELINE_FILTER_SKILL_SLUG,
                published.id,
            )
            return None
        return published
    except Exception:
        logger.warning(
            "[Pipeline] 解析 filter 技能版本失败，降级为内置 prompt 路径（不阻塞审核）",
            exc_info=True,
        )
        return None


def _stamp_issue_origin(
    candidates: list,
    *,
    issue_source: str,
    element_type: str,
) -> list:
    """为 IssueCandidate 列表打上来源标记，返回新对象列表。

    仅在字段为 None 时填充默认值；已有值的 candidate 保留原值（provenance 优先）。
    不修改传入的原对象。
    """
    return [
        candidate.model_copy(update={
            "issue_source": candidate.issue_source or issue_source,
            "element_type": candidate.element_type or element_type,
        })
        for candidate in candidates
    ]


def _resolve_issue_origin(candidate) -> tuple[str | None, str | None]:
    """解析落库 provenance，仅对 None 值应用兼容 fallback。"""
    issue_source = candidate.issue_source
    if issue_source is None and candidate.rule_code.startswith("UFA-"):
        issue_source = "data_validator"

    element_type = candidate.element_type
    if element_type is None and issue_source == "data_validator":
        element_type = "data"

    return issue_source, element_type


def _build_highlight_pos(candidate) -> dict | None:
    """构建 highlight_pos：表锚点与 recon 溯源可独立存在。

    历史缺陷：仅在 node_id 非空时写入，导致无表锚点的 UFA 问题丢失
    ruleCode/scope，前端问题清单无法与 UFA 结果去重。

    独立禁用词扫描器已把 quote/startOffset/endOffset 写入候选的
    highlight_pos（Task 2），此处必须合并（setdefault）而不是重建，
    否则主管线落库时会丢失原文引用与偏移。
    """
    if not candidate.node_id and not candidate.recon_detail and not candidate.highlight_pos:
        return None

    pos = dict(candidate.highlight_pos or {})
    if candidate.node_id:
        pos.setdefault("type", "table" if candidate.node_id.startswith("table_") else "text")
        pos.setdefault("nodeId", candidate.node_id)
    elif candidate.recon_detail:
        pos.setdefault("type", "recon")
        pos.setdefault("nodeId", "")
    if candidate.recon_detail:
        pos["recon"] = candidate.recon_detail
    return pos or None


def _markdown_table_to_html(markdown_text: str) -> str:
    """将 Markdown 格式的表格转换为 HTML <table> 元素"""
    import html as html_lib
    import re
    lines = markdown_text.strip().split("\n")
    if not lines:
        return ""
        
    html_parts = ["<table class='doc-table'>"]
    in_thead = False
    in_tbody = False
    
    for line in lines:
        line_strip = line.strip()
        if not line_strip.startswith("|") or not line_strip.endswith("|"):
            continue
            
        cols = [c.strip() for c in line_strip.split("|")[1:-1]]
        
        # 检查是否为分隔行 (如 | --- | --- |)
        if all(re.match(r"^:?-+:?$", c) for c in cols):
            if in_thead:
                html_parts.append("</thead>")
                in_thead = False
            continue
            
        if not in_thead and not in_tbody and len(html_parts) == 1:
            html_parts.append("<thead>")
            in_thead = True
            row_html = "<tr>" + "".join(f"<th>{html_lib.escape(c)}</th>" for c in cols) + "</tr>"
            html_parts.append(row_html)
        else:
            if not in_tbody:
                if in_thead:
                    html_parts.append("</thead>")
                    in_thead = False
                html_parts.append("<tbody>")
                in_tbody = True
            row_html = "<tr>" + "".join(f"<td>{html_lib.escape(c)}</td>" for c in cols) + "</tr>"
            html_parts.append(row_html)
            
    if in_thead:
        html_parts.append("</thead>")
    if in_tbody:
        html_parts.append("</tbody>")
        
    html_parts.append("</table>")
    return "\n".join(html_parts)


def _apply_confidence_downgrade(issues: list[dict], threshold: float) -> None:
    """通道 C 置信度降级：confidence < threshold 的 danger/warning 就地降为 info。

    阈值来自快照 exec_params["confidence_downgrade_threshold"]（可配置）；
    等于阈值不降级，本为 info 的条目不受影响。
    """
    for ti in issues:
        confidence = ti.get("confidence", 1.0)
        severity = ti.get("severity", "warning")
        if confidence < threshold and severity in ("danger", "warning"):
            ti["severity"] = "info"


async def run_audit_pipeline(
    task_id: str,
    report_id: str,
    session_id: str,
    force_rerun: bool = False,
    rule_scope: list[str] | None = None,
    llm_review: bool = True,
    audit_only: bool = False,
    *,
    raise_on_error: bool = False,
    persist_failure: bool = True,
) -> None:
    """后台审核 Pipeline（从 reports.py 提取）

    阶段:
        1. 文件类型检测与路由
        2. 模板匹配与预处理
        2.5. 文本提取与结构化
        3. LLM 结构化数据提取
        3.5. 三通道审核（通道U UFA勾稽 + 通道B DB验证 + 通道C 文字AI审核，可经 system_config 开关禁用）
        4. 问题入库 + LLM 并发复核
        5. 完成

    零 LLM 模式（settings.SERVER_ZERO_LLM_MODE）：仅执行解析（含 2.5 文本结构化）
    + 通道 U + 单次确定性禁用词扫描；Stage 2.5 LLM 提取、Stage 3 调度、
    通道 B/C/L 一律跳过，绝不发生任何 LLM 外发。
    """
    from ..core.database import SessionLocal
    from ..services.parser import parse_pdf
    from ..services.preprocessor import preprocess
    from ..services.docx_parser import detect_file_type
    from ..services.docx_preprocessor import preprocess_docx
    from ..services.extraction import extract_structured_data, validate_extraction_data
    from ..services.rule_models import IssueCandidate
    from ..services.robot_service import call_llm_for_review
    from ..services import channel_l_runtime
    from ..services.banned_word_service import run_banned_word_scan
    from ..services.db_validator import run_db_validation
    from ..services.report_template import ReportTemplateRegistry, PreprocessingContext
    from ..services.text_auditor import run_text_audit
    from ..services.text_audit_config_service import get_snapshot, normalize_report_type
    from ..routers.tasks import update_task_progress, complete_task, fail_task, init_task

    def _rollback_report_status():
        """Pipeline 失败时回滚报告状态为'待审核'，避免永久卡在'审核中'"""
        recovery_db = SessionLocal()
        try:
            r = recovery_db.query(Report).filter(Report.id == report_id).first()
            if r and r.status == "审核中":
                r.status = "待审核"
                recovery_db.commit()
                logger.info(f"[Pipeline] 已回滚报告状态: report_id={report_id}")
        except Exception:
            logger.exception(
                "[Pipeline] 回滚报告状态失败 report_id=%s", report_id
            )
        finally:
            recovery_db.close()

    logger.info(f"[Pipeline] 开始审核 pipeline: report_id={report_id}, task_id={task_id}")

    def _safe_init_task(*args, **kwargs) -> None:
        try:
            init_task(*args, **kwargs)
        except Exception:  # noqa: BLE001 — Redis 故障不得阻塞审核主流程
            logger.warning(
                "[Pipeline] Redis init_task 写入失败（已忽略，继续审核）task_id=%s",
                task_id, exc_info=True,
            )

    def _safe_update_task_progress(*args, **kwargs) -> None:
        try:
            update_task_progress(*args, **kwargs)
        except Exception:  # noqa: BLE001 — Redis 故障不得阻塞审核主流程
            logger.warning(
                "[Pipeline] Redis 进度更新失败（已忽略，继续审核）task_id=%s",
                task_id, exc_info=True,
            )

    db = None
    try:
        # 立即尝试初始化任务条目（回填 report_id 归属）；Redis 故障不得让有缓存或
        # 可持久化会话的报告中断或卡在「审核中」。
        _safe_init_task(task_id, report_id=str(report_id))
        update_scan_log_stage(task_id, status="validating", sub_stage="audit_init")

        db = SessionLocal()
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            raise RuntimeError("报告不存在")

        channel_flags = _read_channel_flags(db)
        logger.info(
            "[Pipeline] 审核通道开关: U=%s B=%s C=%s L=%s 禁用词=%s",
            channel_flags["u"], channel_flags["b"], channel_flags["c"], channel_flags["l"],
            channel_flags["banned_words"],
        )
        # Stage 2.5 LLM 结构化提取门禁：零 LLM 模式或未配置 Key 均不执行
        llm_extraction_enabled = bool(
            settings.LLM_API_KEY and not settings.SERVER_ZERO_LLM_MODE
        )

        skip_extraction = audit_only and bool(
            report.parsed_structure and report.parsed_structure.get("sections")
        )
        structured = None
        preprocessing_ctx = None
        _cached_sections_dict: list[dict] | None = None
        file_path_str: str | None = None

        def _get_sections_dict() -> list[dict]:
            nonlocal _cached_sections_dict
            if _cached_sections_dict is None:
                if structured is not None and hasattr(structured, "sections"):
                    if structured.sections and hasattr(structured.sections[0], "model_dump"):
                        _cached_sections_dict = [s.model_dump() for s in structured.sections]
                    else:
                        _cached_sections_dict = [
                            {
                                "id": s.id,
                                "title": s.title,
                                "full_text": s.full_text,
                                "paragraphs": [{"text": p.text} for p in s.paragraphs],
                            }
                            for s in structured.sections
                        ]
                elif report.parsed_structure and report.parsed_structure.get("sections"):
                    _cached_sections_dict = report.parsed_structure["sections"]
                else:
                    _cached_sections_dict = []
            return _cached_sections_dict

        if skip_extraction:
            _safe_update_task_progress(task_id, "parallel_audit", 0.5)
            logger.info("[Pipeline] audit_only: 跳过提取阶段，直接进入审文审核")
            sections_data = report.parsed_structure.get("sections", [])
            structured = SimpleNamespace(
                sections=[
                    SimpleNamespace(
                        id=s.get("id"),
                        title=s.get("title"),
                        full_text=s.get("full_text", ""),
                        paragraphs=[SimpleNamespace(text=p.get("text", "")) for p in s.get("paragraphs", [])],
                    )
                    for s in sections_data
                ]
            )
            fund_type = report.fund.type if report.fund else ""
            template = ReportTemplateRegistry.match(report.report_type, fund_type)
            preprocessing_ctx = PreprocessingContext.from_template(
                template=template,
                report_type=report.report_type,
                fund_type=fund_type,
            )

            # 解析文件路径供 Channel U（UFA 提取+勾稽）使用
            # audit_only 路径跳过了 else 分支的文件路径解析，需在此补充
            if report.file_url:
                try:
                    from ..core.file_safety import safe_resolve_upload_path
                    _file_path_obj = safe_resolve_upload_path(report.file_url)
                    if _file_path_obj and _file_path_obj.exists():
                        file_path_str = str(_file_path_obj)
                        logger.debug(
                            "[Pipeline] audit_only: 文件路径解析成功: %s", file_path_str
                        )
                    else:
                        logger.warning(
                            "[Pipeline] audit_only: 文件不存在，Channel U 将跳过: %s",
                            report.file_url,
                        )
                except Exception as e:
                    logger.warning(
                        "[Pipeline] audit_only: 文件路径解析失败，Channel U 将跳过: %s", e
                    )
        else:
            # ---- Stage 1: 文件类型检测与路由 ----
            _safe_update_task_progress(task_id, "doc_parse", 0.1)
            update_scan_log_stage(task_id, sub_stage="doc_parse")
            logger.info("[Pipeline] Stage 1: 文件类型检测与路由开始")

            file_type = "pdf"
            file_path_str = None

            if report.parsed_structure:
                file_type = report.parsed_structure.get("source_format", "pdf")

            if report.file_url:
                from ..core.file_safety import safe_resolve_upload_path

                try:
                    file_path_obj = safe_resolve_upload_path(report.file_url)
                except Exception:
                    file_path_obj = None

                if file_path_obj and file_path_obj.exists():
                    file_path_str = str(file_path_obj)
                    if not report.parsed_structure:
                        try:
                            file_type = detect_file_type(file_path_str)
                        except Exception as e:
                            raise RuntimeError(f"文件类型检测失败: {str(e)}") from e
                else:
                    # DOCX 重跑必须拿到原文件。缺文件时若靠缓存 raw_text 静默降级，
                    # convert_docx_to_html(None) 会命中 python-docx 的空白默认模板
                    # （Document(None) 不报错），产出空 HTML 覆盖 content_html，
                    # 章节树同时坍塌成单节点「全文」。宁可报错也不要损坏已有解析结果。
                    if file_type == "docx":
                        raise RuntimeError(
                            f"源文件已丢失，请重新上传后再审核: {report.file_url}"
                        )
                    if not report.parsed_structure:
                        raise RuntimeError(f"文件不存在: {report.file_url}")

            if not file_path_str and not report.parsed_structure:
                raise RuntimeError("无文件路径且无缓存数据")

            _safe_update_task_progress(task_id, "doc_parse", 1.0, 0)
            logger.info(f"[Pipeline] Stage 1 完成: file_type={file_type}")

            # ---- Stage 2: 模板匹配与预处理 ----
            _safe_update_task_progress(task_id, "preprocess", 0.2)
            update_scan_log_stage(task_id, sub_stage="preprocess")
            logger.info("[Pipeline] Stage 2: 模板匹配与预处理开始")

            try:
                fund_type = report.fund.type if report.fund else ""
                template = ReportTemplateRegistry.match(report.report_type, fund_type)
            except ValueError as e:
                raise RuntimeError(f"模板匹配失败: {str(e)}") from e

            data_rules_override = None
            text_audit_override = None
            try:
                from ..models.models import ExtractionProfile
                profile = db.query(ExtractionProfile).filter(
                    ExtractionProfile.doc_type == report.report_type,
                    ExtractionProfile.enabled == True,
                ).first()
                if profile:
                    data_rules_override = profile.data_rules
                    text_audit_override = profile.text_sections
                    logger.info(f"[Pipeline] Stage 2: 加载 ExtractionProfile: doc_type={profile.doc_type}")
            except Exception as e:
                logger.debug(f"[Pipeline] Stage 2: ExtractionProfile 查询跳过: {e}")

            preprocessing_ctx = PreprocessingContext.from_template(
                template=template,
                report_type=report.report_type,
                fund_type=fund_type,
                data_rules=data_rules_override,
                text_audit_scope=text_audit_override,
            )

            if report.parsed_structure and report.parsed_structure.get("document_tree"):
                cached_sections = report.parsed_structure.get("document_tree", [])
                preprocessing_ctx.apply_section_matching(cached_sections)

            _safe_update_task_progress(task_id, "preprocess", 1.0, 0)
            logger.info(f"[Pipeline] Stage 2 完成: template={template.template_id}({template.display_name}), "
                         f"section_map={len(preprocessing_ctx.section_map)} matched, "
                         f"missing_required={len(preprocessing_ctx.missing_required)}")

            # ---- Stage 2.5: 文本提取与结构化 ----
            raw_text = ""
            _skip_preprocess = False

            # 优先从独立列读取（H-5），回退到 parsed_structure 兼容旧数据
            if report.raw_text:
                raw_text = report.raw_text
            elif report.parsed_structure:
                raw_text = report.parsed_structure.get("raw_text", "")

            # DOCX 必须走 preprocess_docx：raw_text 由 section 正文拼接而成，
            # 若误用 PDF preprocess(raw_text) 会因丢失样式导致章节坍塌（仅剩 2 项）。
            if file_type == "docx" and file_path_str:
                _safe_update_task_progress(task_id, "doc_extract", 0.25)
                structured = await asyncio.to_thread(preprocess_docx, file_path_str, report_id)
                raw_text = ""
                for sec in structured.sections:
                    raw_text += sec.full_text + "\n"
                _skip_preprocess = True
            elif not raw_text and file_path_str:
                _safe_update_task_progress(task_id, "doc_extract", 0.25)
                parse_result = await asyncio.to_thread(parse_pdf, file_path_str)
                raw_text = parse_result["raw_text"]
                _skip_preprocess = False

            if not raw_text and not _skip_preprocess:
                raise RuntimeError("无法获取文本内容")

            if not _skip_preprocess:
                _safe_update_task_progress(task_id, "doc_extract", 0.3)
                logger.info("[Pipeline] Stage 2.5: PDF 5阶段预处理管道开始")
                structured = await asyncio.to_thread(preprocess, raw_text, report_id=report_id)
                logger.info(f"[Pipeline] Stage 2.5 完成: {len(structured.sections)} sections")
            else:
                logger.info("[Pipeline] Stage 2.5: Word 文本提取完成（已在解析时预处理）")

            parsed_sections_for_match = [{"title": sec.title, "id": sec.id} for sec in structured.sections]
            preprocessing_ctx.apply_section_matching(parsed_sections_for_match)

            _safe_update_task_progress(task_id, "doc_extract", 1.0, 0)

            # 构建文档树（顺序无关：先建索引再挂载，避免子节点先于父节点导致层级坍塌）
            document_tree = _build_document_tree(structured.sections)

            # DOCX 使用原生高保真 HTML 转换；PDF 保持原有文本流水线
            if file_type == "docx":
                from .docx_html_converter import convert_docx_to_html
                content_html = await asyncio.to_thread(
                    convert_docx_to_html, file_path_str, structured.sections
                )
                if not content_html.strip():
                    # 空转换结果绝不能落库——会把已有原文覆盖为空白
                    raise RuntimeError(
                        "DOCX 转 HTML 结果为空，已保留原有解析数据，请检查源文件"
                    )
            else:
                content_parts = []
                for sec in structured.sections:
                    safe_title = html_lib.escape(sec.title or "")
                    content_parts.append(
                        f'<div data-node-id="{html_lib.escape(str(sec.id))}">'
                        f'<h{sec.level + 1}>{safe_title}</h{sec.level + 1}>'
                    )
                    # 支持表格结构：按块切分，支持 markdown 表格解析成 HTML 表格
                    blocks = (sec.full_text or "").split("\n\n")
                    for block in blocks:
                        block_strip = block.strip()
                        if not block_strip:
                            continue
                        lines = block_strip.split("\n")
                        if len(lines) >= 2 and all(l.strip().startswith("|") and l.strip().endswith("|") for l in lines):
                            table_html = _markdown_table_to_html(block_strip)
                            content_parts.append(table_html)
                        else:
                            for line in block_strip.split("\n"):
                                line_clean = line.strip()
                                if line_clean:
                                    content_parts.append(f"<p>{html_lib.escape(line_clean)}</p>")
                    content_parts.append("</div>")
                content_html = "\n".join(content_parts)

            # 大字段存入独立列，parsed_structure 仅保留元数据（H-5 修复）
            report.raw_text = raw_text
            report.content_html = content_html
            new_parsed_structure = {
                "document_tree": [n for n in document_tree],
                "sections": [section.model_dump() for section in structured.sections],
                "total_chars": structured.metadata.get("total_chars", 0),
                "total_sections": len(structured.sections),
                "source_format": file_type,
                "template_id": preprocessing_ctx.template.template_id,
                "template_display_name": preprocessing_ctx.template.display_name,
                "section_framework": preprocessing_ctx.section_framework,
            }
            # 零 LLM 模式无法重建 LLM 提取产物：全量重解析重建 parsed_structure 时
            # 沿用既有 extracted_data / extraction_output，防止一次重跑抹掉历史提取结果。
            if settings.SERVER_ZERO_LLM_MODE and isinstance(report.parsed_structure, dict):
                for _artifact_key in ("extracted_data", "extraction_output", "extraction_warnings"):
                    if _artifact_key in report.parsed_structure:
                        new_parsed_structure[_artifact_key] = report.parsed_structure[_artifact_key]
            report.parsed_structure = new_parsed_structure
            db.commit()

            # 零 LLM 模式（FR-M7）：Stage 2.5 / Stage 3 的 LLM 阶段整体不执行，
            # 也不得发这两个阶段的进度与普通 scan-log 子阶段（避免「未执行却上报
            # 完成」的虚假信号）。不引入顶层 skip 标记 —— tasks.py 会把 extra
            # 合并进任务顶层字典，污染后续 parallel_audit。
            zero_llm_mode = getattr(settings, "SERVER_ZERO_LLM_MODE", False) is True

            # ---- Stage 2.5: LLM 结构化数据提取 ----
            if not zero_llm_mode:
                _safe_update_task_progress(task_id, "llm_extraction", 0.4)
                update_scan_log_stage(task_id, sub_stage="llm_extraction")

            if llm_extraction_enabled:
                try:
                    sections_dict = _get_sections_dict()
                    extraction_result = await extract_structured_data(
                        sections=sections_dict,
                        raw_text=raw_text,
                        report_type=report.report_type,
                    )

                    extracted_data = extraction_result.to_parsed_structure_data()
                    if extracted_data:
                        report.parsed_structure["extracted_data"] = extracted_data

                        warnings = validate_extraction_data(extracted_data)
                        if warnings:
                            report.parsed_structure["extraction_warnings"] = warnings
                            logger.warning(f"提取数据校验警告: {warnings}")

                        from sqlalchemy.orm.attributes import flag_modified
                        flag_modified(report, "parsed_structure")
                        db.commit()
                        logger.info(f"LLM 结构化提取完成: {extraction_result.success_count}/5 成功, "
                                    f"tokens={extraction_result.total_tokens}")
                    else:
                        logger.warning("LLM 结构化提取: 无有效数据")

                except Exception as e:
                    logger.error(f"LLM 结构化提取异常（不阻塞后续流程）: {e}", exc_info=True)
            else:
                logger.info("零 LLM 模式或 LLM_API_KEY 未配置，跳过结构化数据提取")

            if not zero_llm_mode:
                _safe_update_task_progress(task_id, "llm_extraction", 1.0)

            # ---- Stage 3: 内容提取调度 ----
            if not zero_llm_mode:
                _safe_update_task_progress(task_id, "content_extraction", 0.45)
                update_scan_log_stage(task_id, sub_stage="content_extraction")
            logger.info("[Pipeline] Stage 3: 内容提取调度开始")

            from ..services.extraction_dispatcher import ExtractionDispatcher
            from ..core.llm_client import get_audit_client

            extraction_output = None
            if not settings.SERVER_ZERO_LLM_MODE:
                try:
                    llm_for_extraction = (
                        get_audit_client() if llm_extraction_enabled else None
                    )

                    sections_for_extraction = _get_sections_dict()
                    extraction_output = await ExtractionDispatcher.dispatch(
                        sections=sections_for_extraction,
                        preprocessing_ctx=preprocessing_ctx,
                        llm_client=llm_for_extraction,
                    )

                    if extraction_output:
                        report.parsed_structure["extraction_output"] = extraction_output.to_dict()
                        from sqlalchemy.orm.attributes import flag_modified
                        flag_modified(report, "parsed_structure")
                        db.commit()
                        logger.info(
                            f"[Pipeline] Stage 3 完成: "
                            f"numerical={extraction_output.total_numerical_values} values "
                            f"({len(extraction_output.failed_checks)} failed), "
                            f"text={extraction_output.total_text_findings} findings"
                        )

                except Exception as e:
                    logger.error(f"[Pipeline] Stage 3 内容提取异常（不阻塞后续流程）: {e}", exc_info=True)
            else:
                logger.info("[Pipeline] 零 LLM 模式，跳过 Stage 3 内容提取调度")

            if not zero_llm_mode:
                _safe_update_task_progress(task_id, "content_extraction", 1.0)

        # ---- Stage 3.5: 双子任务并行审核 ----
        _safe_update_task_progress(task_id, "parallel_audit", 0.5)
        update_scan_log_stage(task_id, sub_stage="parallel_audit")

        extracted_data = None
        if report.parsed_structure:
            extracted_data = report.parsed_structure.get("extracted_data")

        sections_dict_for_audit = _get_sections_dict()

        # ---- 实际执行作用域（子任务定义前初始化，gather 后绝不重设）----
        # U/B/C 仅在调用成功返回后标记；禁用词在确定性扫描成功返回后标记。
        executed_scopes = {"u": False, "b": False, "banned_words": False, "c": False}

        # 通道 B 仅在标准模式且存在结构化提取数据时执行（零 LLM 绝不消费旧 extracted_data）
        channel_b_enabled = bool(
            not settings.SERVER_ZERO_LLM_MODE and channel_flags["b"] and extracted_data
        )

        # 单次快照：禁用词扫描（确定性）与通道 C（LLM）共用同一 revision；
        # 必须先在子任务定义与 asyncio.gather 之前加载，内层不得重复 get_snapshot。
        snapshot = None
        if channel_flags["banned_words"] or (
            channel_flags["c"] and settings.LLM_API_KEY and not settings.SERVER_ZERO_LLM_MODE
        ):
            rt = normalize_report_type(getattr(report, "report_type", None), strict=False)
            snapshot = get_snapshot(rt)

        # 文字子任务异常标志（nested def 无法直接 nonlocal，用 list 盒子）
        text_subtask_failed = [False]

        # --- 子任务 N: 数值钩稽核对（通道 U + 通道 B）---
        # 通道 A（DSL / @register_rule）已从审核流水线退役：规则包删除后
        # run_rules 仅加载 UnifiedRule(enabled+production)，生产库恒为 0，无产出。
        # Rules 管理页 / UnifiedRule / dry-run API 仍保留，不在此路径执行。
        async def _run_numeric_subtask() -> list[IssueCandidate]:
            """数值类审核：UFA 勾稽 + DB 验证，不依赖 LLM"""
            async with _NUMERIC_SEMAPHORE:
                numeric_issues: list[IssueCandidate] = []

                # 通道 U: UFA 底稿提取与确定性数据稽核（DOCX only）
                if channel_flags["u"]:
                    # 提前抓取 disabled_codes（供通道 U 过滤）
                    disabled_codes = [
                        r.code for r in db.query(Rule).filter(Rule.enabled == False).all()  # noqa: E712
                    ]
                    try:
                        from ..services.channel_u_service import run_channel_u

                        channel_u = run_channel_u(
                            db=db,
                            report=report,
                            file_path=file_path_str,
                            disabled_rule_codes=disabled_codes,
                        )
                        # 返回 None（非 DOCX）不算执行；抛异常同样不标记
                        if channel_u is not None:
                            executed_scopes["u"] = True
                        if channel_u:
                            stamped_u = _stamp_issue_origin(
                                channel_u.issues,
                                issue_source="data_validator",
                                element_type="data",
                            )
                            numeric_issues.extend(stamped_u)
                            logger.info(
                                "[Pipeline] 通道U（UFA稽核）: %s issues, summary=%s",
                                len(channel_u.issues),
                                channel_u.summary,
                            )
                    except Exception as e:
                        logger.error(f"[Pipeline] 通道U异常（不阻塞）: {e}", exc_info=True)
                else:
                    logger.info("[Pipeline] 通道U已禁用（audit_channel_u_enabled=false），跳过")

                # 通道 B: DB 验证（零 LLM 模式绝不消费旧 extracted_data）
                if channel_b_enabled:
                    try:
                        db_result = await asyncio.to_thread(run_db_validation, report_id, extracted_data)
                        db_issues = db_result.issues
                        stamped_b = _stamp_issue_origin(
                            db_issues,
                            issue_source="data_validator",
                            element_type="data",
                        )
                        numeric_issues.extend(stamped_b)
                        executed_scopes["b"] = True
                        logger.info(f"[Pipeline] 通道B（DB验证）: {len(db_issues)} issues, checked={db_result.checked_fields}")
                    except Exception as e:
                        logger.error(f"[Pipeline] 通道B异常（不阻塞）: {e}", exc_info=True)
                elif not channel_flags["b"]:
                    logger.info("[Pipeline] 通道B已禁用（audit_channel_b_enabled=false），跳过")
                else:
                    logger.info("[Pipeline] 通道B跳过（零 LLM 模式或无结构化提取数据）")

                _safe_update_task_progress(task_id, "parallel_audit", 0.7,
                                           extra={"subtask_numeric": {"status": "completed", "issues": len(numeric_issues)}})
                return numeric_issues

        # --- 子任务 T: 文字类 AI 校验（通道C）---
        async def _run_text_subtask() -> list[IssueCandidate]:
            """文字类审核：LLM逐章节审核，含单章节重试"""
            text_issues: list[IssueCandidate] = []

            if not channel_flags["c"] or settings.SERVER_ZERO_LLM_MODE:
                logger.info("[Pipeline] 通道C已禁用（audit_channel_c_enabled=false 或零 LLM 模式），跳过文字类AI审核")
                _safe_update_task_progress(task_id, "parallel_audit", 0.7,
                                           extra={"subtask_text": {"status": "skipped", "issues": 0}})
                return text_issues

            if not settings.LLM_API_KEY:
                logger.info("[Pipeline] LLM_API_KEY 未配置，跳过文字类AI审核")
                _safe_update_task_progress(task_id, "parallel_audit", 0.7,
                                           extra={"subtask_text": {"status": "skipped", "issues": 0}})
                return text_issues

            try:
                # 复用外层单次快照：全部章节 + 交叉审核共用同一 revision
                async with _CHANNEL_C_SEMAPHORE:
                    text_issues_raw = await run_text_audit(
                        sections=sections_dict_for_audit,
                        extracted_data=extracted_data,
                        snapshot=snapshot,
                    )
                executed_scopes["c"] = True
                threshold = float(snapshot.exec_params["confidence_downgrade_threshold"])
                # 置信度低于阈值（可配置）的自动降级为info
                _apply_confidence_downgrade(text_issues_raw, threshold)
                for ti in text_issues_raw:
                    text_issues.append(IssueCandidate(
                        rule_code=ti.get("rule_code", "TEXT-UNKNOWN"),
                        severity=ti.get("severity", "warning"),
                        section_id=ti.get("section_id", "sec1"),
                        title=ti.get("title", "文字审核问题"),
                        description=ti.get("description", ""),
                        issue_source="ai_audit",
                        element_type="text",
                        l_rule_description=ti.get("l_rule_description"),
                    ))
                logger.info(f"[Pipeline] 通道C（文字AI审核）: {len(text_issues_raw)} issues")
            except Exception as e:
                text_subtask_failed[0] = True
                logger.error(f"[Pipeline] 通道C异常（不阻塞）: {e}", exc_info=True)

            _safe_update_task_progress(
                task_id, "parallel_audit", 0.7,
                extra={"subtask_text": {"status": "failed" if text_subtask_failed[0] else "completed", "issues": len(text_issues)}}
            )
            return text_issues

        # --- 并行执行双子任务 ---
        numeric_result, text_result = await asyncio.gather(
            _run_numeric_subtask(),
            _run_text_subtask(),
        )

        issue_candidates = list(numeric_result) + list(text_result)

        # ---- 确定性禁用词扫描（单次，gather 后聚合一次；软失败不阻塞）----
        if channel_flags["banned_words"] and snapshot is not None:
            try:
                issue_candidates.extend(run_banned_word_scan(
                    sections_dict_for_audit, banned_words=snapshot.banned_words
                ))
                executed_scopes["banned_words"] = True
            except Exception as e:
                logger.error(f"[Pipeline] 禁用词扫描异常（不阻塞）: {e}", exc_info=True)

        # ---- 闸门：C 候选 quote 校验（在 L 复核之前） ----
        sections_by_id = {
            sec.id: (sec.full_text or "")
            for sec in getattr(structured, "sections", [])
        }
        issue_candidates = apply_quote_gate(issue_candidates, sections_by_id)

        _safe_update_task_progress(task_id, "parallel_audit", 1.0, len(issue_candidates))
        logger.info(f"[Pipeline] Stage 3.5 完成（并行双子任务合计）: "
                     f"numeric={len(numeric_result)}, text={len(text_result)}, total={len(issue_candidates)}")

        # ---- Stage 4: 问题入库 + LLM 并发复核（通道 L，全局总闸 AND 请求级参数 AND 非零 LLM）----
        effective_llm_review = channel_flags["l"] and llm_review and not settings.SERVER_ZERO_LLM_MODE
        if not effective_llm_review:
            logger.info('[Pipeline] LLM 复核未执行（通道L未开启、请求级关闭或零 LLM 模式），跳过 LLM 复核')
            _safe_update_task_progress(task_id, "llm_review", 1.0, extra={"skipped": True})
        else:
            _safe_update_task_progress(task_id, "llm_review", 0.8)
        update_scan_log_stage(task_id, sub_stage="llm_review")

        rule_map = {r.code: r for r in db.query(Rule).all()}

        # 批量并发 LLM 复核 —— 唯一循环在共享运行时 channel_l_runtime，
        # 本处只负责 effective_llm_review 门与技能版本治理（固定版本 ID 契约）
        llm_failed = False
        review_results: list[dict | None] = []
        if effective_llm_review:
            try:
                # 版本解析单点归 _resolve_pipeline_filter_version（固定 ID + 模板守卫
                # + degrade-safe）；其 None 结果为权威 —— 以 db=None 调用，阻止
                # runtime 的 _load_default_filter_version 二次解析（该回退仅服务
                # 按需路径/测试）。version=None 时 runtime 本就跳过台账写入，
                # 行为无损，过滤降级走 call_llm_for_review 内置 prompt。
                filter_version = _resolve_pipeline_filter_version(db)
                review_results = await channel_l_runtime.run_filter_for_pipeline(
                    db=db if filter_version is not None else None,
                    report_id=str(report.id),
                    candidates=issue_candidates,
                    structured=structured,
                    rule_map=rule_map,
                    created_by=None,
                    trigger="pipeline",
                    skill_version=filter_version,
                    call_llm_for_review=call_llm_for_review,
                )
            except Exception as e:
                llm_failed = True
                logger.error(f"[Pipeline] LLM 复核异常（不阻塞）: {e}", exc_info=True)
                _safe_update_task_progress(
                    task_id, "llm_review", 1.0,
                    extra={"subtask_llm": {"status": "failed"}, "skipped": False}
                )
                # L 复核失败：C 候选视为未复核/不通过，不应入库；非 C 候选保持原有行为
                review_results = [None for _ in issue_candidates]
        else:
            review_results = [{"ai_suggestion": None, "skip": False} for _ in issue_candidates]

        issue_dicts: list[dict] = []
        unreviewed_c = 0
        for idx, candidate in enumerate(issue_candidates):
            review_result = review_results[idx]

            persist, skip_reason = should_persist_after_review(
                candidate=candidate,
                review_result=review_result,
                llm_review_enabled=effective_llm_review,
                llm_failed=llm_failed,
            )
            if not persist:
                if skip_reason == "l_unreviewed":
                    unreviewed_c += 1
                continue

            rule_obj = rule_map.get(candidate.rule_code)
            rule_id = rule_obj.id if rule_obj else None

            section_title = ""
            for sec in structured.sections:
                if sec.id == candidate.section_id:
                    section_title = (sec.title or "")[:500]
                    break

            ai_suggestion = (review_result or {}).get("ai_suggestion")
            highlight_pos = _build_highlight_pos(candidate)
            issue_source, element_type = _resolve_issue_origin(candidate)

            issue_dicts.append({
                "severity": candidate.severity,
                "section": candidate.section_id,
                "section_title": section_title,
                "title": candidate.title,
                "description": candidate.description,
                "rule_id": rule_id,
                "highlight_pos": highlight_pos,
                "diff_value": candidate.diff_value or "",
                "ai_suggestion": ai_suggestion,
                "issue_source": issue_source,
                "element_type": element_type,
            })

        mode = "replace" if force_rerun else "diff"
        saved_count = persist_pipeline_issues(
            db, report_id, issue_dicts, mode=mode, executed_scopes=executed_scopes
        )

        # ---- Stage 5: 完成 ----
        report.status = "待复核"
        update_scan_log_stage(task_id, status="completed", sub_stage="done")
        logger.info(f"[Pipeline] Stage 5 完成: status=待复核, saved_count={saved_count}")

        session = db.query(AuditSession).filter(AuditSession.id == session_id).first()
        if session:
            session.completed_at = datetime.now(timezone.utc)
            session.robot_verdict = compose_audit_verdict(
                saved_count=saved_count,
                text_failed=text_subtask_failed[0],
                llm_failed=llm_failed,
                unreviewed_c=unreviewed_c,
            )
            session.confidence = 0.80

        db.commit()
        try:
            complete_task(task_id, saved_count)
        except Exception:  # noqa: BLE001 — Redis 故障不得影响已完成结果
            logger.warning(
                "[Pipeline] 完成任务状态写入 Redis 失败 task_id=%s", task_id, exc_info=True,
            )

    except Exception as e:
        logger.error(f"[Pipeline] 审核管道异常: {e}", exc_info=True)
        if db is not None:
            db.rollback()
        _rollback_report_status()
        if persist_failure:
            integration_idempotency.record_session_pipeline_failure(
                session_id or task_id, str(e),
            )
            try:
                fail_task(task_id, str(e))
            except Exception:  # noqa: BLE001 — Redis 故障仅告警
                logger.warning(
                    "[Pipeline] 失败状态写入 Redis 失败 task_id=%s", task_id, exc_info=True,
                )
        if raise_on_error:
            raise
    finally:
        if db is not None:
            db.close()


# ---- 集成 / 后台重跑调度（Phase 1a Task 7）----
# 供路由器与 Phase 1b integration_service / mcp_tools 共用；强引用集合单一归属
# 于 integration_idempotency._BACKGROUND_TASKS（N-8），本模块不再自持一份。


def _ensure_report_not_auditing(report_id: str) -> None:
    """后台任务异常退出后的兜底：报告不得残留在「审核中」。"""
    from ..core.database import SessionLocal

    recovery_db = None
    try:
        recovery_db = SessionLocal()
        report = recovery_db.query(Report).filter(Report.id == report_id).first()
        if report and report.status == "审核中":
            report.status = "待审核"
            recovery_db.commit()
            logger.warning(
                "[Pipeline] schedule 兜底：报告状态回滚为待审核 report_id=%s", report_id,
            )
    except Exception:
        logger.warning(
            "[Pipeline] schedule 兜底回滚报告状态失败 report_id=%s", report_id, exc_info=True,
        )
    finally:
        if recovery_db is not None:
            recovery_db.close()


async def _run_scheduled_audit(
    task_id: str,
    report_id: str,
    session_id: str,
    force_rerun: bool,
    rule_scope: str | None,
    llm_review: bool,
    audit_only: bool,
    lease=None,
) -> None:
    try:
        if lease is not None and getattr(lease, "holds_slot", False):
            await run_audit_pipeline(
                task_id,
                report_id,
                session_id,
                force_rerun,
                rule_scope,
                llm_review,
                audit_only,
            )
        else:
            async with integration_idempotency._PIPELINE_SLOT_SEMAPHORE:
                await run_audit_pipeline(
                    task_id,
                    report_id,
                    session_id,
                    force_rerun,
                    rule_scope,
                    llm_review,
                    audit_only,
                )
    except Exception as exc:  # noqa: BLE001 — 后台任务不得静默失败
        logger.error(
            "[Pipeline] 后台审核任务异常 task_id=%s report_id=%s err=%s",
            task_id, report_id, exc, exc_info=True,
        )
        _ensure_report_not_auditing(report_id)
        integration_idempotency.record_session_pipeline_failure(
            session_id or task_id, str(exc),
        )
        if not integration_idempotency.is_session_completed(session_id or task_id):
            try:
                from ..routers.tasks import fail_task

                fail_task(task_id, str(exc))
            except Exception:  # noqa: BLE001 — Redis 故障仅告警
                logger.warning(
                    "[Pipeline] 后台任务失败状态写入 Redis 失败 task_id=%s", task_id, exc_info=True,
                )
    finally:
        if lease is not None:
            lease.release()


def schedule_audit_pipeline(
    *,
    task_id: str,
    report_id: str,
    session_id: str,
    force_rerun: bool = False,
    rule_scope: str | None = None,
    llm_review: bool = True,
    audit_only: bool = False,
    lease=None,
) -> asyncio.Task:
    """以 asyncio.Task 调度审核流水线并返回（响应先于流水线完成返回）。

    `lease` 由请求路径取得（`acquire_execution_lease`），本协程负责释放；
    强引用统一由 `integration_idempotency.spawn_background_task` 持有。
    """
    return integration_idempotency.spawn_background_task(
        _run_scheduled_audit(
            task_id, report_id, session_id, force_rerun, rule_scope, llm_review,
            audit_only, lease,
        )
    )
