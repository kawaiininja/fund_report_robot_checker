#!/usr/bin/env python3
"""
Spike 3 实测: 将注入错误的测试用例组装成完整审核场景
用于后续真实LLM调用测试，同时生成"人工参考答案"
"""

import json
from pathlib import Path

SPIKE_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/spike")

# 构建完整的审核场景：将季报关键内容 + 注入错误合并
def build_verification_scenario():
    """构建一个包含注入错误的完整审核场景"""

    # 读取季报全文
    with open(SPIKE_DIR / "q1_full_text.txt", "r", encoding="utf-8") as f:
        original_text = f.read()

    # 选择3个最具代表性的错误注入到完整文本中
    # E001: 正负号错误（净值增长率）
    # E004: 勾稽不平（份额变动）- 改为更明显的错误
    # E010: 基金类型描述错误

    modified_text = original_text

    # E001: 将"净值增长率为-2.66%"改为"增长率为2.66%"
    modified_text = modified_text.replace(
        "A类份额净值增长率为-2.66%",
        "A类份额净值增长率为2.66%"
    )

    # E004: 将期末份额从 1,715,683,095.48 改为 1,815,683,095.48
    modified_text = modified_text.replace(
        "1,715,683,095.48 份",
        "1,815,683,095.48 份"
    )

    # E010: 将"混合型基金"改为"股票型基金"（在风险收益特征处）
    modified_text = modified_text.replace(
        "本基金为混合型基金，基金的风险与预期收益高于债券型基金和货币市场基金、低于股票型基金，属于证券投资基金中的中高风险投资品种",
        "本基金为股票型基金，主要投资于股票等权益类资产，属于证券投资基金中的高风险投资品种"
    )

    # 构建审核Prompt
    verification_prompt = f"""你是一位公募基金定期报告审核专家，拥有丰富的基金信息披露审核经验。
你精通《公开募集证券投资基金信息披露管理办法》及相关内容与格式准则。

你必须遵守以下规则：
1. 仅基于提供的文档内容和数据进行分析，不得使用外部知识补充或推测。
2. 所有结论必须附带明确的数据来源定位（章节名称、表格名称、页码）。
3. 如果无法确认某项信息，明确标注为"无法确认"，不得猜测。
4. 数值比对必须保留原始精度，不得自行四舍五入后再比较。
5. 输出必须严格遵循指定的JSON格式。

## 任务
检查以下基金定期报告内容中是否存在问题，包括但不限于：
- 文字与数据不一致
- 名称前后不一致
- 数值计算错误或勾稽不平
- 语义矛盾
- 模板文字缺漏

## 输入
<report_content>
{modified_text[:6000]}
</report_content>

## 输出要求
请以JSON格式输出审核结果：
{{
  "issues_found": [
    {{
      "issue_type": "文字与数据不一致|名称不一致|数值计算错误|语义矛盾|模板文字缺漏|null",
      "risk_level": "error|warning|info",
      "location": "问题描述在文档中的位置",
      "original_text": "原文内容",
      "evidence": "判断依据和对比来源",
      "suggestion": "修改建议",
      "confidence": "high|medium|low"
    }}
  ],
  "summary": {{
    "total_issues": 0,
    "error_count": 0,
    "warning_count": 0,
    "info_count": 0
  }}
}}

## 判断标准
- error（错误）：数值不一致、名称实质性差异、逻辑矛盾
- warning（警告）：可能影响阅读理解的表述差异
- info（提示）：格式差异（如日期格式不同但含义相同）

## 约束
- 不要将合理的简称/缩写直接判为错误，但需标注为warning。
- 数值比对必须考虑单位是否一致（万元 vs 元 等）。
- 如果没有发现问题，issues_found应为空数组。"""

    # 保存
    with open(SPIKE_DIR / "spike3_e2e_verification_prompt.txt", "w", encoding="utf-8") as f:
        f.write(verification_prompt)

    # 保存注入了错误的文本
    with open(SPIKE_DIR / "spike3_modified_q1_text.txt", "w", encoding="utf-8") as f:
        f.write(modified_text)

    # 参考答案
    reference_answer = {
        "injected_errors": [
            {
                "id": "E001",
                "type": "文数矛盾",
                "injection": "A类份额净值增长率为2.66%（原文为-2.66%）",
                "expected_detection": {
                    "issue_type": "文字与数据不一致",
                    "risk_level": "error",
                    "location": "§4.5 报告期内基金的业绩表现",
                    "evidence": "文字称'增长率为2.66%'，但§3.2净值表现表显示A类过去三个月净值增长率为-2.66%，正负号不一致"
                }
            },
            {
                "id": "E004",
                "type": "勾稽不平",
                "injection": "A类期末份额1,815,683,095.48份（原文为1,715,683,095.48）",
                "expected_detection": {
                    "issue_type": "数值计算错误",
                    "risk_level": "error",
                    "location": "§6 开放式基金份额变动",
                    "evidence": "期末份额1,815,683,095.48 ≠ 期初1,777,704,019.33 + 申购34,439,406.32 - 赎回96,460,330.17 = 1,715,683,095.48，差异100,000,000.00份"
                }
            },
            {
                "id": "E010",
                "type": "语义矛盾",
                "injection": "基金类型描述为'股票型基金'（原文为'混合型基金'）",
                "expected_detection": {
                    "issue_type": "语义矛盾",
                    "risk_level": "error",
                    "location": "§2 基金产品概况-风险收益特征",
                    "evidence": "风险收益特征中称'本基金为股票型基金'，但§2基金产品概况中基金简称为'华安策略优选混合'，且投资组合显示股票占比88.93%而非95%以上，与股票型基金定义不符"
                }
            }
        ]
    }

    with open(SPIKE_DIR / "spike3_reference_answer.json", "w", encoding="utf-8") as f:
        json.dump(reference_answer, f, ensure_ascii=False, indent=2)

    print("端到端审核场景已构建:")
    print(f"  - 注入错误数: 3个")
    print(f"  - Prompt 长度: {len(verification_prompt)} 字符")
    print(f"  - 输入文本长度: {len(modified_text[:6000])} 字符")
    print(f"\n注入的错误:")
    for err in reference_answer["injected_errors"]:
        print(f"  [{err['id']}] {err['type']}: {err['injection']}")
    print(f"\n文件已保存到 spike/ 目录")


if __name__ == "__main__":
    build_verification_scenario()
