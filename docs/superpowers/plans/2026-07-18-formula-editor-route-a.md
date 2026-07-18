# 钩稽公式编辑器路线 A（Web 化）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 tkinter《勾稽公式编辑器V2》的核心体验（实时验证+错误定位、key 浏览/插入、真实数据试算、批量校验）Web 化，消灭第三份公式引擎拷贝。

**Architecture:** 后端新增 `formula_editor.py` 路由，只做两个新端点：batch-validate（复用 G3 `validate_recon_formula`）与 dry-run（`PostgresDataLoader.load_store` + `FormulaEvaluator.evaluate_formula`，引擎零改动）；单条校验前端直接复用既有 `POST /api/recon-rules/validate`。前端新建独立页面 `FormulaEditorView.vue`（三栏：key 树 / 编辑器 / 试算与批量校验），注册路由与导航。

**Tech Stack:** FastAPI / SQLAlchemy / fund_extractor.reconciliation / Vue 3 + TS / vue-tsc / vitest。

**已确认接口（实施时直接使用，勿再发明）:**
- 单条校验：`POST /api/recon-rules/validate` `{formula, rule_no, sheet}` → `{valid, error, warnings}`（`reconciliation_rules_excel.py:154`）
- key 树数据：`GET /api/reports/{report_id}/ufa-fields` → `{report_id, run_id, fields: [{category, ufa_address, label, raw_value, numeric_value, ...}]}`（`reconciliation.py:268`）
- 报告列表：复用现有 `frontend/src/api/report.ts` 的列表接口
- 试算引擎：`FormulaEvaluator().evaluate_formula(formula, store)` → `ReconciliationResult(status, left_value, right_value, diff_value, missing_fields, message)`，**解析失败不抛异常**，返回 `status="formula_parse_failed"`（`evaluator.py:33-53`）
- 数据加载：`PostgresDataLoader(db).load_store(run_id)` → UFAStore（`pg_data_loader.py:26,48`）
- 最新提取运行：`account_service.latest_extract_run(db, report_id)`（`account_service.py:60-66`）
- 前端导航：`frontend/src/stores/app.ts:24-34` `navItems`；路由：`frontend/src/router/index.ts`
- 前端 API 模块模板：`frontend/src/api/accountData.ts`；页面模板：`RulesView.vue` 的搜索/分页/弹窗模式
- 后端测试模板：`backend/tests/test_accounting_recon.py`（seed report/fund/run/field 的完整模式）

## Global Constraints

- 所有路径相对于仓库根 `/Users/amonmiao/Downloads/年报核对程序/数字员工/`；后端命令在 `backend/` 下执行，前端在 `frontend/`。
- 公式解析/求值**只允许**经 `fund_extractor.reconciliation`（FormulaParser/FormulaEvaluator）——本计划的全部意义就是不再出现第四份引擎；前端不得自行实现任何公式解析逻辑。
- 新端点挂认证：batch-validate 用 `get_current_user`，dry-run 用 `require_role("admin", "rule_admin", "reviewer")`（与既有 dry-run 端点 `rules.py:311` 对齐）。
- 全量回归基线：后端存在预存失败（28 failed + 15 errors + `test_channel_u_e2e.py` 收集错误，PG/环境相关）；前端 `npm run build` 已干净。**不得新增失败**。
- 测试命令：后端 `cd backend && python -m pytest tests/<file> -v`；前端 `cd frontend && npx vue-tsc --noEmit` + `npx vitest run <file>`。
- 提交信息遵循仓库 git log 风格（如 `feat(formula-editor): ...`），每个 Task 结束至少一次提交。

---

### Task 1: 后端 — 公式编辑器 API（batch-validate + dry-run）

**Files:**
- Create: `backend/app/routers/formula_editor.py`
- Modify: `backend/app/main.py`（注册路由，参照既有 `account_data`/`account_extraction_rules` 注册处）
- Test: `backend/tests/test_formula_editor_api.py`

**Interfaces:**
- Consumes: `validate_recon_formula`（`app.services.ufa.rule_change:32`）；`PostgresDataLoader`；`FormulaEvaluator`；`account_service.latest_extract_run`；conftest `client`/`db` fixtures
- Produces: `POST /api/formula-editor/batch-validate`、`POST /api/formula-editor/dry-run`（Task 2 前端消费）

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/test_formula_editor_api.py`：

```python
"""公式编辑器 API 测试（路线 A）。"""
import uuid
from datetime import date
from decimal import Decimal

from app.models.models import Fund, Report, UFAExtractionRun, UFAFieldValue


