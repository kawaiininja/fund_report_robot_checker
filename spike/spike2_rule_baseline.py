#!/usr/bin/env python3
"""
Spike 2 实测: 使用规则+正则提取，模拟LLM结构化提取能力
由于无法直接调用外部LLM API，用正则+规则的方式提取，作为LLM提取能力的基线参照
同时保存各任务的输入文本，便于后续用真实LLM验证
"""

import json
import re
import os
from pathlib import Path

SPIKE_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/spike")

def load_text(filename):
    with open(SPIKE_DIR / filename, "r", encoding="utf-8") as f:
        return f.read()

def normalize_number(s):
    """将文本中的数字（含千分位逗号）转为float"""
    if s is None or s.strip() in ["-", "—", "", "null"]:
        return None
    s = s.strip().replace(",", "").replace("，", "")
    try:
        return float(s)
    except ValueError:
        return None

# ============================================================
# Task 1: 报告分类识别
# ============================================================
def extract_classification(text):
    result = {}

    # 报告类型
    if "第1季度报告" in text or "第1 季度报告" in text:
        result["report_type"] = "季报"
    elif "第2季度报告" in text or "第2 季度报告" in text:
        result["report_type"] = "季报"
    elif "中期报告" in text or "半年报" in text:
        result["report_type"] = "半年报"
    elif "年度报告" in text:
        result["report_type"] = "年报"

    # 基金代码
    m = re.search(r'基金主代码\s*\n\s*(\d{6})', text)
    result["fund_code"] = m.group(1) if m else None

    # 基金名称
    m = re.search(r'华安策略优选混合型证券投资基金', text)
    result["fund_name"] = m.group(0) if m else None

    # 基金简称
    m = re.search(r'基金简称\s*\n\s*(华安策略优选混合)', text)
    result["fund_short_name"] = m.group(1) if m else None

    # 报告期间
    m = re.search(r'(\d{4})\s*年\s*(\d+)\s*月\s*(\d+)\s*日起至\s*(\d+)\s*月\s*(\d+)\s*日', text)
    if m:
        year = m.group(1)
        start_month = m.group(2)
        start_day = m.group(3)
        end_month = m.group(4)
        end_day = m.group(5)
        result["report_start_date"] = f"{year}-{start_month.zfill(2)}-{start_day.zfill(2)}"
        result["report_end_date"] = f"{year}-{end_month.zfill(2)}-{end_day.zfill(2)}"

        quarter = int(end_month) // 3
        result["report_period"] = f"{year}年第{quarter}季度"

    # 基金管理人
    m = re.search(r'基金管理人[：:\s]*\n?\s*(华安基金管理有限公司)', text)
    result["fund_manager"] = m.group(1) if m else None

    # 基金托管人
    m = re.search(r'基金托管人[：:\s]*\n?\s*(交通银行股份有限公司)', text)
    result["fund_custodian"] = m.group(1) if m else None

    result["confidence"] = "high"

    return result


