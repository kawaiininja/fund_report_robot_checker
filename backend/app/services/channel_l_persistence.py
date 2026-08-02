"""Channel L 问题持久化 —— append/dedupe 唯一入口（Task 9 锁定）

与 result_aggregator.persist_pipeline_issues 的边界（锁定）：
- 本模块只做【追加 + 去重】：绝不删除、绝不把任何问题标记「已消除」、
  绝不覆盖既有行；pipeline 的 diff/replace 语义（persist_pipeline_issues）
  对 channel_l 来源同样永不适用（aggregator 内部已按来源白名单隔离）。
- 溯源：issue_source="channel_l"，audit_issue.skill_run_id 独立列写入
  产生该问题的运行；溯源信息绝不写入 highlight_pos。
- 去重（locked v1）：同 report_id，规范化（trim + casefold）标题精确相等
  且 section 相等 → 跳过插入，调用方在 result_summary 标记 duplicate_of。
"""

from __future__ import annotations

import logging
import uuid as uuid_mod

from ..models.models import AuditIssue

logger = logging.getLogger(__name__)

CHANNEL_L_ISSUE_SOURCE = "channel_l"


def _normalize_title(title: str) -> str:
    return (title or "").strip().casefold()


def _dedupe_key(title: str, section: str | None) -> tuple[str, str]:
    return (_normalize_title(title), (section or "").strip())


def append_channel_l_issues(
    db,
    *,
    report_id,
    skill_run_id,
    items: list[dict],
) -> dict:
    """追加 channel_l 问题并去重；flush 但不 commit（事务边界归调用方）。

    items 为已通过 issue_candidate_v1 校验并完成章节映射的字典：
    {title, description, severity, section (章节 id 或 None),
     section_title, evidence_quote}

    返回 {"inserted": [AuditIssue], "duplicates": [{"title", "section",
    "duplicate_of"}]}；duplicates 供调用方写入 result_summary。
    """
    rid = _to_uuid(report_id)
    existing = db.query(AuditIssue).filter(AuditIssue.report_id == rid).all()
    seen = {_dedupe_key(i.title, i.section): i for i in existing}

    inserted: list[AuditIssue] = []
    duplicates: list[dict] = []
    for item in items:
        key = _dedupe_key(item["title"], item.get("section"))
        hit = seen.get(key)
        if hit is not None:
            duplicates.append(
                {
                    "title": item["title"],
                    "section": item.get("section"),
                    "duplicate_of": str(hit.id),
                }
            )
            continue
        issue = AuditIssue(
            id=uuid_mod.uuid4(),
            report_id=rid,
            severity=item["severity"],
            section=item.get("section"),
            section_title=item.get("section_title"),
            title=item["title"],
            description=item["description"],
            status="待处理",
            issue_source=CHANNEL_L_ISSUE_SOURCE,
            skill_run_id=_to_uuid(skill_run_id),
            # evidence_quote 是证据定位信息（非溯源），随 highlight_pos 供前端定位；
            # 溯源（skill_run_id）只走独立列，绝不写入 highlight_pos
            highlight_pos=(
                {"evidence_quote": item["evidence_quote"]}
                if item.get("evidence_quote")
                else None
            ),
        )
        db.add(issue)
        seen[key] = issue  # 同批候选内去重：后续相同候选跳过
        inserted.append(issue)

    db.flush()
    logger.info(
        "[ChannelL] discover 持久化 report_id=%s run_id=%s inserted=%s duplicates=%s",
        rid,
        skill_run_id,
        len(inserted),
        len(duplicates),
    )
    return {"inserted": inserted, "duplicates": duplicates}


def _to_uuid(value):
    if value is None or isinstance(value, uuid_mod.UUID):
        return value
    return uuid_mod.UUID(str(value))
