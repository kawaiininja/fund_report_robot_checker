import re
from app.services.rule_models import RuleContext, IssueCandidate
from app.services.rules.registry import register_rule

@register_rule("basic")
def rule_R0412_net_value_deviation(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0412: 期末净值与上期偏差超过 20%"""
    results = []

    for sec in ctx.sections:
        text = sec.get("full_text", "")

        nav_row_pattern = re.compile(
            r"\|\s*期末基金\s*份额\s*净值\s*\|([\d\s.,|]+)\|"
        )
        nav_match = nav_row_pattern.search(text)
        if nav_match:
            raw_cells = nav_match.group(0).split("|")[2:]  
            values = []
            for cell in raw_cells:
                cell_clean = cell.replace(" ", "").replace(",", "").replace("\n", "").strip()
                if cell_clean:
                    try:
                        values.append(float(cell_clean))
                    except ValueError:
                        pass
            if len(values) >= 4:
                pairs = [(values[0], values[2], "A类"), (values[1], values[3], "C类")]
            elif len(values) >= 2:
                pairs = [(values[0], values[1], "")]
            else:
                pairs = []

            for current_val, previous_val, share_class in pairs:
                if not (0.1 <= current_val <= 100 and 0.1 <= previous_val <= 100):
                    continue
                if previous_val > 0:
                    deviation = abs(current_val - previous_val) / previous_val
                    if deviation > 0.20:
                        desc_suffix = f"（{share_class}）" if share_class else ""
                        results.append(IssueCandidate(
                            rule_code="R-0412",
                            severity="danger",
                            section_id=sec.get("id", ""),
                            title="期末净值偏差超过 20%",
                            description=f"本期期末基金份额净值 {current_val:.4f} 元，上期 {previous_val:.4f} 元，"
                                        f"偏差 {deviation:.1%}，超过 20% 阈值{desc_suffix}",
                            node_id=f"{sec.get('id', '')}.p0",
                        ))
            if nav_match:
                continue  

        current_val = None
        previous_val = None

        current_match = re.search(
            r"(?:期末|报告期末)[^，。\n]{0,20}份额净值[为\s:]*([\d.]+)\s*元", text
        )
        if current_match:
            current_val = float(current_match.group(1))

        previous_match = re.search(
            r"(?:上期末|期初|上年度末)[^，。\n]{0,20}份额净值[为\s:]*([\d.]+)\s*元", text
        )
        if previous_match:
            previous_val = float(previous_match.group(1))

        if current_val and previous_val:
            if not (0.1 <= current_val <= 100 and 0.1 <= previous_val <= 100):
                continue
            if previous_val > 0:
                deviation = abs(current_val - previous_val) / previous_val
                if deviation > 0.20:
                    results.append(IssueCandidate(
                        rule_code="R-0412",
                        severity="danger",
                        section_id=sec.get("id", ""),
                        title="期末净值偏差超过 20%",
                        description=f"本期期末基金份额净值 {current_val:.4f} 元，上期 {previous_val:.4f} 元，"
                                    f"偏差 {deviation:.1%}，超过 20% 阈值",
                        node_id=f"{sec.get('id', '')}.p0",
                    ))
    return results

@register_rule("basic")
def rule_R0420_top10_concentration(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0420: 前十大重仓股占比合计超 60%（正则版本）"""
    results = []
    row_pattern = re.compile(
        r"\|\s*(\d{1,2})\s*\|\s*(\d{6})\s*\|[^|]+\|[^|]+\|[^|]+\|\s*([\d.]+)\s*\|"
    )
    table_header_pattern = re.compile(
        r"\|\s*序号\s*\|\s*股票\s*代\s*码\s*\|\s*股票名称\s*\|"
    )

    for sec in ctx.sections:
        text = sec.get("full_text", "")

        header_match = table_header_pattern.search(text)
        if not header_match:
            continue

        segment = text[header_match.start():header_match.start() + 2000]

        matches = row_pattern.findall(segment)
        if not matches:
            continue

        percentages = []
        for seq, code, pct in matches:
            val = float(pct)
            if 0.01 <= val <= 30 and int(seq) <= 10:
                percentages.append(val)

        if not percentages:
            continue

        total = sum(percentages)
        if total > 100:
            continue
        if total > 60:
            results.append(IssueCandidate(
                rule_code="R-0420",
                severity="warning",
                section_id=sec.get("id", ""),
                title="前十大重仓股占比合计超 60%",
                description=f"前十大重仓股公允价值占基金资产净值比例合计 {total:.2f}%，超出 60% 警戒线"
                            f"（{len(percentages)} 只股票）",
                node_id=f"{sec.get('id', '')}.p0",
            ))
    return results

@register_rule("basic")
def rule_R0501_manager_change(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0501: 基金经理变更未在重大事项中体现"""
    results = []
    has_major_events = False
    mentions_manager_change = False

    for sec in ctx.sections:
        title = sec.get("title", "")
        text = sec.get("full_text", "")
        if "重大事项" in title or "重大事件" in title:
            has_major_events = True
            if "基金经理" in text and ("变更" in text or "离任" in text or "聘任" in text):
                mentions_manager_change = True

    if has_major_events and not mentions_manager_change:
        for sec in ctx.sections:
            if "重大事项" in sec.get("title", "") or "重大事件" in sec.get("title", ""):
                results.append(IssueCandidate(
                    rule_code="R-0501",
                    severity="info",
                    section_id=sec.get("id", ""),
                    title="基金经理变更未在重大事项中体现",
                    description="重大事项章节未提及基金经理变更情况，请核实是否有变更未披露",
                    node_id=f"{sec.get('id', '')}.p0",
                ))
                break
    return results