def _seed_report_with_fields(db):
    fund = Fund(code="010001", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2024, 12, 31),
        version="初稿", file_url="/uploads/t.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code=fund.code,
        report_type="年报", period="2024", source_file="t.docx", status="success",
    )
    db.add(run)
    db.flush()
    for addr, val in (("资产总计_本期", "100.00"), ("负债合计_本期", "40.00"), ("所有者权益_本期", "60.00")):
        db.add(UFAFieldValue(
            run_id=run.id, report_id=report.id, category="财务数据",
            ufa_address=addr, label=addr, raw_value=val, numeric_value=Decimal(val),
        ))
    db.commit()
    return report


class TestBatchValidate:
    def test_mixed_results(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={
            "items": [
                {"rule_no": "G-1", "sheet": "当期勾稽", "formula": "[A] == [B]"},
                {"rule_no": "G-2", "sheet": "当期勾稽", "formula": "[A] == "},
            ]
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 2 and body["invalid_count"] == 1
        assert body["results"][0]["valid"] is True
        assert body["results"][1]["valid"] is False and body["results"][1]["error"]

    def test_empty_items(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={"items": []})
        assert resp.status_code == 200 and resp.json()["total"] == 0


class TestDryRun:
    def test_dry_run_match(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "[资产总计_本期] == [负债合计_本期] + [所有者权益_本期]",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "pass"
        assert float(body["left_value"]) == 100.0
        assert float(body["right_value"]) == 100.0

    def test_dry_run_mismatch(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "[资产总计_本期] == [负债合计_本期]",
        })
        assert resp.status_code == 200 and resp.json()["status"] == "failed"

    def test_dry_run_report_not_found(self, client, db):
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(uuid.uuid4()), "formula": "[A] == [B]",
        })
        assert resp.status_code == 404

    def test_dry_run_no_extract_run_409(self, client, db):
        fund = Fund(code="010002", name="无运行基金", type="股票型")
        db.add(fund)
        db.flush()
        report = Report(
            fund_id=fund.id, report_type="annual", period_end=date(2024, 12, 31),
            version="初稿", file_url="/uploads/x.docx", status="待审核",
        )
        db.add(report)
        db.commit()
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id), "formula": "[A] == [B]",
        })
        assert resp.status_code == 409

    def test_dry_run_parse_error_returns_status(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id), "formula": "[资产总计_本期] == ",
        })
        assert resp.status_code == 200
        assert resp.json()["status"] == "formula_parse_failed"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_formula_editor_api.py -v`
Expected: FAIL（404，路由不存在）

- [ ] **Step 3: 实现路由**

创建 `backend/app/routers/formula_editor.py`：

```python
"""公式编辑器 API（模块迁移方案 V2 §2.3 路线 A）。

- POST /api/formula-editor/batch-validate  批量公式校验（复用 G3 validate_recon_formula）
- POST /api/formula-editor/dry-run         即时公式对真实报告提取数据试算
单条实时校验前端直接调既有 POST /api/recon-rules/validate，本路由不重复实现。
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, User
from ..services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
from ..services.ufa.rule_change import validate_recon_formula

ensure_fund_extractor_path()

from fund_extractor.reconciliation.evaluator import FormulaEvaluator  # noqa: E402

router = APIRouter()


class BatchValidateItem(BaseModel):
    formula: str
    rule_no: str = ""
    sheet: str = ""


class BatchValidateRequest(BaseModel):
    items: list[BatchValidateItem]


@router.post("/batch-validate")
def batch_validate(
    payload: BatchValidateRequest,
    current_user: User = Depends(get_current_user),
):
    """批量校验公式：逐条走与保存钩子同一判定（语法 invalid、语义 warnings）。"""
    results = []
    invalid_count = 0
    for idx, item in enumerate(payload.items):
        check = validate_recon_formula(item.formula, rule_no=item.rule_no, rule_sheet=item.sheet)
        if not check["valid"]:
            invalid_count += 1
        results.append({"index": idx, "rule_no": item.rule_no, **check})
    return {"total": len(results), "invalid_count": invalid_count, "results": results}


class DryRunRequest(BaseModel):
    report_id: str
    formula: str
    sheet: str = ""


def _jsonable(value):
    return float(value) if isinstance(value, Decimal) else value


@router.post("/dry-run")
def dry_run(
    payload: DryRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer")),
):
    """对指定报告的最新提取运行试算单条公式（不写任何结果，只读）。"""
    from ..services.ufa.account_service import latest_extract_run
    from ..services.ufa.pg_data_loader import PostgresDataLoader

    report = db.query(Report).filter(Report.id == payload.report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        raise HTTPException(status_code=409, detail={"code": "NO_EXTRACT_RUN", "message": "报告尚无提取运行，无法试算"})

    store = PostgresDataLoader(db).load_store(str(extract_run.id))
    result = FormulaEvaluator().evaluate_formula(payload.formula, store)
    return {
        "report_id": str(report.id),
        "run_id": str(extract_run.id),
        "formula": payload.formula,
        "status": result.status,
        "left_value": _jsonable(result.left_value),
        "right_value": _jsonable(result.right_value),
        "diff_value": _jsonable(result.diff_value),
        "missing_fields": result.missing_fields,
        "message": result.message,
    }
```

在 `backend/app/main.py` 注册（找到 `account_data`/`account_extraction_rules` 的 include 处，紧随其后）：

```python
from .routers import formula_editor
...
app.include_router(formula_editor.router, prefix="/api/formula-editor", tags=["公式编辑器"])
```

- [ ] **Step 4: 运行测试确认通过 + 回归**

Run: `cd backend && python -m pytest tests/test_formula_editor_api.py -v && python -m pytest tests/test_recon_rules_validate_api.py tests/test_accounting_recon.py -q`
Expected: 全 PASS，无新增失败

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/routers/formula_editor.py backend/app/main.py backend/tests/test_formula_editor_api.py
git commit -m "feat(formula-editor): 公式编辑器 API（批量校验 + 真实数据试算）"
```

---

### Task 2: 前端 — 公式编辑器独立页面

**Files:**
- Create: `frontend/src/api/formulaEditor.ts`
- Create: `frontend/src/views/FormulaEditorView.vue`
- Modify: `frontend/src/router/index.ts`（新增 `/formula-editor` 路由）
- Modify: `frontend/src/stores/app.ts:24-34`（navItems 增加菜单项）
- Test: `frontend/src/views/__tests__/formulaEditor.spec.ts`

**Interfaces:**
- Consumes: Task 1 两个端点；既有 `POST /api/recon-rules/validate`；`GET /api/reports/{id}/ufa-fields`；`frontend/src/api/report.ts` 的报告列表接口；`api/client.ts` 的 axios 实例
- Produces: `/formula-editor` 页面

- [ ] **Step 1: API 模块**

创建 `frontend/src/api/formulaEditor.ts`（结构镜像 `accountData.ts`）：

```typescript
import client from './client'

export interface ValidateResult {
  valid: boolean
  error: string | null
  warnings: Array<Record<string, unknown>>
}

export interface BatchValidateItemResult extends ValidateResult {
  index: number
  rule_no: string
}

export interface BatchValidateResponse {
  total: number
  invalid_count: number
  results: BatchValidateItemResult[]
}

export interface DryRunResponse {
  report_id: string
  run_id: string
  formula: string
  status: string
  left_value: number | string | null
  right_value: number | string | null
  diff_value: number | string | null
  missing_fields: string[]
  message: string
}

export interface UfaField {
  category: string
  ufa_address: string
  label: string
  raw_value: string
  numeric_value: number | null
}

export async function validateFormula(formula: string, sheet = ''): Promise<ValidateResult> {
  const res = await client.post('/api/recon-rules/validate', { formula, sheet })
  return res.data
}

export async function batchValidate(
  items: Array<{ formula: string; rule_no?: string; sheet?: string }>,
): Promise<BatchValidateResponse> {
  const res = await client.post('/api/formula-editor/batch-validate', { items })
  return res.data
}

export async function dryRunFormula(reportId: string, formula: string, sheet = ''): Promise<DryRunResponse> {
  const res = await client.post('/api/formula-editor/dry-run', { report_id: reportId, formula, sheet })
  return res.data
}

export async function listUfaFields(reportId: string): Promise<UfaField[]> {
  const res = await client.get(`/api/reports/${reportId}/ufa-fields`)
  return res.data.fields
}
```

- [ ] **Step 2: 页面组件**

创建 `frontend/src/views/FormulaEditorView.vue`，三栏布局（样式复用 `RulesView.vue`/`ReportsView.vue` 的 class 体系，如 `.data-table`、`.modal`、按钮 class；配色跟随 `styles/base.css` 变量）：

**结构要求（实现细节可调整，下列交互为验收标准）：**

1. **左栏 key 树**：
   - 顶部报告选择器（下拉，数据来自报告列表接口，显示 `基金代码 + 报告类型 + period_end`）
   - 选中报告后调 `listUfaFields`，按 `category` 分组为可折叠树；每个叶子显示 `ufa_address`（鼠标悬停 title 显示 `raw_value`）
   - 顶部搜索框过滤 `ufa_address`（大小写不敏感子串）
   - 双击叶子把 `[ufa_address]` 插入中栏 textarea 光标处（用 `ref` 拿 textarea，`setRangeText` + 保持光标）
2. **中栏编辑器**：
   - 多行 textarea（等宽字体）
   - 输入防抖 400ms 调 `validateFormula`（取光标所在行或整体单行公式——P0 按整体单条公式处理，多行批量校验走右栏）
   - 校验结果区：`valid` 绿色 ✓ / `error` 红色显示完整错误文本 / `warnings` 黄色列表
3. **右栏上：试算面板**：
   - 「试算」按钮（禁用条件：未选报告或公式为空）→ `dryRunFormula`
   - 结果显示：`status`（pass 绿 / failed 红 / formula_parse_failed 橙；其余如 field_missing 灰）、`left_value`、`right_value`、`diff_value`、`missing_fields` 列表、`message`
   - 409（无提取运行）toast 提示后端返回的 message；404 同
4. **右栏下：批量校验**：
   - 多行文本区（每行一条公式）+「批量校验」按钮 → `batchValidate`（空行跳过，`sheet` 取当前输入框旁的下拉：当期勾稽/跨期勾稽/审计报告勾稽/账务数据勾稽）
   - 结果表格：行号、公式（截断 40 字）、valid 标识、error；顶部汇总 `共 N 条，M 条未通过`
   - 「导出结果 CSV」按钮：把结果表格下载为 CSV（前端 Blob 生成，列：index,formula,valid,error）
   - 页面底部放一行链接文字：「公式批量导入/导出规则库请前往 规则引擎 → 钩稽公式」（router-link 到 `/rules`）
5. **错误处理**：所有 API 调用 try/catch，失败 toast（机制与 `ReportsView.vue` 相同，如 `toast?.error(...)`）

- [ ] **Step 3: 路由与菜单**

`frontend/src/router/index.ts` 在 `/rules` 路由后新增：

```typescript
{
  path: '/formula-editor',
  name: 'FormulaEditor',
  component: () => import('@/views/FormulaEditorView.vue'),
},
```

`frontend/src/stores/app.ts` navItems 在 Rules 项后新增：

```typescript
{ name: 'FormulaEditor', path: '/formula-editor', title: '公式编辑器', icon: '🧮' },
```

- [ ] **Step 4: 组件测试**

创建 `frontend/src/views/__tests__/formulaEditor.spec.ts`（参照既有 `RulesView.spec.ts` 的挂载/mock 模式）：

- mock `@/api/formulaEditor` 与报告列表接口
- 用例 1：选择报告后调用 `listUfaFields` 并渲染 key 树分组
- 用例 2：输入公式触发防抖校验，`valid=false` 时显示错误文本
- 用例 3：点击试算按钮调用 `dryRunFormula` 并显示 status
- 用例 4：批量校验结果显示汇总计数

Run: `cd frontend && npx vitest run src/views/__tests__/formulaEditor.spec.ts`
Expected: 4/4 PASS

- [ ] **Step 5: 全量验证 + 回归**

Run: `cd frontend && npx vue-tsc --noEmit && npx vitest run`
Expected: 类型检查干净；vitest 全绿（含既有用例无新增失败）

- [ ] **Step 6: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add frontend/src/api/formulaEditor.ts frontend/src/views/FormulaEditorView.vue frontend/src/router/index.ts frontend/src/stores/app.ts frontend/src/views/__tests__/formulaEditor.spec.ts
git commit -m "feat(formula-editor): 公式编辑器独立页面（key 树/实时校验/试算/批量校验）"
```

---

## 依赖顺序

```
Task 1（后端 API）→ Task 2（前端页面）
```

## 验收对照（V2 §2.3 路线 A + 用户决策）

- 实时验证+错误定位 → Task 2 中栏（G3 validate API）
- key 浏览/插入 → Task 2 左栏（ufa-fields 接口）
- 真实数据试算 → Task 1 dry-run + Task 2 右栏
- 批量校验/导入导出 → Task 1 batch-validate + Task 2 右栏下（规则库 xlsx 导入导出复用 RulesView 既有通道，页面给跳转链接）
- 引擎唯一：全部经 fund_extractor.reconciliation，前端零解析逻辑
