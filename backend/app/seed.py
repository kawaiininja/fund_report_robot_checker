"""种子数据脚本 — 插入初始测试数据"""

import uuid
from app.core.database import SessionLocal
from app.models.models import (
    User, Fund, Report, AuditIssue, Rule, RuleConfig,
    RuleCategory, UnifiedRule,
)
from app.core.security import get_password_hash


def seed():
    db = SessionLocal()
    try:
        # 基金（先定义 code 列表，供非特权用户 allowlist 使用）
        fund_specs = [
            (uuid.UUID("10000000-0000-0000-0000-000000000001"), "000001", "华夏成长混合", "混合型"),
            (uuid.UUID("10000000-0000-0000-0000-000000000002"), "000002", "南方稳健债券", "债券型"),
            (uuid.UUID("10000000-0000-0000-0000-000000000003"), "040008", "华安策略优选混合", "混合型"),
            (uuid.UUID("10000000-0000-0000-0000-000000000004"), "512120", "华安中证细分医药ETF", "ETF指数型"),
            (uuid.UUID("10000000-0000-0000-0000-000000000005"), "040003", "华安现金富利", "货币型"),
        ]
        seed_fund_codes = [spec[1] for spec in fund_specs]

        # 用户
        users = [
            User(id=uuid.UUID("00000000-0000-0000-0000-000000000001"), username="admin", display_name="系统管理员", role="admin", password_hash=get_password_hash("admin123"), is_active=True),
            User(id=uuid.UUID("00000000-0000-0000-0000-000000000002"), username="reviewer1", display_name="张审核", role="reviewer", password_hash=get_password_hash("pass123")),
            User(id=uuid.UUID("00000000-0000-0000-0000-000000000003"), username="auditor1", display_name="李审计", role="auditor", password_hash=get_password_hash("pass123"), allowed_fund_codes=seed_fund_codes),
            User(id=uuid.UUID("00000000-0000-0000-0000-000000000004"), username="acct1", display_name="王会计", role="fund_accountant", password_hash=get_password_hash("pass123"), allowed_fund_codes=seed_fund_codes),
        ]
        db.add_all(users)

        # 基金
        funds = [
            Fund(id=fid, code=code, name=name, type=fund_type)
            for fid, code, name, fund_type in fund_specs
        ]
        db.add_all(funds)

        # 报告
        reports = [
            Report(
                id=uuid.UUID("20000000-0000-0000-0000-000000000001"),
                fund_id=funds[0].id, report_type="季报", period_end="2026-03-31",
                version="初稿", status="审核完成",
                content_html='<div data-node-id="s1"><h2>基金简介</h2><p>华夏成长混合证券投资基金（代码：000001）</p></div><div data-node-id="s2"><h2>主要财务指标</h2><p>本期利润：<span class="highlight-danger">1,234,567.89</span> 元</p></div><div data-node-id="s3"><h2>基金净值表现</h2><p>份额净值为 <span class="highlight-warning">1.2345</span> 元</p></div><div data-node-id="s4"><h2>投资组合报告</h2><p>前十大重仓股占比合计超 60%</p></div>',
                parsed_structure={
                    "document_tree": [
                        {"id": "s1", "title": "基金简介", "children": []},
                        {"id": "s2", "title": "主要财务指标", "children": []},
                        {"id": "s3", "title": "基金净值表现", "children": []},
                        {"id": "s4", "title": "投资组合报告", "children": []},
                    ],
                    "total_chars": 500,
                },
            ),
            Report(
                id=uuid.UUID("20000000-0000-0000-0000-000000000002"),
                fund_id=funds[1].id, report_type="半年报", period_end="2026-06-30",
                version="初稿", status="待审核",
            ),
        ]
        db.add_all(reports)

        # 规则
        rules = [
            Rule(id=uuid.UUID("30000000-0000-0000-0000-000000000001"), category="净值校验", code="R-0412", name="期末净值偏差超过20%", severity="danger", enabled=True),
            Rule(id=uuid.UUID("30000000-0000-0000-0000-000000000002"), category="持仓校验", code="R-0420", name="前十大重仓股占比合计超60%", severity="warning", enabled=True),
            Rule(id=uuid.UUID("30000000-0000-0000-0000-000000000003"), category="披露合规", code="R-0501", name="基金经理变更未在重大事项中体现", severity="info", enabled=True),
        ]
        db.add_all(rules)

        # 问题
        issues = [
            AuditIssue(
                id=uuid.UUID("40000000-0000-0000-0000-000000000001"),
                report_id=reports[0].id, severity="danger", section="s2", section_title="主要财务指标",
                title="期末净值偏差超过 20%", rule_id=rules[0].id,
                description="本期期末基金份额净值 0.9876 元，上期 1.2345 元，偏差 20.0%",
                highlight_pos={"type": "text", "nodeId": "s2", "startOffset": 5, "endOffset": 18},
                diff_value="偏差: 20.0%",
                ai_suggestion="建议核实净值计算方法，确认是否存在分红除权导致的净值跳变，并在报告中补充说明。",
                status="待处理",
            ),
            AuditIssue(
                id=uuid.UUID("40000000-0000-0000-0000-000000000002"),
                report_id=reports[0].id, severity="warning", section="s4", section_title="投资组合报告",
                title="前十大重仓股占比合计超 60%", rule_id=rules[1].id,
                description="前十大重仓股公允价值占基金资产净值比例合计 65.32%",
                highlight_pos={"type": "text", "nodeId": "s4", "startOffset": 0, "endOffset": 15},
                diff_value="合计: 65.32%", status="已确认", handler=users[0].id,
            ),
            AuditIssue(
                id=uuid.UUID("40000000-0000-0000-0000-000000000003"),
                report_id=reports[0].id, severity="info", section="s3", section_title="基金净值表现",
                title="净值增长率与同类平均偏离较大",
                description="本期净值增长率为 -2.3%，同类平均为 1.5%，偏离度较大",
                highlight_pos={"type": "text", "nodeId": "s3", "startOffset": 7, "endOffset": 13},
                status="待处理",
            ),
        ]
        db.add_all(issues)

        # DSL 动态规则种子
        dsl_rules = [
            RuleConfig(
                id=uuid.UUID("50000000-0000-0000-0000-000000000001"),
                rule_code="BD-005",
                name="债券回购融资比例",
                description="回购余额占净值比例不超过20%",
                rule_type="dsl",
                dsl_expression="thresholds.get('max_repo_ratio', 0.2)",
                thresholds={"max_repo_ratio": 0.20},
                enabled=True,
                severity="warning",
            ),
            RuleConfig(
                id=uuid.UUID("50000000-0000-0000-0000-000000000002"),
                rule_code="MM-021-DSL",
                name="平均剩余期限120天",
                description="货币型基金平均剩余期限合规",
                rule_type="dsl",
                dsl_expression="True",
                thresholds={"max_days": 120},
                enabled=True,
                severity="warning",
            ),
            RuleConfig(
                id=uuid.UUID("50000000-0000-0000-0000-000000000003"),
                rule_code="IDX-005-DSL",
                name="跟踪误差阈值",
                description="ETF跟踪误差年化阈值",
                rule_type="dsl",
                dsl_expression="False",
                thresholds={"max_tracking_error": 0.02},
                enabled=False,
                severity="info",
            ),
        ]
        db.add_all(dsl_rules)

        # 统一规则治理：分类树 6 大一级分类及子节点（与前端 RulesView.vue 一致）
        _seed_rule_categories(db)

        # 页面配置模块注册种子
        from scripts.seed_page_modules import seed_modules
        seed_modules(db)

        db.commit()
        print("Seed data inserted!")
        print(f"  Users: {db.query(User).count()}, Funds: {db.query(Fund).count()}, Reports: {db.query(Report).count()}, Rules: {db.query(Rule).count()}, Issues: {db.query(AuditIssue).count()}")
        print(f"  RuleCategories: {db.query(RuleCategory).count()}, UnifiedRules: {db.query(UnifiedRule).count()}")
    finally:
        db.close()


def _seed_rule_categories(db) -> None:
    """幂等写入 6 大一级分类及 15 个子节点。与前端 RulesView.vue ruleCategories 一致。"""
    from scripts.rule_migration.category_seed import seed_categories
    seed_categories(db)


if __name__ == "__main__":
    seed()
