"""Typer CLI"""

from pathlib import Path

import typer

from .utils.report_discovery import discover_reports

app = typer.Typer(help="基金报告数据提取工具")


def _auto_discover(report_dir: Path, registry=None):
    """从文件名+目录解析基金代码/报告期/报告类型。"""
    return discover_reports(report_dir, registry=registry)


@app.command()
def extract_only(
    input: str = typer.Option(..., help="Word 报告路径"),
    fund_code: str = typer.Option(..., help="基金代码"),
    report_type: str = typer.Option(..., help="年报/中报/季报"),
    period: str = typer.Option("", help="报告期"),
    rules_dir: str = typer.Option("./", help="规则表目录"),
    db: str = typer.Option("./output/extract.db", help="SQLite 输出路径"),
):
    """单基金提取"""
    from .pipeline.orchestrator import ExtractPipeline

    pipeline = ExtractPipeline(Path(rules_dir))
    pipeline.initialize()
    result = pipeline.extract_only(
        Path(input), fund_code, report_type, period, Path(db)
    )
    typer.echo(f"run_id: {result.summary['run_id']}")
    typer.echo(f"tables: {result.summary['tables_found']} found, {result.summary['tables_named']} named, {result.summary['tables_unnamed']} unnamed")
    typer.echo(f"fields: {result.summary['fields_extracted']} extracted, {result.summary['store_count']} stored")


@app.command()
def batch(
    report_dir: str = typer.Option(..., help="报告目录"),
    rules_dir: str = typer.Option("./", help="规则表目录"),
    db: str = typer.Option("./output/extract.db", help="SQLite 输出路径"),
    fund_list: str = typer.Option("", help="基金列表文件，一行一个代码"),
    auto_discover: bool = typer.Option(False, help="从文件名自动解析基金代码/报告期"),
    fund_codes: str = typer.Option("", help="逗号分隔的基金代码（少量测试用）"),
):
    """批量提取"""
    from .pipeline.orchestrator import ExtractPipeline, ExtractionResult

    pipeline = ExtractPipeline(Path(rules_dir))
    pipeline.initialize()

    reports = []

    if auto_discover:
        discovery = _auto_discover(Path(report_dir), registry=pipeline.loader.get_fund_registry())
        reports = discovery.reports
        unmatched_files = discovery.unmatched
    elif fund_codes:
        codes = [c.strip() for c in fund_codes.split(",")]
        for code in codes:
            for f in Path(report_dir).rglob(f"*{code}*.docx"):
                reports.append({"path": f, "fund_code": code, "period": "", "report_type": "年报"})
    elif fund_list:
        with open(fund_list) as fh:
            codes = [line.strip() for line in fh if line.strip()]
        for code in codes:
            for f in Path(report_dir).rglob(f"*{code}*.docx"):
                reports.append({"path": f, "fund_code": code, "period": "", "report_type": "年报"})

    results: list[ExtractionResult] = []
    registry = pipeline.loader.get_fund_registry()
    skipped = 0
    failed = 0
    unmatched_files = unmatched_files if auto_discover else []
    unmatched_count = len(unmatched_files)
    for item in unmatched_files:
        typer.echo(f"无法识别: {item['path']} ({item['reason']})")

    for r in reports:
        if not registry.has_fund(r["fund_code"]):
            typer.echo(f"跳过(非白名单): {r['fund_code']} {r['report_type']}")
            skipped += 1
            continue
        typer.echo(f"处理: {r['fund_code']} {r['report_type']}…")
        try:
            result = pipeline.extract_only(
                r["path"], r["fund_code"], r["report_type"], r["period"], Path(db)
            )
        except Exception as exc:
            typer.echo(f"  ✗ 失败: {exc}")
            failed += 1
            continue
        results.append(result)
        typer.echo(f"  → {result.summary['fields_extracted']} fields, run_id={result.summary['run_id']}")

    total = sum(r.summary["fields_extracted"] for r in results)
    typer.echo(
        f"\n总计: {len(results)} 成功, {skipped} 跳过(非白名单), {failed} 失败, "
        f"{unmatched_count} 无法识别, {total} fields"
    )


@app.command()
def inspect_run(
    run_id: str = typer.Option(..., help="Run ID"),
    db: str = typer.Option("./output/extract.db", help="SQLite 路径"),
):
    """查看 run 详情"""
    from .output.exporters import inspect_run

    info = inspect_run(Path(db), run_id)
    import json
    typer.echo(json.dumps(info, ensure_ascii=False, indent=2, default=str))


