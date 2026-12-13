"""P4: 通道 U 重跑后过期问题单的作用域消除。

回归背景：重跑脚本只重跑 Channel U（提取+勾稽），旧 data_validator 问题单
不会因提取修正而清理，问题中心残留数值已过时的「待处理」行（本次 49 条中
45 条勾稽误报 + 2 条数值过时）。

设计：run_channel_u 收尾时按 merge key（section/title/severity/description，
与 result_aggregator.persist_pipeline_issues 行键除 issue_source 外的字段组相同）
对「待处理 + data_validator + 通道 U 自产标题」的行做作用域 diff——本次未再
检出 → 置「已消除」。人工已处理、其他来源（channel_l/manual）、非通道 U 标题
（DBValidator 的净值/份额类）永不触碰。Task 4 起聚合器的 Scoped Diff 以同一
``_CHANNEL_U_TITLE_MARKERS`` 口径区分 U/B 作用域；本文件锁住 U 侧收尾消除不受
来源复合键改造影响。
"""

import uuid
from datetime import date

from app.models.models import AuditIssue, Fund, Report
from app.services.channel_u_service import eliminate_stale_channel_u_issues
from app.services.rule_models import IssueCandidate


def _seed_report(db) -> Report:
    fund = Fund(id=uuid.uuid4(), code="021937", name="半导体")
    db.add(fund)
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="semi",
        period_end=date(2025, 6, 30),
        file_url="/uploads/x.docx",
        status="待复核",
    )
    db.add(report)
    db.commit()
    return report


def _add_issue(db, report_id, *, title, section="数据稽核", status="待处理",
               source="data_validator", description="旧描述", severity="info"):
    row = AuditIssue(
        id=uuid.uuid4(),
        report_id=report_id,
        severity=severity,
        section=section,
        title=title,
        description=description,
        status=status,
        issue_source=source,
    )
    db.add(row)
    db.commit()
    return row


def _candidate(*, title, section_id="数据稽核", description="旧描述", severity="info"):
    return IssueCandidate(
        rule_code="UFA-1",
        severity=severity,
        section_id=section_id,
        title=title,
        description=description,
    )


def test_stale_channel_u_issue_eliminated(db):
    report = _seed_report(db)
    stale = _add_issue(db, report.id, title="[提取缺失] 数据稽核：当期勾稽 · UFA-306")

    eliminated = eliminate_stale_channel_u_issues(db, report.id, [])
    db.commit()

    assert eliminated == 1
    assert stale.status == "已消除"


def test_reproduced_issue_kept_pending(db):
    report = _seed_report(db)
    alive = _add_issue(db, report.id, title="[提取缺失] 数据稽核：当期勾稽 · UFA-306")

    eliminated = eliminate_stale_channel_u_issues(
        db, report.id,
        [_candidate(title="[提取缺失] 数据稽核：当期勾稽 · UFA-306")],
    )
    db.commit()

    assert eliminated == 0
    assert alive.status == "待处理"


def test_handled_issue_never_touched(db):
    report = _seed_report(db)
    confirmed = _add_issue(
        db, report.id, title="[提取缺失] 数据稽核：跨期勾稽 · UFA-K206", status="已确认",
    )

    eliminated = eliminate_stale_channel_u_issues(db, report.id, [])

    assert eliminated == 0
    assert confirmed.status == "已确认"


def test_foreign_source_and_non_channel_u_titles_untouched(db):
    report = _seed_report(db)
    channel_l = _add_issue(
        db, report.id, title="数据稽核：文字表述", source="channel_l",
    )
    db_validator_issue = _add_issue(
        db, report.id, title="资产净值跨期衔接异常（class_a）", section="sec3",
        source="data_validator", severity="warning",
    )

    eliminated = eliminate_stale_channel_u_issues(db, report.id, [])

    assert eliminated == 0
    assert channel_l.status == "待处理"
    assert db_validator_issue.status == "待处理"


def test_collection_missing_title_owned_by_channel_u(db):
    report = _seed_report(db)
    stale = _add_issue(
        db, report.id,
        title="[提取缺失] 应采集表未找到：6.4.7.11.1 债券投资收益项目构成",
        severity="warning",
    )

    eliminated = eliminate_stale_channel_u_issues(db, report.id, [])

    assert eliminated == 1
    assert stale.status == "已消除"
