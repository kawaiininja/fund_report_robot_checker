"""前置验证：检查 fund_extractor 单通道的提取覆盖率与 UFA 键命中度。

验证目标：
1. fund_extractor 能加载全部配置（基金信息表/表格提取规则表/勾稽规则表）
2. 钩稽公式中引用的 FieldRef token 能被 fund_extractor 提取规则覆盖
3. 对比 fund_extraction 降级路径产出的 UFA 键（SHARE_*/HOLDER_*/NAV_*）是否在 fund_extractor 规则覆盖范围内

用法：
    cd backend && python scripts/validate_single_channel_coverage.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# 确保 backend 在 path
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fund_extractor.config.loader import ConfigLoader
from fund_extractor.config.models import ReportType
from app.services.ufa.reconciliation.formula_parser import FormulaParser
from app.services.ufa.reconciliation.formula_ast import FieldRef


def main() -> int:
    config_dir = Path(__file__).resolve().parent.parent.parent / "docs"
    print(f"[1] 配置目录: {config_dir}")

    # ---- 加载 fund_extractor 配置 ----
    loader = ConfigLoader(config_dir)
    try:
        loader.load_all()
        print("[1] fund_extractor 配置加载成功")
    except Exception as e:
        print(f"[1] fund_extractor 配置加载失败: {e}")
        return 1

    # ---- 收集 fund_extractor 能产出的表名集合 ----
    extraction_rules = loader.get_extraction_rules()
    extractor_table_names: set[str] = set()
    for report_type in ("年报", "中报", "季报"):
        rules = extraction_rules.rule_map.get(report_type, {})
        extractor_table_names.update(rules.keys())

    print(f"[2] fund_extractor 提取规则覆盖表名数: {len(extractor_table_names)}")
    for name in sorted(extractor_table_names):
        print(f"    - {name}")

    # ---- 检查 3.1 专项规则 ----
    rule_31_keys = sorted(extraction_rules.rule_31.keys())
    print(f"[2] 3.1 专项规则份额列数: {rule_31_keys}")

    # ---- 收集 fund_extraction 降级路径的 UFA 键 ----
    # extraction_fields.py 中硬编码的 UFA 键
    legacy_ufa_keys = {
        "SHARE_BEGIN", "SHARE_SUB", "SHARE_RED", "SHARE_END",
        "HOLDER_INST_RATIO", "HOLDER_IND_RATIO",
        "NAV_GROWTH", "NAV_BENCHMARK", "NAV_DIFF",
    }
    print(f"\n[3] fund_extraction 降级路径硬编码 UFA 键 ({len(legacy_ufa_keys)}):")
    for key in sorted(legacy_ufa_keys):
        print(f"    - {key}")

    # ---- 加载钩稽规则并提取公式中的 FieldRef token ----
    recon_rules = loader.get_reconciliation_rules()
    all_rules = recon_rules.get_rules("all")
    print(f"\n[4] 钩稽规则总数: {len(all_rules)}")

    parser = FormulaParser()
    all_tokens: set[str] = set()
    token_to_formulas: dict[str, list[str]] = {}

    for rule in all_rules:
        try:
            equation = parser.parse(rule.formula)
            tokens = _collect_field_refs(equation)
            for token in tokens:
                all_tokens.add(token)
                token_to_formulas.setdefault(token, []).append(rule.formula)
        except Exception:
            pass

    print(f"[4] 钩稽公式引用的唯一 FieldRef token 数: {len(all_tokens)}")

    # ---- 分析 token 类型 ----
    simple_tokens = {t for t in all_tokens if not _is_complex_address(t)}
    complex_tokens = {t for t in all_tokens if _is_complex_address(t)}

    print(f"    简单 token（如 SHARE_BEGIN）: {len(simple_tokens)}")
    print(f"    复杂 token（四层地址式）: {len(complex_tokens)}")

    # ---- 检查简单 token 是否在 fund_extraction 硬编码键中 ----
    simple_in_legacy = simple_tokens & legacy_ufa_keys
    simple_not_in_legacy = simple_tokens - legacy_ufa_keys

    print(f"\n[5] 简单 token 覆盖分析:")
    print(f"    在 fund_extraction 硬编码键中: {len(simple_in_legacy)}")
    for t in sorted(simple_in_legacy):
        print(f"      ✓ {t}")
    print(f"    不在 fund_extraction 硬编码键中（需 fund_extractor 覆盖）: {len(simple_not_in_legacy)}")
    for t in sorted(simple_not_in_legacy):
        print(f"      ? {t}")

    # ---- 检查复杂 token 的表名是否在 fund_extractor 提取规则中 ----
    complex_covered = set()
    complex_uncovered = set()
    for token in complex_tokens:
        table_name = _extract_table_name_from_token(token)
        if table_name and table_name in extractor_table_names:
            complex_covered.add(token)
        else:
            complex_uncovered.add(token)

    print(f"\n[6] 复杂 token（四层地址式）覆盖分析:")
    print(f"    表名在 fund_extractor 规则中: {len(complex_covered)}")
    print(f"    表名不在 fund_extractor 规则中: {len(complex_uncovered)}")
    if complex_uncovered:
        print("    未覆盖的表名:")
        uncovered_tables: set[str] = set()
        for token in sorted(complex_uncovered):
            table_name = _extract_table_name_from_token(token)
            if table_name:
                uncovered_tables.add(table_name)
        for t in sorted(uncovered_tables):
            print(f"      ✗ {t}")

    # ---- 汇总 ----
    total_tokens = len(all_tokens)
    covered = len(simple_in_legacy) + len(complex_covered)
    coverage_pct = (covered / total_tokens * 100) if total_tokens > 0 else 0

    print(f"\n[7] 覆盖率汇总:")
    print(f"    总 FieldRef token: {total_tokens}")
    print(f"    已覆盖: {covered} ({coverage_pct:.1f}%)")
    print(f"    未覆盖: {total_tokens - covered} ({100 - coverage_pct:.1f}%)")

    # ---- 检查 fund_extraction 降级路径是否补充了 fund_extractor 不覆盖的 token ----
    # 降级路径的 SHARE_*/HOLDER_*/NAV_* 是否在复杂 token 中被引用？
    legacy_needed = simple_tokens & legacy_ufa_keys
    if legacy_needed:
        print(f"\n[8] 风险评估:")
        print(f"    fund_extraction 降级路径产出的 {len(legacy_needed)} 个 UFA 键被钩稽公式引用:")
        for t in sorted(legacy_needed):
            formulas = token_to_formulas.get(t, [])
            print(f"      {t} → 被 {len(formulas)} 条公式引用")
        print(f"    若移除 fund_extraction，这些键需由 fund_extractor 提取规则覆盖")
        print(f"    或由 extract_pipeline_service 的补全逻辑映射")

    print("\n验证完成。")
    return 0


def _collect_field_refs(equation) -> set[str]:
    """递归收集 AST 中的所有 FieldRef token。"""
    from app.services.ufa.reconciliation.formula_ast import (
        Equation, BinaryOp, FunctionCall, FieldRef, Number,
    )
    tokens: set[str] = set()

    def _walk(node):
        if isinstance(node, Equation):
            _walk(node.left)
            _walk(node.right)
        elif isinstance(node, BinaryOp):
            _walk(node.left)
            _walk(node.right)
        elif isinstance(node, FunctionCall):
            for arg in node.args:
                _walk(arg)
        elif isinstance(node, FieldRef):
            tokens.add(node.token)

    _walk(equation)
    return tokens


def _is_complex_address(token: str) -> bool:
    """判断是否为四层地址式 token（含下划线分隔的表名）。"""
    # 简单 token: SHARE_BEGIN, HOLDER_INST_RATIO, NAV_GROWTH 等纯大写
    if re.match(r"^[A-Z][A-Z_]*$", token):
        return False
    return True


def _extract_table_name_from_token(token: str) -> str | None:
    """从复杂 token 中提取表名部分。

    token 格式: 表名_项目_期间 或 表名_（份额X）_项目_期间
    """
    # 尝试匹配已知表名前缀
    # 常见表名: "3.1 主要会计数据和财务指标", "7.1 资产负债表", "7.2 利润表" 等
    match = re.match(r"^([\d\.]+ [^_]+(?:（[^）]+）)?)_", token)
    if match:
        return match.group(1)
    return None


if __name__ == "__main__":
    sys.exit(main())