@app.command()
def export_fields(
    run_id: str = typer.Option(..., help="Run ID"),
    format: str = typer.Option("json", help="json/csv/simple"),
    output: str = typer.Option(..., help="输出文件路径"),
    db: str = typer.Option("./output/extract.db", help="SQLite 路径"),
    clean_names: bool = typer.Option(False, help="清洗项目名（去除编号前缀/列号后缀）"),
    recon_style: bool = typer.Option(False, help="项目名前追加报告类型前缀以匹配勾稽规则表"),
):
    """导出字段到 JSON/CSV/简洁项目名+数值 CSV"""
    from .output.exporters import export_json, export_csv, export_project_value_csv

    if format == "json":
        export_json(Path(db), run_id, Path(output))
    elif format == "csv":
        export_csv(Path(db), run_id, Path(output))
    elif format == "simple":
        export_project_value_csv(Path(db), run_id, Path(output), clean_names=clean_names, recon_style=recon_style)
    else:
        raise typer.BadParameter("format must be json, csv, or simple")
    typer.echo(f"导出完成: {output}")


@app.command()
def reconcile_only(
    run_id: str = typer.Option(..., help="提取 run_id"),
    rules_dir: str = typer.Option("./", help="规则表目录"),
    db: str = typer.Option("./output/extract.db", help="SQLite 路径"),
    scope: str = typer.Option("current", help="current/cross/all"),
    fund_type: str = typer.Option("", help="基金类型（用于规则过滤）"),
    is_new_fund: bool = typer.Option(False, help="是否新基金（用于规则过滤）"),
    output: str = typer.Option("", help="校验结果导出路径，可选"),
    format: str = typer.Option("json", help="json/csv/markdown"),
):
    """执行 Phase 6 勾稽校验"""
    from .config.fund_registry import FundRegistry
    from .reconciliation.data_loader import SQLiteReconciliationDataLoader
    from .reconciliation.engine import ReconciliationEngine
    from .output.exporters import (
        export_reconciliation_csv,
        export_reconciliation_json,
        export_reconciliation_markdown,
    )

    rules_path = Path(rules_dir)
    engine = ReconciliationEngine(Path(db))
    summary = engine.reconcile_run_from_rules_dir(
        extract_run_id=run_id,
        rules_dir=rules_path,
        scope=scope,
        fund_type=fund_type,
        is_new_fund=is_new_fund,
    )
    engine.close()

    fund_name = ""
    fund_info_path = rules_path / "基金信息表.xlsx"
    if fund_info_path.exists():
        registry = FundRegistry(rules_path)
        registry.load()
        extract_meta = SQLiteReconciliationDataLoader(Path(db)).load_run_meta(run_id)
        fund = registry.get_fund(extract_meta.fund_code)
        if fund:
            fund_name = fund.fund_name

    typer.echo(f"recon_run_id: {summary.recon_run_id}")
    typer.echo(f"status: {summary.status}")
    typer.echo(
        "rules: "
        f"{summary.rules_total} total, "
        f"{summary.rules_passed} passed, "
        f"{summary.rules_failed} failed, "
        f"{summary.rules_skipped} skipped"
    )

    if output:
        fmt = format.lower()
        if fmt == "json":
            export_reconciliation_json(Path(db), summary.recon_run_id, Path(output))
        elif fmt == "csv":
            export_reconciliation_csv(Path(db), summary.recon_run_id, Path(output))
        elif fmt == "markdown":
            export_reconciliation_markdown(
                Path(db),
                summary.recon_run_id,
                Path(output),
                fund_name=fund_name,
            )
        else:
            raise typer.BadParameter("format must be json, csv, or markdown")
        typer.echo(f"导出完成: {output}")


@app.command()
def export_all_simple(
    output: str = typer.Option(..., help="输出 CSV 路径"),
    db: str = typer.Option("./output/extract.db", help="SQLite 路径"),
    clean_names: bool = typer.Option(False, help="清洗项目名（去除编号前缀/列号后缀）"),
    recon_style: bool = typer.Option(False, help="项目名前追加报告类型前缀以匹配勾稽规则表"),
):
    """导出数据库中所有 run 的数值结果为“基金代码+项目名+数值”CSV"""
    from .output.exporters import export_all_simple_csv

    export_all_simple_csv(Path(db), Path(output), clean_names=clean_names, recon_style=recon_style)
    typer.echo(f"导出完成: {output}")


if __name__ == "__main__":
    app()
