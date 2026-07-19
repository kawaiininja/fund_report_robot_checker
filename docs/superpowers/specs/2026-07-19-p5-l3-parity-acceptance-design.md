# P5 — L3 黄金基准总比对 + 并行运行验收 设计

**日期**：2026-07-19
**依据**：`../模块迁移方案V2.md` §5.1 L3、§5.2 验收 checklist、§5.3 回退机制；P0 矩阵 G1-G6 已全部完成
**状态**：设计已确认（用户逐节批准）

## 1. 目标与范围

交付 P5：用真实文件对源 V4 与目标项目做 L3 黄金基准总比对，产出比对报告与可复跑的并行运行 harness，并完成 §5.2 验收 checklist 的三项残留。

**已确认的范围决定：**

- 比对批次：**1 套真实文件**（华安稳健回报 2025：`《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx` + `华安_F000072-02_华安稳健回报_年审报告_20251231.docx`，均在 `/Users/amonmiao/Downloads/年报核对程序/`）。V2 原定的 3 份年报以现有 1 套先行，报告中注明。
- **无账务文件**：账务链路不进本次比对，由 G2 已交付的 L3 golden（`test_account_extraction_golden.py`，源实跑冻结）兑底，报告注明。
- 源侧执行：**harness 直调源函数**（G2 golden 已验证此法），不启动源 Flask 应用，源项目零改动。
- 目标侧执行：**完整 HTTP + PG**，走生产路径（上传→提取→勾稽→导出）。
- 并行运行 ≥2 周：交付 **harness + 运行手册**；2 周观察期是日历活动，由用户按手册执行，本会话交付工具与首批证据。
- §5.2 三项残留全部纳入：L1 门禁 100% 验证、漂移校验真库首跑、路线 B 处置决定。

## 2. 架构与组件

```
backend/scripts/parity/
├── source_harness.py      # 源侧：直调 app_web_v4.py，华安文件 → source_golden.json
├── target_harness.py      # 目标侧：HTTP 驱动活体 PG 应用 → target_result.json
├── compare_parity.py      # 字段级 diff → 比对报告 markdown + 追加比对日志
└── README.md              # 运行手册（并行期每批复跑流程）
```

### source_harness.py

sys.path 指向源项目（只读 import，源零改动），构造源函数所需的 `sdata` 会话字典（规则取自源 `配置表/*.xlsx`），依次执行：

1. 年报提取：`extract_one`（app_web_v4.py:1316）+ compress 路径
2. 审计提取：`extract_audit_one`（:999）→ `selective_audit_one`（:1017）→ compress 审计分支
3. 全量勾稽：`run_full_check_v2(sdata, report_year)`（:2332）

导出 JSON 契约（与目标侧同构）：

```json
{
  "extraction": {"<key>": {"raw": "str", "value": "number|null"}},
  "recon": [{"scope": "str", "rule_no": "str", "formula": "str", "result": "str", "diff_value": "number|null"}]
}
```

### target_harness.py

`requests` 打活体应用（base URL + admin 凭据走环境变量，不落库不入 git）：

1. 建基金/报告（华安稳健回报，period 2025）
2. 上传年报 docx 跑提取流水线
3. 上传审计 docx（G1 端点 `/api/reports/{id}/audit-files`）
4. 触发勾稽（current / cross / audit 三 scope）
5. 导出 UFA 字段与核对结果，规整为与源侧同构 JSON

### compare_parity.py

读两个 JSON，产出三层报告：

1. **提取字段 diff**：数值必须完全一致；文本/命名差异逐条列入「待人工确认」区
2. **勾稽结果 diff**：按 scope + rule_no 对齐——结论一致 + 差异值一致
3. **汇总结论**：一致 / 待确认项 / 不一致项

同时将本次摘要追加到 `docs/migration/parity/比对日志.md`（2 周并行期累积证据）。

### 产物归档

首批产物入 git 作 L3 证据：`docs/migration/parity/` 下源 JSON、目标 JSON、比对报告（命名含 `_华安2025_v1`）。

## 3. 比对语义与规则等价前提

**规则等价前提（比对有效性的地基）**：源用 `配置表/*.xlsx`，目标用 DB。执行顺序上**先跑漂移校验真库首跑**（权威 xlsx↔DB 全绿）再跑比对；漂移非零则先消漂移。手册写明三方一致性要求：源 `配置表/` xlsx ↔ 权威 xlsx（`docs/rule_engine/`）↔ DB——其中源配置表↔权威 xlsx 的一致由手册规定的人工核对步骤确认（首跑时逐文件 diff 一次，后续每周随漂移校验复核）。

**数值一致性**：两侧同一 key 的数值经同一 `parse_numeric` 语义后精确相等（浮点容差 1e-9）。文本/命名类 key 允许差异，但每条进「待人工确认」区，人工标注确认后闭环。

**勾稽一致性**：按 `scope + rule_no` 对齐；结论（通过/差异/不适用）必须一致，差异值数值相等。单侧独有规则行列出并人工确认。

**不做的事（YAGNI）**：不比对 UI 行为、操作日志、性能；账务链路不进比对（G2 golden 兑底）。

## 4. 三项验收残留落地

| 项 | 落地方式 |
|----|----------|
| L1 门禁 100% | 跑 `test_formula_compat.py` 确认全绿（基线 164 条失败应已清零）；红则先修，它是 §5.2 硬门槛。结果记入验收报告 |
| 漂移校验真库首跑 | PG 起库后跑 `scripts/check_rules_drift.py`，报告归档 `docs/migration/parity/`；CI 接入不做（无 CI 基础设施），手册约定每周人工跑 + 退出码非零即停比对 |
| 路线 B 处置 | 写 `docs/migration/路线B废弃决定.md`：P3 未实施，路线 A 已上线（f44446d），过渡工具无存在价值；同步更新 P0 矩阵第 48 行注记 |

## 5. 运行手册内容（backend/scripts/parity/README.md）

1. 环境准备：PG 起库、源项目路径、凭据环境变量
2. 三步跑法：source → target → compare
3. 并行期每批 SOP：新文件到位 → 双边跑 → 追加日志 → 异常按 §5.3 回退触发条件上报
4. 期满结论模板：2 周后汇总日志出源项目退役结论

## 6. 错误处理

- harness 任一阶段失败即非零退出并打印阶段名（extract / audit / recon / export）
- 目标侧 HTTP 4xx/5xx 直接抛响应体
- 比对器对单侧独有 key 单列分区，不静默丢弃

## 7. 测试策略

- harness 是运营工具，不进 pytest 套件（依赖活体 PG + 源环境）
- `compare_parity.py` 的 diff 逻辑是纯函数，配 `backend/tests/test_compare_parity.py` 单测：完全一致 / 数值差异 / 文本差异 / 孤儿 key 四种形态
- 首批华安报告即 L3 验收证据；评审通过后 §5.2 全部勾完（除 2 周观察期本身）

## 8. 实施顺序

1. L1 门禁验证（门槛先行）
2. compare_parity + 单测（比对器先行，harness 输出契约由它定义）
3. source_harness
4. target_harness
5. 漂移首跑
6. 首批华安端到端 + 报告
7. 手册 + 路线 B 决定 + 验收归档

## 9. 环境前提

- PG 可用（目标侧 HTTP + PG 决定的前提；漂移真库首跑同此前提）
- 源项目可被 Python import（python-docx / openpyxl 等依赖与目标环境兼容，G2 golden 已验证）
- 源文件只读：`/Users/amonmiao/Downloads/年报核对程序/年报核对程序/app_web_v4.py` 一行不动