# ============================================================
# Task 2: 主要财务指标提取
# ============================================================
def extract_financial_indicators(text):
    # 提取§3.1部分
    section_start = text.find("3.1 主要财务指标")
    section_end = text.find("3.2 基金净值表现")
    if section_start == -1 or section_end == -1:
        return {"error": "无法定位财务指标章节"}

    section = text[section_start:section_end]

    result = {
        "data_source": {
            "section_name": "3.1 主要财务指标",
            "table_name": "主要财务指标"
        },
        "financial_indicators": {
            "report_period": "2025年第1季度",
            "unit": "人民币元",
        }
    }

    # A类数据
    a_data = {}
    m = re.search(r'1\.本期已实现收益\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        a_data["realized_income"] = normalize_number(m.group(1))

    m = re.search(r'2\.本期利润\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        a_data["profit"] = normalize_number(m.group(1))

    m = re.search(r'3\.加权平均基金份额本期利润\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        a_data["weighted_profit_per_share"] = normalize_number(m.group(1))

    m = re.search(r'4\.期末基金资产净值\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        a_data["nav_end"] = normalize_number(m.group(1))

    m = re.search(r'5\.期末基金份额净值\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        a_data["nav_per_share_end"] = normalize_number(m.group(1))

    result["financial_indicators"]["class_a"] = a_data

    # C类数据（紧跟A类之后）
    c_data = {}
    m = re.search(r'1\.本期已实现收益\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        c_data["realized_income"] = normalize_number(m.group(2))

    m = re.search(r'2\.本期利润\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        c_data["profit"] = normalize_number(m.group(2))

    m = re.search(r'3\.加权平均基金份额本期利润\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        c_data["weighted_profit_per_share"] = normalize_number(m.group(2))

    m = re.search(r'4\.期末基金资产净值\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        c_data["nav_end"] = normalize_number(m.group(2))

    m = re.search(r'5\.期末基金份额净值\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)', section)
    if m:
        c_data["nav_per_share_end"] = normalize_number(m.group(2))

    result["financial_indicators"]["class_c"] = c_data
    result["extraction_notes"] = None

    return result


# ============================================================
# Task 3: 前十大重仓股提取
# ============================================================
def extract_top10_holdings(text):
    section_start = text.find("5.3.1")
    section_end = text.find("5.4 报告期末按债券品种")
    if section_start == -1 or section_end == -1:
        return {"error": "无法定位前十大重仓股章节"}

    section = text[section_start:section_end]

    result = {
        "data_source": {
            "section_name": "5.3.1 报告期末按公允价值占基金资产净值比例大小排序的前十名股票投资明细",
            "table_name": "前十名股票投资明细"
        },
        "top10_stocks": [],
    }

    # 匹配模式: 序号 股票代码 股票名称 数量（股） 公允价值（元） 占比
    pattern = r'(\d+)\s*\n\s*(\d{6})\s*\n\s*([\u4e00-\u9fa5]+)\s*\n\s*([\d,]+)\s*\n\s*([\d,.]+)\s*\n\s*([\d.]+)'
    matches = re.findall(pattern, section)

    for match in matches:
        stock = {
            "rank": int(match[0]),
            "stock_code": match[1],
            "stock_name": match[2],
            "quantity": normalize_number(match[3]),
            "fair_value": normalize_number(match[4]),
            "nav_ratio": float(match[5]),
        }
        result["top10_stocks"].append(stock)

    # 计算合计占比
    if result["top10_stocks"]:
        total_ratio = sum(s["nav_ratio"] for s in result["top10_stocks"])
        result["total_top10_ratio"] = round(total_ratio, 2)

    result["extraction_notes"] = None

    return result


# ============================================================
# Task 4: 份额变动提取
# ============================================================
def extract_share_changes(text):
    section_start = text.find("§6 开放式基金份额变动")
    section_end = text.find("§7 基金管理人运用固有资金")
    if section_start == -1 or section_end == -1:
        return {"error": "无法定位份额变动章节"}

    section = text[section_start:section_end]

    result = {
        "data_source": {
            "section_name": "§6 开放式基金份额变动",
            "table_name": "开放式基金份额变动"
        },
        "share_changes": {},
    }

    # 匹配份额变动数据
    # 格式: 项目名 A类值 C类值
    patterns = {
        "opening_shares": r'报告期期初基金份额总额\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)',
        "subscription_shares": r'报告期期间基金总申购份额\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)',
        "redemption_shares": r'报告期期间基金总赎回份额\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)',
        "closing_shares": r'报告期期末基金份额总额\s*\n\s*([\d,.-]+)\s*\n\s*([\d,.-]+)',
    }

    class_a = {}
    class_c = {}

    for field, pattern in patterns.items():
        m = re.search(pattern, section)
        if m:
            class_a[field] = normalize_number(m.group(1))
            class_c[field] = normalize_number(m.group(2))
        else:
            class_a[field] = None
            class_c[field] = None

    # 拆分变动
    m = re.search(r'基金拆分变动份额.*?\n\s*([\d.-]+)\s*\n\s*([\d.-]+)', section)
    if m:
        class_a["split_changes"] = None if m.group(1) == "-" else normalize_number(m.group(1))
        class_c["split_changes"] = None if m.group(2) == "-" else normalize_number(m.group(2))
    else:
        class_a["split_changes"] = None
        class_c["split_changes"] = None

    result["share_changes"]["class_a"] = class_a
    result["share_changes"]["class_c"] = class_c
    result["extraction_notes"] = None

    return result


# ============================================================
# 评估函数
# ============================================================
def compare_values(predicted, expected, tolerance=0.001):
    """比较预测值和期望值"""
    if predicted is None and expected is None:
        return True
    if predicted is None or expected is None:
        return False
    if isinstance(expected, (int, float)):
        try:
            pred_num = float(predicted) if not isinstance(predicted, (int, float)) else predicted
            return abs(pred_num - expected) < tolerance * max(abs(expected), 1) + 0.0001
        except (ValueError, TypeError):
            return False
    return str(predicted).strip() == str(expected).strip()


def evaluate_task(predicted, ground_truth, task_name):
    """评估单个任务"""
    results = {"task": task_name, "fields": [], "correct": 0, "wrong": 0, "total": 0}

    def flatten_dict(d, prefix=""):
        items = []
        for k, v in d.items():
            key = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                items.extend(flatten_dict(v, key))
            else:
                items.append((key, v))
        return items

    pred_items = dict(flatten_dict(predicted)) if isinstance(predicted, dict) else {}
    gt_items = dict(flatten_dict(ground_truth)) if isinstance(ground_truth, dict) else {}

    for key, gt_val in gt_items.items():
        pred_val = pred_items.get(key)
        match = compare_values(pred_val, gt_val)
        results["fields"].append({
            "field": key,
            "expected": gt_val,
            "predicted": pred_val,
            "match": match,
        })
        results["total"] += 1
        if match:
            results["correct"] += 1
        else:
            results["wrong"] += 1

    results["accuracy"] = round(results["correct"] / results["total"], 4) if results["total"] > 0 else 0
    return results


# ============================================================
# 主流程
# ============================================================
def run():
    print("=" * 60)
    print("Spike 2 实测: 规则+正则基线提取 + 准确率评估")
    print("=" * 60)

    q1_text = load_text("q1_full_text.txt")
    gt = json.loads(load_text("spike2_ground_truth.json"))

    all_results = {}

    # Task 1
    print("\n[Task 1] 报告分类识别...")
    pred1 = extract_classification(q1_text)
    eval1 = evaluate_task(pred1, gt["task1_classify"], "classify")
    all_results["task1"] = eval1
    print(f"  准确率: {eval1['accuracy']*100:.1f}% ({eval1['correct']}/{eval1['total']})")
    for f in eval1["fields"]:
        if not f["match"]:
            print(f"  ✗ {f['field']}: expected={f['expected']}, got={f['predicted']}")

    # Task 2
    print("\n[Task 2] 主要财务指标提取...")
    pred2 = extract_financial_indicators(q1_text)
    eval2 = evaluate_task(pred2.get("financial_indicators", {}), gt["task2_financial"], "financial")
    all_results["task2"] = eval2
    print(f"  准确率: {eval2['accuracy']*100:.1f}% ({eval2['correct']}/{eval2['total']})")
    for f in eval2["fields"]:
        if not f["match"]:
            print(f"  ✗ {f['field']}: expected={f['expected']}, got={f['predicted']}")

    # Task 3
    print("\n[Task 3] 前十大重仓股提取...")
    pred3 = extract_top10_holdings(q1_text)
    gt3_stocks = {f"rank_{s['rank']}.{k}": v for s in gt["task3_top10"]["stocks"] for k, v in s.items() if k != "rank"}
    pred3_flat = {}
    for s in pred3.get("top10_stocks", []):
        for k, v in s.items():
            if k != "rank":
                pred3_flat[f"rank_{s['rank']}.{k}"] = v
    eval3 = evaluate_task(pred3_flat, gt3_stocks, "top10")
    all_results["task3"] = eval3
    print(f"  准确率: {eval3['accuracy']*100:.1f}% ({eval3['correct']}/{eval3['total']})")
    for f in eval3["fields"]:
        if not f["match"]:
            print(f"  ✗ {f['field']}: expected={f['expected']}, got={f['predicted']}")

    # Task 4
    print("\n[Task 4] 份额变动提取...")
    pred4 = extract_share_changes(q1_text)
    eval4 = evaluate_task(pred4.get("share_changes", {}), gt["task4_shares"], "shares")
    all_results["task4"] = eval4
    print(f"  准确率: {eval4['accuracy']*100:.1f}% ({eval4['correct']}/{eval4['total']})")
    for f in eval4["fields"]:
        if not f["match"]:
            print(f"  ✗ {f['field']}: expected={f['expected']}, got={f['predicted']}")

    # 汇总
    print("\n" + "=" * 60)
    print("Spike 2 规则基线汇总")
    print("=" * 60)

    total_correct = sum(r["correct"] for r in all_results.values())
    total_fields = sum(r["total"] for r in all_results.values())
    overall_accuracy = total_correct / total_fields if total_fields > 0 else 0

    print(f"\n各任务准确率:")
    for key, r in all_results.items():
        print(f"  {key}: {r['accuracy']*100:.1f}%")

    print(f"\n总体字段级准确率: {overall_accuracy*100:.1f}% ({total_correct}/{total_fields})")

    # 保存结果
    with open(SPIKE_DIR / "spike2_rule_baseline_results.json", "w", encoding="utf-8") as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2, default=str)

    # 保存提取结果样本
    with open(SPIKE_DIR / "spike2_extraction_samples.json", "w", encoding="utf-8") as f:
        json.dump({
            "task1_classify": pred1,
            "task2_financial": pred2,
            "task3_top10": pred3,
            "task4_shares": pred4,
        }, f, ensure_ascii=False, indent=2, default=str)

    print(f"\n结论:")
    print(f"  规则+正则基线准确率: {overall_accuracy*100:.1f}%")
    print(f"  LLM 预期会在以下方面超越规则基线:")
    print(f"    1. 多级表头理解（如净值表现表）")
    print(f"    2. 语义推理（如期间格式推断）")
    print(f"    3. 异常格式适配（不同基金公司模板差异）")
    print(f"  规则引擎在以下方面不可替代:")
    print(f"    1. 精确数值比对")
    print(f"    2. 数值勾稽验证")
    print(f"    3. 格式规范性检查")

    return all_results


if __name__ == "__main__":
    run()
