"""compare_parity 纯函数比对器单测。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.parity.compare_parity import (
    SOURCE_STATUS_MAP,
    append_log,
    compare_reports,
    render_markdown,
)


def _side(side, extraction=None, recon=None):
    return {
        "meta": {"side": side, "fund_code": "000072", "report_year": "2025",
                 "generated_at": "2026-07-19T00:00:00"},
        "extraction": extraction or {},
        "recon": recon or [],
    }


def _recon(scope="current", rule_no="G-001", formula="[A] = [B]", result="pass"):
    return {"scope": scope, "rule_no": rule_no, "formula": formula,
            "result": result, "detail": ""}


class TestExtractionCompare:
    def test_identical_is_clean(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0},
                               "名称": {"raw": "华安", "value": None}})
        tgt = _side("target", {"K1": {"raw": "100.0", "value": 100.0},
                               "名称": {"raw": "华安", "value": None}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "一致"
        assert report["extraction"]["numeric_equal"] == 1
        assert not report["extraction"]["text_pending"]

    def test_numeric_diff_is_inconsistent(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0}})
        tgt = _side("target", {"K1": {"raw": "101", "value": 101.0}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        assert report["extraction"]["numeric_diff"] == [
            {"key": "K1", "source": 100.0, "target": 101.0}]

    def test_text_diff_goes_pending(self):
        src = _side("source", {"名称": {"raw": "华安稳健回报", "value": None}})
        tgt = _side("target", {"名称": {"raw": "华安稳健回报混合", "value": None}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "待确认"
        assert len(report["extraction"]["text_pending"]) == 1

    def test_orphan_keys_partitioned(self):
        src = _side("source", {"A": {"raw": "1", "value": 1.0},
                               "B": {"raw": "2", "value": 2.0}})
        tgt = _side("target", {"B": {"raw": "2", "value": 2.0},
                               "C": {"raw": "3", "value": 3.0}})
        report = compare_reports(src, tgt)
        assert report["extraction"]["only_in_source"] == ["A"]
        assert report["extraction"]["only_in_target"] == ["C"]
        assert report["verdict"] == "待确认"

    def test_none_vs_number_is_diff(self):
        src = _side("source", {"K1": {"raw": "", "value": None}})
        tgt = _side("target", {"K1": {"raw": "0", "value": 0.0}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        assert report["extraction"]["numeric_diff"][0]["source"] is None


class TestReconCompare:
    def test_status_map_covers_source_values(self):
        assert SOURCE_STATUS_MAP["核对一致"] == "pass"
        assert SOURCE_STATUS_MAP["核对不一致"] == "failed"
        assert SOURCE_STATUS_MAP["所有基金无数据"] == "skipped"
        assert SOURCE_STATUS_MAP["所有基金不适用"] == "skipped"
        assert SOURCE_STATUS_MAP["文件未导入"] == "skipped"

    def test_aligned_and_mapped_conclusions(self):
        src = _side("source", recon=[_recon(result="核对一致"),
                                     _recon(rule_no="G-002", result="所有基金不适用")])
        tgt = _side("target", recon=[_recon(), _recon(rule_no="G-002", result="skipped")])
        report = compare_reports(src, tgt)
        assert report["verdict"] == "一致"
        assert report["recon"]["aligned"] == 2

    def test_conclusion_diff_detected(self):
        src = _side("source", recon=[_recon(result="核对不一致")])
        tgt = _side("target", recon=[_recon(result="pass")])
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        d = report["recon"]["conclusion_diff"][0]
        assert d["source_result"] == "核对不一致" and d["target_result"] == "pass"

    def test_orphan_rules_partitioned(self):
        src = _side("source", recon=[_recon(rule_no="G-001", formula="A = B"),
                                     _recon(rule_no="G-009", formula="C = D")])
        tgt = _side("target", recon=[_recon(rule_no="G-001", formula="A = B"),
                                     _recon(rule_no="G-010", formula="E = F")])
        report = compare_reports(src, tgt)
        assert [r["rule_no"] for r in report["recon"]["only_in_source"]] == ["G-009"]
        assert [r["rule_no"] for r in report["recon"]["only_in_target"]] == ["G-010"]
        assert report["verdict"] == "待确认"

    def test_alignment_by_formula_not_rule_no(self):
        """rule_no 编号体系不同（源序号 vs 目标 UFA-n），按归一化公式对齐。"""
        src = _side("source", recon=[_recon(rule_no="118", formula="A = B", result="核对一致")])
        tgt = _side("target", recon=[_recon(rule_no="UFA-118", formula="A=B", result="pass")])
        report = compare_reports(src, tgt)
        assert report["recon"]["aligned"] == 1
        assert report["verdict"] == "一致"

    def test_formula_whitespace_normalized(self):
        src = _side("source", recon=[_recon(rule_no="1", formula="A =\nB", result="核对一致")])
        tgt = _side("target", recon=[_recon(rule_no="UFA-1", formula="A = B", result="pass")])
        report = compare_reports(src, tgt)
        assert report["recon"]["aligned"] == 1

    def test_duplicate_formula_pairs_and_orphans_extra(self):
        """同一公式多次出现时按序配对，多出的一侧进孤儿。"""
        src = _side("source", recon=[_recon(rule_no="1", formula="A = B"),
                                     _recon(rule_no="2", formula="A = B")])
        tgt = _side("target", recon=[_recon(rule_no="UFA-1", formula="A = B")])
        report = compare_reports(src, tgt)
        assert report["recon"]["aligned"] == 1
        assert [r["rule_no"] for r in report["recon"]["only_in_source"]] == ["2"]

    def test_cross_skipped_equivalent_when_source_has_no_cross(self):
        """源无历史文件不跑 cross，目标 cross 全 skipped → 等价，不计孤儿。"""
        src = _side("source", recon=[_recon(scope="current", rule_no="1", formula="A = B")])
        tgt = _side("target", recon=[_recon(scope="current", rule_no="UFA-1", formula="A = B"),
                                     _recon(scope="cross", rule_no="UFA-2", formula="C = D",
                                            result="skipped")])
        report = compare_reports(src, tgt)
        assert report["recon"]["equivalent_skipped"] == 1
        assert not report["recon"]["only_in_target"]
        assert report["verdict"] == "一致"

    def test_cross_failed_not_equivalent(self):
        """目标 cross 非 skipped（真实跑了且失败）→ 仍是孤儿。"""
        src = _side("source", recon=[_recon(scope="current", rule_no="1", formula="A = B")])
        tgt = _side("target", recon=[_recon(scope="current", rule_no="UFA-1", formula="A = B"),
                                     _recon(scope="cross", rule_no="UFA-2", formula="C = D",
                                            result="failed")])
        report = compare_reports(src, tgt)
        assert report["recon"]["equivalent_skipped"] == 0
        assert len(report["recon"]["only_in_target"]) == 1


class TestRenderAndLog:
    def test_render_sections(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0}}, [_recon()])
        tgt = _side("target", {"K1": {"raw": "101", "value": 101.0}}, [_recon(result="failed")])
        md = render_markdown(compare_reports(src, tgt))
        assert "# L3 黄金基准比对报告" in md
        assert "不一致" in md
        assert "K1" in md and "G-001" in md
        assert "待人工确认" in md

    def test_append_log_creates_and_appends(self, tmp_path):
        log = tmp_path / "比对日志.md"
        report = compare_reports(_side("source"), _side("target"))
        append_log(log, report, "华安2025_v1")
        append_log(log, report, "华安2025_v2")
        text = log.read_text(encoding="utf-8")
        assert text.count("华安2025_v1") == 1 and text.count("华安2025_v2") == 1
        assert "# 并行运行比对日志" in text
