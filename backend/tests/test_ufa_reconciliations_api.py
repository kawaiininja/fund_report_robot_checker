import uuid
from app.models.models import Report, UFAReconciliationRun, UFAReconciliationResult
from tests.conftest import seed_fund, seed_report


class TestUfaReconciliationsApi:
    def test_get_ufa_reconciliations_not_found(self, client):
        """测试获取不存在的报告的当期比对数据，返回 404"""
        res = client.get(f"/api/reports/{uuid.uuid4()}/ufa-reconciliations")
        assert res.status_code == 404
        assert "报告不存在" in res.json()["detail"]

    def test_get_ufa_reconciliations_empty(self, client, db):
        """测试没有当期校验运行记录时，返回空列表"""
        fund = seed_fund(db, code="888001", name="测试基金1")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations")
        assert res.status_code == 200
        data = res.json()
        assert data["report_id"] == str(report.id)
        assert data["run_id"] is None
        assert len(data["results"]) == 0
        # 新增：空结果也必须包含 scope 字段，默认 current
        assert data["scope"] == "current"

    def test_get_ufa_reconciliations_success(self, client, db):
        """测试成功获取当期校验记录"""
        fund = seed_fund(db, code="888002", name="测试基金2")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        # 创建 UFAExtractionRun 并关联一个 UFAReconciliationRun
        from app.models.models import UFAExtractionRun
        extract_run = UFAExtractionRun(
            id=uuid.uuid4(),
            report_id=report.id,
            fund_code=fund.code,
            report_type=report.report_type,
            period="2025",
            status="success",
        )
        db.add(extract_run)
        db.flush()

        recon_run = UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=extract_run.id,
            report_id=report.id,
            scope="current",
            status="success",
        )
        db.add(recon_run)
        db.flush()

        # 创建比对明细结果
        res1 = UFAReconciliationResult(
            id=uuid.uuid4(),
            run_id=recon_run.id,
            rule_code="REC-001",
            rule_name="比对规则1",
            formula="A = B",
            status="pass",
            severity="warning",
            left_value="100.00",
            right_value="100.00",
            diff_value="0.00",
            message="核对一致",
        )
        res2 = UFAReconciliationResult(
            id=uuid.uuid4(),
            run_id=recon_run.id,
            rule_code="REC-002",
            rule_name="比对规则2",
            formula="C = D",
            status="failed",
            severity="danger",
            left_value="200.00",
            right_value="199.00",
            diff_value="1.00",
            message="核对不一致",
        )
        db.add_all([res1, res2])
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations")
        assert res.status_code == 200
        data = res.json()
        assert data["report_id"] == str(report.id)
        assert data["run_id"] == str(recon_run.id)
        assert len(data["results"]) == 2
        # 新增：顶层包含 scope
        assert data["scope"] == "current"

        results = data["results"]
        assert results[0]["rule_code"] == "REC-001"
        assert results[0]["status"] == "pass"
        assert results[0]["left_value"] == "100.00"
        assert results[0]["right_value"] == "100.00"
        assert results[0]["diff_value"] == "0.00"

        assert results[1]["rule_code"] == "REC-002"
        assert results[1]["status"] == "failed"
        assert results[1]["left_value"] == "200.00"
        assert results[1]["right_value"] == "199.00"
        assert results[1]["diff_value"] == "1.00"

    # ── 新增测试 ──────────────────────────────────────────────────────────────

    def _create_runs_pair(self, db):
        """辅助：为同一报告创建 current 和 cross 两个 UFAReconciliationRun 及各自一条结果。"""
        from app.models.models import UFAExtractionRun

        fund = seed_fund(db, code="888010", name="过滤测试基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        extract_run = UFAExtractionRun(
            id=uuid.uuid4(),
            report_id=report.id,
            fund_code=fund.code,
            report_type=report.report_type,
            period="2025",
            status="success",
        )
        db.add(extract_run)
        db.flush()

        current_run = UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=extract_run.id,
            report_id=report.id,
            scope="current",
            status="success",
        )
        cross_run = UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=extract_run.id,
            report_id=report.id,
            scope="cross",
            status="success",
        )
        db.add_all([current_run, cross_run])
        db.flush()

        current_result = UFAReconciliationResult(
            id=uuid.uuid4(),
            run_id=current_run.id,
            rule_code="CUR-001",
            rule_name="当期规则",
            formula="X = Y",
            status="pass",
            severity="warning",
        )
        cross_result = UFAReconciliationResult(
            id=uuid.uuid4(),
            run_id=cross_run.id,
            rule_code="CRS-001",
            rule_name="跨期规则",
            formula="A = B_prev",
            status="pass",
            severity="warning",
        )
        db.add_all([current_result, cross_result])
        db.commit()

        return report, current_run, cross_run, current_result, cross_result

    def test_scope_filter_current_only(self, client, db):
        """scope=current 只返回 current 的结果，不包含 cross 结果"""
        report, current_run, _, current_result, _ = self._create_runs_pair(db)

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=current")
        assert res.status_code == 200
        data = res.json()
        assert data["scope"] == "current"
        assert data["run_id"] == str(current_run.id)
        assert len(data["results"]) == 1
        assert data["results"][0]["rule_code"] == "CUR-001"
        assert isinstance(data["results"][0]["id"], str)
        assert data["results"][0]["id"] == str(current_result.id)

    def test_scope_filter_cross_only(self, client, db):
        """scope=cross 只返回 cross 的结果，不包含 current 结果"""
        report, _, cross_run, _, cross_result = self._create_runs_pair(db)

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=cross")
        assert res.status_code == 200
        data = res.json()
        assert data["scope"] == "cross"
        assert data["run_id"] == str(cross_run.id)
        assert len(data["results"]) == 1
        assert data["results"][0]["rule_code"] == "CRS-001"
        assert isinstance(data["results"][0]["id"], str)
        assert data["results"][0]["id"] == str(cross_result.id)

    def test_scope_in_empty_response(self, client, db):
        """无运行记录时 scope 字段仍出现在响应中（scope=cross 时也是如此）"""
        fund = seed_fund(db, code="888011", name="空跨期基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=cross")
        assert res.status_code == 200
        data = res.json()
        assert data["scope"] == "cross"
        assert data["run_id"] is None
        assert data["results"] == []

    def test_invalid_scope_returns_422(self, client, db):
        """非法 scope 值（如 'other'）应返回 422 Unprocessable Entity"""
        fund = seed_fund(db, code="888013", name="非法scope基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=other")
        assert res.status_code == 422

    def test_left_items_resolved_from_field_values(self, client, db):
        """公式左侧数据项应从 UFAFieldValue 解析出原文定位明细。"""
        from app.models.models import UFAExtractionRun, UFAFieldValue

        fund = seed_fund(db, code="888020", name="定位明细基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        extract_run = UFAExtractionRun(
            id=uuid.uuid4(), report_id=report.id, fund_code=fund.code,
            report_type=report.report_type, period="2025", status="success",
        )
        db.add(extract_run)
        db.flush()

        db.add(UFAFieldValue(
            id=uuid.uuid4(), run_id=extract_run.id, report_id=report.id,
            category="bs", ufa_address="4.1 资产负债表_货币资金_期末",
            label="货币资金", raw_value="1,234.56", numeric_value=1234.56,
            source_table_index=5, source_row=2, source_col=1,
        ))

        recon_run = UFAReconciliationRun(
            id=uuid.uuid4(), extract_run_id=extract_run.id,
            report_id=report.id, scope="current", status="success",
        )
        db.add(recon_run)
        db.flush()

        db.add(UFAReconciliationResult(
            id=uuid.uuid4(), run_id=recon_run.id,
            rule_code="LOC-001", rule_name="定位规则",
            formula="4.1 资产负债表_货币资金_期末 + ZZZ_缺字段 = 4.1 资产负债表_资产合计_期末",
            status="failed", severity="warning",
            left_value="1234.56", right_value="0",
        ))
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=current")
        assert res.status_code == 200
        items = res.json()["results"][0]["left_items"]
        # ZZZ_缺字段 查不到 → 跳过；右侧 token 不出现
        assert items == [{
            "ufa_key": "4.1 资产负债表_货币资金_期末",
            "table_index": 5,
            "row": 2,
            "col": 1,
            "cell_text": "1,234.56",
        }]

    def test_left_items_empty_when_no_fields(self, client, db):
        """无提取字段时 left_items 为空数组而非报错。"""
        report, current_run, _, _, _ = self._create_runs_pair(db)

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=current")
        assert res.status_code == 200
        assert res.json()["results"][0]["left_items"] == []

class TestLegacyCrossPeriodApi:
    def test_null_share_changes_does_not_500(self, client, db):
        """extracted_data.share_changes=null must not crash /cross-period (re-extract case)."""
        from datetime import date

        fund = seed_fund(db, code="888014", name="空份额跨期基金")
        prev = seed_report(db, fund=fund, report_type="q3")
        prev.period_end = date(2024, 9, 30)
        prev.parsed_structure = {"extracted_data": {}}
        curr = seed_report(db, fund=fund, report_type="q4")
        curr.period_end = date(2024, 12, 31)
        curr.parsed_structure = {
            "extracted_data": {
                "share_changes": None,
                "financial_indicators": None,
            }
        }
        db.commit()

        res = client.get(f"/api/reports/{curr.id}/cross-period")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["report_id"] == str(curr.id)
        assert data["previous_report_id"] == str(prev.id)
        assert data["rows"] == []

