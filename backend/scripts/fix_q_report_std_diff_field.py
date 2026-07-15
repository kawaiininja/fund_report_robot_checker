#!/usr/bin/env python3
"""
修复脚本：将所有季报中 3.2.1 表格里被错误标记为 '本年度_列7' 的
'业绩表现标准差差额' 字段地址更新为正确名称，然后重新运行稽核校验。

执行步骤：
1. 扫描所有季报的 UFAFieldValue，将 '本年度_列7' 改为 '业绩表现标准差差额'
2. 删除对应报告的旧稽核结果（UFAReconciliationRun + UFAReconciliationResult）
3. 重新运行稽核（调用 channel_u_service 的 run_reconciliation）
"""
import logging
import sys
import os
from pathlib import Path
from uuid import UUID

# 启动路径注入（必须在任何 fund_extractor 导入之前）
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

import os
os.environ.setdefault('DATABASE_URL', 'postgresql://audit:auditpwd123@localhost:5432/auditdb')

from app.core.database import SessionLocal
from app.models.models import (
    Report, Fund, UFAExtractionRun, UFAFieldValue,
    UFAReconciliationRun, UFAReconciliationResult
)
from sqlalchemy import or_


def fix_col7_field_addresses(db, report_id: str) -> int:
    """
    将指定报告提取结果中 '本年度_列7' 的 UFA 地址更新为 '业绩表现标准差差额'。
    返回修复的字段数量。
    """
    extract_run = db.query(UFAExtractionRun).filter(
        UFAExtractionRun.report_id == report_id
    ).order_by(UFAExtractionRun.created_at.desc()).first()

    if not extract_run:
        log.warning(f"报告 {report_id} 无提取记录，跳过")
        return 0

    col7_fields = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id == extract_run.id,
        UFAFieldValue.ufa_address.contains('本年度_列7')
    ).all()

    if not col7_fields:
        log.info(f"报告 {report_id}: 无 '本年度_列7' 字段，无需修复")
        return 0

    count = 0
    for field in col7_fields:
        old_ufa = field.ufa_address
        # 替换地址中的 '本年度_列7' -> '业绩表现标准差差额'
        new_ufa = old_ufa.replace('_本年度_列7', '_业绩表现标准差差额')
        field.ufa_address = new_ufa

        # 同步修正 extra JSONB 中的字段地址
        if field.extra:
            extra = dict(field.extra)
            if 'ufa' in extra:
                extra['ufa'] = extra['ufa'].replace('_本年度_列7', '_业绩表现标准差差额')
            if extra.get('period_label') == '本年度_列7':
                extra['period_label'] = '业绩表现标准差差额'
            if extra.get('period') == '本年度_列7':
                extra['period'] = '业绩表现标准差差额'
            if extra.get('column_name') == '':
                extra['column_name'] = '业绩表现标准差差额'
            field.extra = extra

        log.info(f"  修复: {old_ufa!r} → {new_ufa!r}")
        count += 1

    db.flush()
    return count


def delete_old_reconciliation_runs(db, report_id: str) -> None:
    """删除旧的稽核运行及其结果（CASCADE 会自动删除子结果）。"""
    old_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.report_id == report_id
    ).all()

    for run in old_runs:
        log.info(f"  删除稽核运行 {run.id} (scope={run.scope})")
        db.delete(run)

    db.flush()


def run_reconciliation_for_report(report_id: str) -> bool:
    """调用 channel_u_service 重新执行稽核。"""
    try:
        from app.services.channel_u_service import ChannelUService
        svc = ChannelUService()
        db = SessionLocal()
        try:
            extract_run = db.query(UFAExtractionRun).filter(
                UFAExtractionRun.report_id == report_id
            ).order_by(UFAExtractionRun.created_at.desc()).first()

            if not extract_run:
                log.error(f"报告 {report_id}: 找不到提取记录")
                return False

            log.info(f"  重跑稽核，extract_run_id={extract_run.id}")
            svc.run_reconciliation(db, str(extract_run.id))
            db.commit()
            log.info(f"  稽核完成")
            return True
        finally:
            db.close()
    except Exception as e:
        log.exception(f"稽核失败: {e}")
        return False


def main():
    db = SessionLocal()
    try:
        # 查找所有待复核的季报（q1/q2/q3/q4）
        quarterly_reports = db.query(Report).filter(
            Report.status == '待复核',
            or_(
                Report.report_type == 'q1',
                Report.report_type == 'q2',
                Report.report_type == 'q3',
                Report.report_type == 'q4',
            )
        ).all()

        log.info(f"共找到 {len(quarterly_reports)} 份季报")

        fixed_reports = []
        for report in quarterly_reports:
            fund = db.query(Fund).filter(Fund.id == report.fund_id).first()
            fname = fund.name[:20] if fund else '?'
            log.info(f"\n处理报告: {fname} [{report.report_type}] period={report.period_end}")

            # Step 1: 修复字段地址
            fixed_count = fix_col7_field_addresses(db, str(report.id))

            if fixed_count > 0:
                log.info(f"  修复了 {fixed_count} 条字段地址")
                fixed_reports.append(str(report.id))

                # Step 2: 删除旧稽核结果
                delete_old_reconciliation_runs(db, str(report.id))
                db.commit()
            else:
                log.info(f"  无需修复字段地址")

        log.info(f"\n字段修复完成，共修复 {len(fixed_reports)} 份报告")

    finally:
        db.close()

    # Step 3: 重新运行稽核
    log.info("\n开始重新运行稽核...")
    success_count = 0
    for report_id in fixed_reports:
        log.info(f"\n稽核报告 {report_id}...")
        ok = run_reconciliation_for_report(report_id)
        if ok:
            success_count += 1

    log.info(f"\n完成！成功稽核 {success_count}/{len(fixed_reports)} 份报告")

    # Step 4: 验证结果
    log.info("\n验证修复结果...")
    db2 = SessionLocal()
    try:
        for report_id in fixed_reports:
            runs = db2.query(UFAReconciliationRun).filter(
                UFAReconciliationRun.report_id == report_id,
                UFAReconciliationRun.scope == 'current'
            ).all()
            for run in runs:
                results = db2.query(UFAReconciliationResult).filter(
                    UFAReconciliationResult.run_id == run.id,
                    UFAReconciliationResult.rule_code.in_([
                        'UFA-214', 'UFA-216', 'UFA-218', 'UFA-220', 'UFA-222', 'UFA-224'
                    ])
                ).all()
                for r in results:
                    status_icon = '✅' if r.status == 'pass' else '❌'
                    log.info(f"  {status_icon} {r.rule_code}: {r.status} (left={r.left_value}, right={r.right_value})")
    finally:
        db2.close()


if __name__ == '__main__':
    main()
