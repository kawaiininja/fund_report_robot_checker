# P5 并行运行比对手册

## 环境准备
1. PG 在跑（:5432），后端在跑：`cd backend && uvicorn app.main:app --port 8000`
2. 凭据走环境变量：`PARITY_BASE_URL`（默认 http://127.0.0.1:8000）、`PARITY_USER`、`PARITY_PASSWORD`
3. 源项目只读引用：`/Users/amonmiao/Downloads/年报核对程序/年报核对程序/`

## 规则三方一致性（比对前提）
源 `配置表/` xlsx ↔ 权威 `docs/rule_engine/` xlsx ↔ DB 必须一致：
- 每批比对前：`PYTHONPATH=. python scripts/check_rules_drift.py`（退出码非零即停止比对，先消漂移）
- 首跑时另跑一次 `--xlsx-dir "<源项目>/配置表"` 确认源规则与 DB 一致；之后每周一人工复核一次
- 源配置表 ↔ 权威 xlsx 的人工核对：首跑逐文件比对 sheet 与行数，差异记录入比对日志

## 每批 SOP（2 周并行期，2026-07-19 → 2026-08-02）
1. 源侧：`python scripts/parity/source_harness.py --annual <年报.docx> [--audit <审计.docx>] --year <年> --fund-code <代码> --out ../docs/migration/parity/source_golden_<批次>.json`
2. 目标侧：`python scripts/parity/target_harness.py --annual <年报.docx> [--audit <审计.docx>] --period-end <YYYY-MM-DD> --fund-code <代码> --fund-name <名称> --out ../docs/migration/parity/target_result_<批次>.json`
3. 比对：`python scripts/parity/compare_parity.py <源.json> <目标.json> --out ../docs/migration/parity/比对报告_<批次>.md --log ../docs/migration/parity/比对日志.md --label <批次>`
4. verdict=不一致 → 按 §5.3 回退触发条件上报，停止本批；待确认 → 人工标注后归档
5. 提交当批产物

## 期满结论（2026-08-02 后）
汇总 比对日志.md：全部批次 verdict 均为「一致」或「待确认（已人工闭环）」→ 源项目可退役；
任一批出现无法复现/无法解释的差异 → 触发 §5.3 回退，源项目继续服役。

## 提取命名归一（compare_parity）
比对器对提取孤儿做 E1–E4 别名配对后再计孤儿，避免同义键噪声：
- E1：`3.1 …_指标_期间（份额X）` ↔ `3.1 …_（份额X）_指标_期间`
- E2：去掉「基金合同生效日」后嵌入的日期
- E3：附注号忽略 `审计报告_` 前缀（含源侧冗余无前缀键的吸收）
- E4：`3.2.1 …基准（份额X）_` ↔ `3.2.1 …基准_（份额X）_`

## 失败排查
- harness 报错带阶段名：[login]/[upload]/[extract]/[audit]/[export-*]——按阶段查应用日志
- 源侧 sdata 缺键：读源 `_get_session`（app_web_v4.py:127-161）确认默认值
