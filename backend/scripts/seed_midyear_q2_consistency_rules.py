"""中报 ↔ 同年2季报 同基准日（06-30）一致性勾稽规则落库。

背景：中报与同年 2 季报共用 2024-06-30 期末基准日，所有期末时点数据与
「过去三个月」净值表现窗口完全一致，两报告必须相等。本脚本生成此类
跨报告一致性规则（公式形态：中报_X = 2季度报_Y），分类挂在「跨期勾稽」
（只有 scope=cross 才会解析 2季度报_ 历史 run，挂「当期勾稽」会被引擎
静默跳过、永不执行）。

规则编号：G-中报二季报-NNN；幂等（先删同前缀行再插入）；
双写 recon_audit_detail（权威源）+ recon_cross_rule（元数据/UI 可见）；
完成后 notify_rules_changed 热重载。

用法：
    cd backend && PYTHONPATH=. python scripts/seed_midyear_q2_consistency_rules.py
    cd backend && PYTHONPATH=. python scripts/seed_midyear_q2_consistency_rules.py --apply
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

RULE_NO_PREFIX = "G-中报二季报-"
REMARK = "中报与同年2季报同基准日(06-30)一致性"
APPLICABLE_REPORT_TYPES = ["中报"]

SHARES = ["份额一", "份额二", "份额三", "份额四", "份额五", "份额六"]

METRICS_321 = [
    "份额净值增长率",
    "份额净值增长率标准差",
    "业绩比较基准收益率",
    "业绩比较基准收益率标准差",
    "业绩表现差额",
    "业绩表现标准差差额",
]

# 中报 7.1 行名 → 季报 5.1 行名（仅「其他各项资产 vs 其他资产」措辞不同）
ASSET_ROWS = [
    ("权益投资", "权益投资"),
    ("其中：股票", "其中：股票"),
    ("基金投资", "基金投资"),
    ("固定收益投资", "固定收益投资"),
    ("其中：债券", "其中：债券"),
    ("贵金属投资", "贵金属投资"),
    ("金融衍生品投资", "金融衍生品投资"),
    ("买入返售金融资产", "买入返售金融资产"),
    ("其中：买断式回购的买入返售金融资产", "其中：买断式回购的买入返售金融资产"),
    ("资产支持证券", "资产支持证券"),
    ("银行存款和结算备付金合计", "银行存款和结算备付金合计"),
    ("其他各项资产", "其他资产"),
    ("合计", "合计"),
]

INDUSTRIES = [
    "农、林、牧、渔业", "采矿业", "制造业", "电力、热力、燃气及水生产和供应业",
    "建筑业", "批发和零售业", "交通运输、仓储和邮政业", "住宿和餐饮业",
    "信息传输、软件和信息技术服务业", "金融业", "房地产业", "租赁和商务服务业",
    "科学研究和技术服务业", "水利、环境和公共设施管理业", "居民服务、修理和其他服务业",
    "教育", "卫生和社会工作", "文化、体育和娱乐业", "综合", "合计",
]


def build_rules() -> list[tuple[str, str]]:
    """→ [(描述, 公式)]，公式 token 与两侧提取 ufa_address 精确一致。"""
    rules: list[tuple[str, str]] = []

    for s in SHARES:
        t = f"（{s}）"
        rules.append((
            f"期末基金资产净值（{s}）",
            f"中报_3.1 主要会计数据和财务指标_{t}_期末基金资产净值_本期"
            f" = 2季度报_3.1 主要财务指标_4.期末基金资产净值_{t}",
        ))
        rules.append((
            f"期末基金份额净值（{s}）",
            f"中报_3.1 主要会计数据和财务指标_{t}_期末基金份额净值_本期"
            f" = 2季度报_3.1 主要财务指标_5.期末基金份额净值_{t}",
        ))
        rules.append((
            f"报告期末基金份额总额（{s}）",
            f"中报_2.1 基金基本情况_报告期末基金份额总额_{t}"
            f" = 2季度报_2 基金产品概况_报告期末基金份额总额_{t}",
        ))
        rules.append((
            f"报告期末下属分级基金的份额总额（{s}）",
            f"中报_2.1 基金基本情况_报告期末下属分级基金的份额总额_{t}"
            f" = 2季度报_2 基金产品概况_报告期末下属分级基金的份额总额_{t}",
        ))
        rules.append((
            f"开放式基金份额变动_期末基金份额总额（{s}）",
            f"中报_9 开放式基金份额变动_本报告期期末基金份额总额_{t}"
            f" = 2季度报_6 开放式基金份额变动_报告期期末基金份额总额_{t}",
        ))
        rules.append((
            f"实收基金本期末基金份额（{s}）",
            f"中报_6.4.7.7 实收基金_{t}_本期末_基金份额"
            f" = 2季度报_6 开放式基金份额变动_报告期期末基金份额总额_{t}",
        ))
        for met in METRICS_321:
            rules.append((
                f"过去三个月{met}（{s}）",
                f"中报_3.2.1 基金份额净值增长率及同期业绩比较基准_{t}_过去三个月_{met}"
                f" = 2季度报_3.2.1 基金份额净值增长率及同期业绩比较基准_{t}_过去三个月_{met}",
            ))

    for mid_row, q_row in ASSET_ROWS:
        for col in ("金额", "占基金总资产的比例"):
            rules.append((
                f"期末基金资产组合_{mid_row}_{col}",
                f"中报_7.1 期末基金资产组合情况_{mid_row}_{col}"
                f" = 2季度报_5.1 报告期末基金资产组合情况_{q_row}_{col}",
            ))

    for ind in INDUSTRIES:
        for col in ("公允价值（元）", "占基金资产净值比例"):
            rules.append((
                f"境内股票投资组合_{ind}_{col}",
                f"中报_7.2.1 报告期末按行业分类的境内股票投资组合_{ind}_{col}"
                f" = 2季度报_5.2.1 报告期末按行业分类的境内股票投资组合_{ind}_{col}",
            ))

    return rules


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    args = ap.parse_args()

    rules = build_rules()
    logger.info("生成规则 %d 条: %s", len(rules), dict(Counter(
        d.split("_")[0].split("（")[0] for d, _ in rules)))

    from app.core.database import SessionLocal
    from app.models import models as m

    db = SessionLocal()
    try:
        # 与既有手工/生成规则去重（标准化公式完全相等即冲突）
        existing = {
            r.standardized_formula.strip()
            for r in db.query(m.ReconAuditDetail).all()
        }
        to_insert = [(d, f) for d, f in rules if f.strip() not in existing]
        skipped = len(rules) - len(to_insert)
        if skipped:
            logger.info("与现有规则公式重复，跳过 %d 条", skipped)

        if not args.apply:
            for i, (desc, formula) in enumerate(to_insert, 1):
                logger.info("  %s%03d  %s\n      %s", RULE_NO_PREFIX, i, desc, formula)
            logger.info("dry-run 模式，未写库。加 --apply 实际写入。")
            return

        deleted = db.query(m.ReconAuditDetail).filter(
            m.ReconAuditDetail.rule_no.like(f"{RULE_NO_PREFIX}%")).delete(synchronize_session=False)
        deleted += db.query(m.ReconCrossRule).filter(
            m.ReconCrossRule.rule_no.like(f"{RULE_NO_PREFIX}%")).delete(synchronize_session=False)
        logger.info("清理历史生成行 %d 条", deleted)

        for i, (desc, formula) in enumerate(to_insert, 1):
            rule_no = f"{RULE_NO_PREFIX}{i:03d}"
            db.add(m.ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no=rule_no,
                standardized_formula=formula,
                raw_formula=formula,
                severity="warning",
                applicable_report_types=APPLICABLE_REPORT_TYPES,
            ))
            db.add(m.ReconCrossRule(
                rule_no=rule_no,
                formula=formula,
                skip_new_fund=False,
                skip_cross=False,
                applicable_report_types=APPLICABLE_REPORT_TYPES,
                remark=f"{REMARK}：{desc}",
            ))

        db.commit()
        logger.info("写入完成: %d 条（双写 recon_audit_detail + recon_cross_rule）", len(to_insert))

        from app.services.ufa.rule_change import notify_rules_changed
        result = notify_rules_changed(db, None, f"中报↔2季报一致性勾稽规则 {len(to_insert)} 条")
        logger.info("规则热重载: %s", result)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
