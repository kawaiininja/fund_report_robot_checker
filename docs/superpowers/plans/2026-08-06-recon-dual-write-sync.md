# 钩稽规则 UI↔DB 双写同步 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 前端对当期/跨期勾稽公式的增删改/导入，在同一事务内同步镜像到权威源 `recon_audit_detail`，杜绝 UI 表与运行时规则漂移。

**Architecture:** 在 `db_sheet_crud` 四个写函数上加 `commit` 参数（默认不变），钩稽路由传 `commit=False`，调用新增的 `recon_rule_sync` 模块（只 flush 不 commit）镜像权威源，端点末尾统一 commit 后再热重载。另加一致性护栏（service 函数 + 脚本）与 DB 唯一约束加固。

**Tech Stack:** FastAPI + SQLAlchemy + PostgreSQL（测试用 SQLite 内存库）+ pytest。

**Spec:** `docs/superpowers/specs/2026-08-06-recon-dual-write-sync-design.md`（数据事实与决策以此为准）

**Adversarial review (2026-08-06):** R1 事实核对 + R2 计划可执行性；阻断项已回写本计划（alembic head、import `record_ids` 须 flush 后读取、`result.update(_finalize_change)`、真实回归用例、白名单测试须种数）。

**Implementation status (2026-08-06):** Task 1–7 已落地。迁移 `70ee48107e18`（`down_revision=50af2d57a908`）已应用到本地 DB；相关单测 43 passed；真实 DB 一致性脚本通过。全量 pytest 中 `test_reports_router_line_count_reduced` 为既有无关失败（`reports.py` 823 行阈值）。

## Global Constraints

- 所有 pytest 均在 `backend/` 目录下运行：`cd backend && python -m pytest tests/<file> -v`
- 镜像范围仅限 `"当期勾稽"` / `"跨期勾稽"` 两张 sheet；审计报告勾稽/账务数据勾稽行为不得改变
- `db_sheet_crud` 被 fund_info / extraction_rules 等路由共用，`commit` 参数必须默认 `True` 保持其它路由零影响
- `recon_rule_sync` 所有函数只 `flush` 不 `commit`，事务边界归路由
- 同步失败必须整体回滚，不允许半提交状态
- 已应用的 Alembic 迁移文件禁止修改；唯一约束走新迁移
- 测试公式用 `"[A] = [B]"`（已验证可通过 `validate_recon_formula` 语法解析）
- 当前 alembic head：`50af2d57a908`（2026-08-06 对抗审查核实；禁止再用过时的 `d4e5f6a7b8c9`）

---

### Task 1: `db_sheet_crud` 增加 `commit` 参数

**Files:**
- Modify: `backend/app/core/db_sheet_crud.py`（`add_row` / `update_row` / `delete_row` / `import_rows_from_upload` 四个函数）
- Test: `backend/tests/test_db_sheet_crud_commit.py`（新建）

**Interfaces:**
- Produces（后续任务依赖的签名）:
  - `add_row(db, config, data, *, commit: bool = True) -> dict`
  - `update_row(db, config, record_id, data, *, commit: bool = True) -> dict`
  - `delete_row(db, config, record_id, *, commit: bool = True) -> dict`
  - `import_rows_from_upload(db, config, file_content, filename="", *, commit: bool = True) -> dict`，返回 dict 新增 `"record_ids": list[str]`

- [x] **Step 1: 写失败测试**

新建 `backend/tests/test_db_sheet_crud_commit.py`：

```python
"""db_sheet_crud commit 参数测试：commit=False 时不提交，commit=True 行为不变。"""
from app.core.db_sheet_crud import SheetConfig, add_row, delete_row
from app.models.models import ReconCrossRule

_CONFIG = SheetConfig(
    model=ReconCrossRule,
    column_map={"rule_no": "序号", "formula": "勾稽公式"},
)


def test_add_row_commit_false_does_not_commit(db):
    result = add_row(db, _CONFIG, {"序号": "T-1", "勾稽公式": "[A] = [B]"}, commit=False)
    assert result["success"]
    # 同一会话 flush 后可见
    assert db.query(ReconCrossRule).filter_by(rule_no="T-1").count() == 1
    # 回滚后应消失（证明未 commit）
    db.rollback()
    assert db.query(ReconCrossRule).filter_by(rule_no="T-1").count() == 0


def test_add_row_commit_default_true(db):
    result = add_row(db, _CONFIG, {"序号": "T-2", "勾稽公式": "[A] = [B]"})
    assert result["success"]
    db.rollback()  # 已 commit，rollback 无效
    assert db.query(ReconCrossRule).filter_by(rule_no="T-2").count() == 1


def test_delete_row_commit_false(db):
    result = add_row(db, _CONFIG, {"序号": "T-3", "勾稽公式": "[A] = [B]"})
    out = delete_row(db, _CONFIG, result["id"], commit=False)
    assert out["success"]
    assert db.query(ReconCrossRule).filter_by(rule_no="T-3").count() == 0
    db.rollback()  # 删除未提交，回滚后恢复
    assert db.query(ReconCrossRule).filter_by(rule_no="T-3").count() == 1
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_db_sheet_crud_commit.py -v`
Expected: FAIL — `TypeError: add_row() got an unexpected keyword argument 'commit'`

- [x] **Step 3: 实现 commit 参数**

`backend/app/core/db_sheet_crud.py` 四处修改：

`add_row`（当前 215-222 行）：

```python
def add_row(db: Session, config: SheetConfig, data: dict[str, str], *,
            commit: bool = True) -> dict[str, Any]:
    """Insert a new row into the DB table. commit=False 时只 flush，事务由调用方控制。"""
    model_data = _dict_to_model_data(data, config)
    record = config.model(**model_data)
    db.add(record)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(record)
    return {"success": True, "id": str(record.id)}
```

`update_row`：签名加 `*, commit: bool = True`；函数尾部的 `db.commit()` 改为：

```python
    if commit:
        db.commit()
    else:
        db.flush()
    return {"success": True, "id": str(record.id)}
```

`delete_row`：同样改尾部：

```python
    db.delete(record)
    if commit:
        db.commit()
    else:
        db.flush()
    return {"success": True, "id": str(record.id)}
```

`import_rows_from_upload`：签名加 `*, commit: bool = True`；循环内收集记录，尾部改为：

```python
    created: list[Any] = []  # ORM 实例；勿在 add 时读 id
    # ... 循环内 db.add(record) 之后追加 created.append(record) ...

    if commit:
        db.commit()
    else:
        db.flush()
    # Column default=uuid.uuid4 是 flush 时 CallableColumnDefault，
    # 构造/add 时 id 仍为 None（对抗审查实测）；必须在 commit/flush 之后取 id。
    return {
        "imported": imported,
        "skipped": skipped,
        "record_ids": [str(r.id) for r in created],
        "message": f"导入 {imported} 条" + (f"，跳过 {skipped} 条" if skipped else ""),
    }
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_db_sheet_crud_commit.py -v`
Expected: 3 passed

- [x] **Step 5: 回归——真正走 `db_sheet_crud` 的路由不破**

Run: `cd backend && python -m pytest tests/test_recon_rules_validate_api.py -v`
Expected: 全部通过（默认 `commit=True`；钩稽 CRUD 仍能写独立表并 notify）

（勿用 `test_schema_and_cleanup` / `test_text_audit_config_api` 冒充回归——二者不调用 `db_sheet_crud`。）

- [x] **Step 6: Commit**

```bash
git add backend/app/core/db_sheet_crud.py backend/tests/test_db_sheet_crud_commit.py
git commit -m "feat(db_sheet_crud): add/update/delete/import 增加 commit 参数（默认 True 不变）

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 2: `recon_rule_sync` 镜像同步模块

**Files:**
- Create: `backend/app/services/ufa/recon_rule_sync.py`
- Test: `backend/tests/test_recon_rule_sync.py`（新建）

**Interfaces:**
- Consumes: `ReconAuditDetail`（`app.models.models`）
- Produces（Task 3/4 路由依赖）:
  - `MIRRORED_SHEETS: tuple = ("当期勾稽", "跨期勾稽")`
  - `MIRROR_META_FIELDS: tuple = ("applicable_fund_types", "excluded_fund_types", "applicable_report_types")`
  - `is_mirrored_sheet(sheet: str) -> bool`
  - `meta_from_record(record) -> dict`（从独立表 ORM 记录提取 3 个 JSONB 字段）
  - `sync_add(db, sheet, *, rule_no: str, formula: str, meta: dict) -> list[str]`，rule_no 空/重复抛 `ValueError`
  - `sync_update(db, sheet, *, old_rule_no: str, new_rule_no: str, formula: str, meta: dict) -> list[str]`，新号冲突抛 `ValueError`；无镜像补建、standardized≠raw 覆盖均返回 warning
  - `sync_delete(db, sheet, *, rule_no: str) -> list[str]`，无镜像仅日志不报错

- [x] **Step 1: 写失败测试**

新建 `backend/tests/test_recon_rule_sync.py`：

```python
"""recon_audit_detail 权威源镜像同步测试。"""
import pytest

from app.models.models import ReconAuditDetail
from app.services.ufa.recon_rule_sync import (
    is_mirrored_sheet, sync_add, sync_update, sync_delete,
)

SHEET = "跨期勾稽"


def _detail(db, rule_no):
    return db.query(ReconAuditDetail).filter_by(rule_sheet=SHEET, rule_no=rule_no).first()


class TestSyncAdd:
    def test_add_creates_mirror(self, db):
        warnings = sync_add(db, SHEET, rule_no="S-1", formula="[A] = [B]",
                            meta={"applicable_report_types": ["年报"]})
        assert warnings == []
        m = _detail(db, "S-1")
        assert m is not None
        assert m.standardized_formula == "[A] = [B]"
        assert m.raw_formula == "[A] = [B]"
        assert m.applicable_report_types == ["年报"]

    def test_add_empty_rule_no_raises(self, db):
        with pytest.raises(ValueError, match="序号为空"):
            sync_add(db, SHEET, rule_no="  ", formula="[A] = [B]", meta={})

    def test_add_duplicate_rule_no_raises(self, db):
        sync_add(db, SHEET, rule_no="S-2", formula="[A] = [B]", meta={})
        with pytest.raises(ValueError, match="已存在"):
            sync_add(db, SHEET, rule_no="S-2", formula="[C] = [D]", meta={})


class TestSyncUpdate:
    def test_update_rewrites_formula(self, db):
        sync_add(db, SHEET, rule_no="U-1", formula="[A] = [B]", meta={})
        warnings = sync_update(db, SHEET, old_rule_no="U-1", new_rule_no="U-1",
                               formula="[C] = [D]", meta={})
        assert warnings == []
        m = _detail(db, "U-1")
        assert m.standardized_formula == "[C] = [D]"
        assert m.raw_formula == "[C] = [D]"

    def test_update_rename_rule_no(self, db):
        sync_add(db, SHEET, rule_no="U-2", formula="[A] = [B]", meta={})
        sync_update(db, SHEET, old_rule_no="U-2", new_rule_no="U-9",
                    formula="[A] = [B]", meta={})
        assert _detail(db, "U-2") is None
        assert _detail(db, "U-9") is not None

    def test_update_rename_to_existing_raises(self, db):
        sync_add(db, SHEET, rule_no="U-3", formula="[A] = [B]", meta={})
        sync_add(db, SHEET, rule_no="U-4", formula="[C] = [D]", meta={})
        with pytest.raises(ValueError, match="已存在"):
            sync_update(db, SHEET, old_rule_no="U-3", new_rule_no="U-4",
                        formula="[A] = [B]", meta={})

    def test_update_missing_mirror_upserts_with_warning(self, db):
        warnings = sync_update(db, SHEET, old_rule_no="U-5", new_rule_no="U-5",
                               formula="[A] = [B]", meta={})
        assert any("补建" in w for w in warnings)
        assert _detail(db, "U-5") is not None

    def test_update_transformed_rule_warns_overwrite(self, db):
        # 模拟 610-613：standardized 有 ROUND 包装，raw 为原文
        db.add(ReconAuditDetail(
            rule_sheet=SHEET, rule_no="U-6",
            standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
            raw_formula="[A] / [B] - 1 = [C]",
        ))
        db.flush()
        warnings = sync_update(db, SHEET, old_rule_no="U-6", new_rule_no="U-6",
                               formula="[X] = [Y]", meta={})
        assert any("标准化变换" in w for w in warnings)
        assert _detail(db, "U-6").standardized_formula == "[X] = [Y]"


class TestSyncDelete:
    def test_delete_removes_mirror(self, db):
        sync_add(db, SHEET, rule_no="D-1", formula="[A] = [B]", meta={})
        sync_delete(db, SHEET, rule_no="D-1")
        assert _detail(db, "D-1") is None

    def test_delete_missing_mirror_is_noop(self, db):
        assert sync_delete(db, SHEET, rule_no="D-404") == []


def test_is_mirrored_sheet():
    assert is_mirrored_sheet("当期勾稽")
    assert is_mirrored_sheet("跨期勾稽")
    assert not is_mirrored_sheet("审计报告勾稽")
    assert not is_mirrored_sheet("账务数据勾稽")
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_rule_sync.py -v`
Expected: FAIL — `ModuleNotFoundError: app.services.ufa.recon_rule_sync`

- [x] **Step 3: 实现模块**

新建 `backend/app/services/ufa/recon_rule_sync.py`：

```python
"""当期/跨期勾稽规则 → recon_audit_detail 权威源镜像（双写）。

所有函数只 flush 不 commit —— 事务边界由调用方（钩稽路由）控制，
确保独立表与权威源要么一起提交，要么一起回滚。

设计文档：docs/superpowers/specs/2026-08-06-recon-dual-write-sync-design.md
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.models import ReconAuditDetail

logger = logging.getLogger(__name__)

MIRRORED_SHEETS = ("当期勾稽", "跨期勾稽")
MIRROR_META_FIELDS = (
    "applicable_fund_types",
    "excluded_fund_types",
    "applicable_report_types",
)


def is_mirrored_sheet(sheet: str) -> bool:
    return sheet in MIRRORED_SHEETS


def meta_from_record(record) -> dict:
    """从独立表 ORM 记录提取可镜像的 JSONB 元数据。"""
    return {f: getattr(record, f, None) for f in MIRROR_META_FIELDS}


def _find_mirror(db: Session, sheet: str, rule_no: str) -> ReconAuditDetail | None:
    return (
        db.query(ReconAuditDetail)
        .filter(
            ReconAuditDetail.rule_sheet == sheet,
            ReconAuditDetail.rule_no == rule_no,
        )
        .first()
    )


def _apply_meta(mirror: ReconAuditDetail, meta: dict) -> None:
    for f in MIRROR_META_FIELDS:
        setattr(mirror, f, meta.get(f) or None)


def sync_add(db: Session, sheet: str, *, rule_no: str, formula: str,
             meta: dict) -> list[str]:
    """新增镜像行。rule_no 为空或权威源已存在时抛 ValueError。"""
    rule_no = (rule_no or "").strip()
    if not rule_no:
        raise ValueError("序号为空，无法同步权威源")
    if _find_mirror(db, sheet, rule_no) is not None:
        raise ValueError(f"序号 {rule_no} 在权威源中已存在")
    mirror = ReconAuditDetail(
        rule_sheet=sheet,
        rule_no=rule_no,
        standardized_formula=formula,
        raw_formula=formula,
    )
    _apply_meta(mirror, meta)
    db.add(mirror)
    db.flush()
    return []


def sync_update(db: Session, sheet: str, *, old_rule_no: str, new_rule_no: str,
                formula: str, meta: dict) -> list[str]:
    """更新镜像行（按旧 rule_no 定位）。

    - 镜像不存在：补建（自愈历史漏同步）并返回 warning
    - 改序号：新号与同 sheet 其它镜像冲突时抛 ValueError
    - 镜像 standardized != raw（存在标准化变换）：覆盖并返回 warning
    """
    warnings: list[str] = []
    old_rule_no = (old_rule_no or "").strip()
    new_rule_no = (new_rule_no or "").strip()
    if not new_rule_no:
        raise ValueError("序号为空，无法同步权威源")

    mirror = _find_mirror(db, sheet, old_rule_no)
    if mirror is None:
        warnings.append(f"权威源缺少 {sheet}/{old_rule_no} 镜像，已自动补建")
        logger.warning("[recon-sync] %s/%s 无镜像，upsert 补建", sheet, old_rule_no)
        mirror = ReconAuditDetail(
            rule_sheet=sheet, rule_no=old_rule_no,
            standardized_formula=formula, raw_formula=formula,
        )
        db.add(mirror)
        db.flush()
    elif new_rule_no != old_rule_no:
        clash = _find_mirror(db, sheet, new_rule_no)
        if clash is not None and clash.id != mirror.id:
            raise ValueError(f"序号 {new_rule_no} 在权威源中已存在")

    if (mirror.standardized_formula or "") != (mirror.raw_formula or ""):
        warnings.append(
            "该规则存在标准化变换（如 ROUND 包装/份额扩展），更新后已被 UI 公式覆盖"
        )

    mirror.rule_no = new_rule_no
    mirror.standardized_formula = formula
    mirror.raw_formula = formula
    _apply_meta(mirror, meta)
    db.flush()
    return warnings


def sync_delete(db: Session, sheet: str, *, rule_no: str) -> list[str]:
    """删除镜像行；不存在则记日志并幂等返回。"""
    rule_no = (rule_no or "").strip()
    mirror = _find_mirror(db, sheet, rule_no)
    if mirror is None:
        logger.warning("[recon-sync] 权威源无 %s/%s 镜像，跳过删除", sheet, rule_no)
        return []
    db.delete(mirror)
    db.flush()
    return []
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_recon_rule_sync.py -v`
Expected: 11 passed

- [x] **Step 5: Commit**

```bash
git add backend/app/services/ufa/recon_rule_sync.py backend/tests/test_recon_rule_sync.py
git commit -m "feat(recon): recon_audit_detail 权威源镜像同步模块（flush-only）

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 3: 钩稽路由 add/update/delete 双写接线

**Files:**
- Modify: `backend/app/routers/reconciliation_rules_excel.py`（`add_row_endpoint` / `update_row_endpoint` / `delete_row_endpoint`）
- Test: `backend/tests/test_recon_rules_dual_write_api.py`（新建）

**Interfaces:**
- Consumes: Task 1 的 `commit=False` 参数；Task 2 的 `is_mirrored_sheet / meta_from_record / sync_add / sync_update / sync_delete`
- Produces: 前端可见行为——响应 JSON 新增 `sync_warnings: list[str]`；失败时 400（序号空/重复）或 500（同步异常，已回滚）

- [x] **Step 1: 写失败测试**

新建 `backend/tests/test_recon_rules_dual_write_api.py`：

```python
"""钩稽规则端点双写测试：当期/跨期 CRUD 同步 recon_audit_detail。"""
from unittest.mock import patch

import pytest

from app.models.models import ReconAuditDetail, ReconCrossRule, ReconCurrentRule


@pytest.fixture(autouse=True)
def _no_reload():
    """热重载在测试环境无意义且会连真实 DB，统一 mock。"""
    with patch("app.services.ufa.rules_manager.UFARulesManager.reload",
               return_value={"success": True}):
        yield


def _details(db, sheet):
    return db.query(ReconAuditDetail).filter_by(rule_sheet=sheet).all()


class TestAdd:
    def test_add_cross_rule_mirrors_to_audit_detail(self, client, db):
        resp = client.post("/api/recon-rules/rows?sheet=跨期勾稽", json={
            "data": {"序号": "API-1", "勾稽公式": "[A] = [B]", "适用报告类型": "年报"},
        })
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).filter_by(rule_no="API-1").count() == 1
        mirrors = _details(db, "跨期勾稽")
        assert len(mirrors) == 1
        assert mirrors[0].rule_no == "API-1"
        assert mirrors[0].standardized_formula == "[A] = [B]"
        assert mirrors[0].applicable_report_types == ["年报"]

    def test_add_duplicate_rule_no_rolls_back_both(self, client, db):
        db.add(ReconAuditDetail(rule_sheet="跨期勾稽", rule_no="API-2",
                                standardized_formula="[X] = [Y]", raw_formula="[X] = [Y]"))
        db.commit()
        resp = client.post("/api/recon-rules/rows?sheet=跨期勾稽", json={
            "data": {"序号": "API-2", "勾稽公式": "[A] = [B]"},
        })
        assert resp.status_code == 400
        # 独立表也不应落库（整体回滚）
        assert db.query(ReconCrossRule).filter_by(rule_no="API-2").count() == 0

    def test_add_non_mirrored_sheet_unchanged(self, client, db):
        resp = client.post("/api/recon-rules/rows?sheet=账务数据勾稽", json={
            "data": {"序号": "API-3", "勾稽公式": "[A] = [B]"},
        })
        assert resp.status_code == 200, resp.text
        assert _details(db, "账务数据勾稽") == []


class TestUpdate:
    def _seed(self, db):
        rule = ReconCrossRule(rule_no="API-4", formula="[A] = [B]")
        db.add(rule)
        db.add(ReconAuditDetail(rule_sheet="跨期勾稽", rule_no="API-4",
                                standardized_formula="[A] = [B]", raw_formula="[A] = [B]",
                                problem_type="数值勾稽", severity="major"))
        db.commit()
        return rule

    def test_update_mirrors_formula_and_keeps_detail_only_fields(self, client, db):
        rule = self._seed(db)
        resp = client.put(f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽", json={
            "data": {"序号": "API-4", "勾稽公式": "[C] = [D]"},
        })
        assert resp.status_code == 200, resp.text
        m = db.query(ReconAuditDetail).filter_by(rule_sheet="跨期勾稽", rule_no="API-4").one()
        assert m.standardized_formula == "[C] = [D]"
        assert m.raw_formula == "[C] = [D]"
        # audit_detail 独有字段保留
        assert m.problem_type == "数值勾稽"
        assert m.severity == "major"

    def test_update_rename_rule_no_moves_mirror(self, client, db):
        rule = self._seed(db)
        resp = client.put(f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽", json={
            "data": {"序号": "API-4R", "勾稽公式": "[A] = [B]"},
        })
        assert resp.status_code == 200, resp.text
        assert db.query(ReconAuditDetail).filter_by(
            rule_sheet="跨期勾稽", rule_no="API-4").count() == 0
        assert db.query(ReconAuditDetail).filter_by(
            rule_sheet="跨期勾稽", rule_no="API-4R").count() == 1

    def test_update_transformed_rule_returns_warning(self, client, db):
        rule = ReconCrossRule(rule_no="API-5", formula="[A] / [B] - 1 = [C]")
        db.add(rule)
        db.add(ReconAuditDetail(rule_sheet="跨期勾稽", rule_no="API-5",
                                standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
                                raw_formula="[A] / [B] - 1 = [C]"))
        db.commit()
        resp = client.put(f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽", json={
            "data": {"序号": "API-5", "勾稽公式": "[X] = [Y]"},
        })
        assert resp.status_code == 200, resp.text
        assert any("标准化变换" in w for w in resp.json().get("sync_warnings", []))


class TestDelete:
    def test_delete_removes_both_tables(self, client, db):
        rule = ReconCrossRule(rule_no="API-6", formula="[A] = [B]")
        db.add(rule)
        db.add(ReconAuditDetail(rule_sheet="跨期勾稽", rule_no="API-6",
                                standardized_formula="[A] = [B]", raw_formula="[A] = [B]"))
        db.commit()
        resp = client.delete(f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽")
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).filter_by(rule_no="API-6").count() == 0
        assert db.query(ReconAuditDetail).filter_by(
            rule_sheet="跨期勾稽", rule_no="API-6").count() == 0

    def test_delete_without_mirror_still_succeeds(self, client, db):
        rule = ReconCurrentRule(rule_no="API-7", formula="[A] = [B]")
        db.add(rule)
        db.commit()
        resp = client.delete(f"/api/recon-rules/rows/{rule.id}?sheet=当期勾稽")
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCurrentRule).filter_by(rule_no="API-7").count() == 0
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_rules_dual_write_api.py -v`
Expected: 双写相关断言 FAIL（audit_detail 无镜像）

- [x] **Step 3: 实现路由接线**

`backend/app/routers/reconciliation_rules_excel.py`：

导入处追加：

```python
from ..services.ufa.recon_rule_sync import (
    is_mirrored_sheet,
    meta_from_record,
    sync_add,
    sync_update,
    sync_delete,
)
```

文件底部追加两个私有助手：

```python
def _commit_or_rollback(db: Session) -> None:
    """统一提交双写事务；失败回滚并抛 500。"""
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("[recon-rules] 双写提交失败，已回滚: %s", exc)
        raise HTTPException(status_code=500, detail="同步权威源失败，操作已回滚")


def _finalize_change(db: Session, current_user: User, reason: str) -> dict:
    """提交后热重载；revision 递增（notify 内部只 flush）再二次提交。"""
    result = notify_rules_changed(db, current_user.id, reason)
    try:
        db.commit()
    except Exception:
        # revision 属记账性质，失败不影响规则一致性
        logger.warning("[recon-rules] revision 持久化失败", exc_info=True)
        db.rollback()
    return {"rules_changed": result}
```

改 `add_row_endpoint`（仅列改动后的函数体）：

```python
@router.post("/rows")
def add_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """新增一行数据（当期/跨期同步镜像权威源，同事务）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    data = payload.get("data", payload)
    check = _validate_formula_in_payload(data, sheet)
    mirrored = is_mirrored_sheet(sheet)
    result = add_row(db, config, data, commit=not mirrored)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "新增失败"))
    sync_warnings: list[str] = []
    if mirrored:
        record = db.get(config.model, __import__("uuid").UUID(result["id"]))
        try:
            sync_warnings = sync_add(
                db, sheet,
                rule_no=record.rule_no, formula=record.formula or "",
                meta=meta_from_record(record),
            )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc))
        _commit_or_rollback(db)
    result["warnings"] = check["warnings"]
    result["sync_warnings"] = sync_warnings
    result.update(_finalize_change(db, current_user, f"{sheet} 新增规则"))
    return result
```

改 `update_row_endpoint`：

```python
@router.put("/rows/{record_id}")
def update_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """更新指定行数据（当期/跨期按旧序号定位镜像，同事务）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    data = payload.get("data", payload)
    check = _validate_formula_in_payload(data, sheet)
    mirrored = is_mirrored_sheet(sheet)
    old_rule_no = ""
    if mirrored:
        import uuid as _uuid
        existing = db.get(config.model, _uuid.UUID(record_id))
        if existing is None:
            raise HTTPException(status_code=404, detail=f"记录不存在: {record_id}")
        old_rule_no = existing.rule_no or ""
    result = update_row(db, config, record_id, data, commit=not mirrored)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    sync_warnings: list[str] = []
    if mirrored:
        import uuid as _uuid
        record = db.get(config.model, _uuid.UUID(record_id))
        try:
            sync_warnings = sync_update(
                db, sheet,
                old_rule_no=old_rule_no,
                new_rule_no=record.rule_no or "",
                formula=record.formula or "",
                meta=meta_from_record(record),
            )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc))
        _commit_or_rollback(db)
    result["warnings"] = check["warnings"]
    result["sync_warnings"] = sync_warnings
    result.update(_finalize_change(db, current_user, f"{sheet} 更新规则 {record_id}"))
    return result
```

改 `delete_row_endpoint`：

```python
@router.delete("/rows/{record_id}")
def delete_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除指定行数据（当期/跨期同步删镜像，同事务）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    mirrored = is_mirrored_sheet(sheet)
    rule_no = ""
    if mirrored:
        import uuid as _uuid
        existing = db.get(config.model, _uuid.UUID(record_id))
        if existing is None:
            raise HTTPException(status_code=404, detail=f"记录不存在: {record_id}")
        rule_no = existing.rule_no or ""
    result = delete_row(db, config, record_id, commit=not mirrored)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    if mirrored:
        sync_delete(db, sheet, rule_no=rule_no)
        _commit_or_rollback(db)
    result["sync_warnings"] = []
    result.update(_finalize_change(db, current_user, f"{sheet} 删除规则 {record_id}"))
    return result
```

注意：顶部统一 `import uuid`，用 `uuid.UUID(record_id)`；优先 `db.get(config.model, uid)`（SQLAlchemy 2.x + 测试库 UUID 类型已兼容）。禁止 `__import__("uuid")` 与函数内重复 import。

另：非镜像 sheet 仍走 `add_row(..., commit=True)`（即 `commit=not mirrored`），随后 `_finalize_change` 二次 commit 仅持久化 revision——与设计 §4.3 一致，且修复既有「revision 只 flush」问题（仅本路由）。

- [x] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_recon_rules_dual_write_api.py -v`
Expected: 8 passed

- [x] **Step 5: 回归——模块级单测仍通过**

Run: `cd backend && python -m pytest tests/test_recon_rule_sync.py tests/test_db_sheet_crud_commit.py -v`
Expected: 全部通过

- [x] **Step 6: Commit**

```bash
git add backend/app/routers/reconciliation_rules_excel.py backend/tests/test_recon_rules_dual_write_api.py
git commit -m "feat(recon): 当期/跨期 CRUD 双写 recon_audit_detail（同事务原子提交）

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 4: 导入端点双写

**Files:**
- Modify: `backend/app/routers/reconciliation_rules_excel.py`（`import_rows` 端点）
- Test: `backend/tests/test_recon_rules_dual_write_api.py`（追加 `TestImport` 类）

**Interfaces:**
- Consumes: Task 1 的 `import_rows_from_upload(..., commit=False)` 与返回的 `record_ids`；Task 2 的 `sync_add`；Task 3 的 `_commit_or_rollback / _finalize_change`
- Produces: 导入当期/跨期时逐行镜像；任一行序号空/重复 → 整体回滚 400

- [x] **Step 1: 写失败测试**

`backend/tests/test_recon_rules_dual_write_api.py` 追加：

```python
class TestImport:
    def _xlsx(self, rows: list[list[str]]) -> bytes:
        import io
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["序号", "勾稽公式", "排除新基金", "不适用跨期", "备注"])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()

    def test_import_mirrors_all_rows(self, client, db):
        content = self._xlsx([
            ["IMP-1", "[A] = [B]", "", "", ""],
            ["IMP-2", "[C] = [D]", "", "", ""],
        ])
        resp = client.post(
            "/api/recon-rules/import?sheet=跨期勾稽",
            files={"file": ("rules.xlsx", content,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).count() == 2
        mirrors = _details(db, "跨期勾稽")
        assert {m.rule_no for m in mirrors} == {"IMP-1", "IMP-2"}

    def test_import_conflict_rolls_back_everything(self, client, db):
        db.add(ReconAuditDetail(rule_sheet="跨期勾稽", rule_no="IMP-3",
                                standardized_formula="[X] = [Y]", raw_formula="[X] = [Y]"))
        db.commit()
        content = self._xlsx([
            ["IMP-3", "[A] = [B]", "", "", ""],
            ["IMP-4", "[C] = [D]", "", "", ""],
        ])
        resp = client.post(
            "/api/recon-rules/import?sheet=跨期勾稽",
            files={"file": ("rules.xlsx", content,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert resp.status_code == 400
        # 整批回滚：IMP-4 也不应落库
        assert db.query(ReconCrossRule).count() == 0
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_rules_dual_write_api.py::TestImport -v`
Expected: FAIL（audit_detail 无镜像 / 无回滚）

- [x] **Step 3: 实现导入双写**

`import_rows` 端点改为：

```python
@router.post("/import")
async def import_rows(
    sheet: str = Query(..., description="Sheet 名称"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """从上传的 Excel 文件导入数据到指定 sheet（追加模式；当期/跨期同步镜像）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    file_content = await file.read()
    mirrored = is_mirrored_sheet(sheet)
    result = import_rows_from_upload(
        db, config, file_content, file.filename or "", commit=not mirrored,
    )
    if mirrored:
        import uuid as _uuid
        try:
            for rid in result.get("record_ids", []):
                record = db.get(config.model, _uuid.UUID(rid))
                sync_add(
                    db, sheet,
                    rule_no=record.rule_no or "", formula=record.formula or "",
                    meta=meta_from_record(record),
                )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"导入已整体回滚: {exc}")
        _commit_or_rollback(db)
    result.update(_finalize_change(db, current_user, f"{sheet} 导入 Excel"))
    return result
```

（`_finalize_change` 返回 `{"rules_changed": notify_dict}`；必须用 `result.update(...)`。
禁止 `result["rules_changed"] = _finalize_change(...)`，否则会嵌套成
`{"rules_changed": {"rules_changed": {...}}}`。）

- [x] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_recon_rules_dual_write_api.py -v`
Expected: 10 passed

- [x] **Step 5: Commit**

```bash
git add backend/app/routers/reconciliation_rules_excel.py backend/tests/test_recon_rules_dual_write_api.py
git commit -m "feat(recon): 导入端点当期/跨期批量双写，冲突整批回滚

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 5: 一致性护栏（service 函数 + 单测 + 脚本）

**Files:**
- Create: `backend/app/services/ufa/recon_consistency.py`
- Create: `backend/scripts/check_recon_dual_write_consistency.py`
- Test: `backend/tests/test_recon_dual_write_consistency.py`（新建）

**Interfaces:**
- Produces:
  - `KNOWN_DIVERGENCES: frozenset[tuple[str, str]]`（8 条白名单：跨期 610-613、当期 G-一/二/三/四季报-7）
  - `check_dual_write_consistency(db) -> dict`，返回 `{"<sheet>": {"only_standalone": [...], "only_detail": [...], "new_divergences": [...]}}`
  - `has_violations(report: dict) -> bool`

- [x] **Step 1: 写失败测试**

新建 `backend/tests/test_recon_dual_write_consistency.py`：

```python
"""双写一致性护栏：检测独立表与权威源漂移。"""
from app.models.models import ReconAuditDetail, ReconCrossRule
from app.services.ufa.recon_consistency import (
    KNOWN_DIVERGENCES, check_dual_write_consistency, has_violations,
)

SHEET = "跨期勾稽"


def test_clean_data_passes(db):
    db.add(ReconCrossRule(rule_no="C-1", formula="[A] = [B]"))
    db.add(ReconAuditDetail(rule_sheet=SHEET, rule_no="C-1",
                            standardized_formula="[A] = [B]", raw_formula="[A] = [B]"))
    db.commit()
    report = check_dual_write_consistency(db)
    assert not has_violations(report)


def test_orphan_in_detail_detected(db):
    # 555/557 事故形态：权威源有、独立表无
    db.add(ReconAuditDetail(rule_sheet=SHEET, rule_no="555",
                            standardized_formula="[A] = [B]", raw_formula="[A] = [B]"))
    db.commit()
    report = check_dual_write_consistency(db)
    assert "555" in report[SHEET]["only_detail"]
    assert has_violations(report)


def test_orphan_in_standalone_detected(db):
    db.add(ReconCrossRule(rule_no="C-2", formula="[A] = [B]"))
    db.commit()
    report = check_dual_write_consistency(db)
    assert "C-2" in report[SHEET]["only_standalone"]
    assert has_violations(report)


def test_known_divergence_whitelisted_new_ones_flagged(db):
    # 白名单内：standalone≈raw、standardized 有 ROUND —— 不得进入 new_divergences
    db.add(ReconCrossRule(rule_no="610", formula="[A] / [B] - 1 = [C]"))
    db.add(ReconAuditDetail(
        rule_sheet=SHEET, rule_no="610",
        standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
        raw_formula="[A] / [B] - 1 = [C]",
    ))
    # 白名单外新分叉：必须检出
    db.add(ReconCrossRule(rule_no="C-3", formula="[A] = [B]"))
    db.add(ReconAuditDetail(rule_sheet=SHEET, rule_no="C-3",
                            standardized_formula="ROUND([A], 4) = [B]", raw_formula="[A] = [B]"))
    db.commit()
    report = check_dual_write_consistency(db)
    assert "610" not in report[SHEET]["new_divergences"]
    assert "C-3" in report[SHEET]["new_divergences"]
    assert has_violations(report)
    assert (SHEET, "610") in KNOWN_DIVERGENCES
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_dual_write_consistency.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [x] **Step 3: 实现 consistency 模块**

新建 `backend/app/services/ufa/recon_consistency.py`：

```python
"""当期/跨期勾稽双写一致性检查。

强断言：独立表与权威源 rule_no 集合相等（双向无孤儿 —— 555/557 事故形态）。
弱断言：standardized 与独立表 formula 的分叉不超出已知白名单（标准化变换规则）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.models import (
    ReconAccountingDataRule,  # noqa: F401  (仅文档说明：不在检查范围)
    ReconAuditDetail,
    ReconCrossRule,
    ReconCurrentRule,
)

# 2026-08-06 实测存量分叉：标准化变换（ROUND 包装/份额扩展）的合法规则
KNOWN_DIVERGENCES = frozenset({
    ("跨期勾稽", "610"), ("跨期勾稽", "611"),
    ("跨期勾稽", "612"), ("跨期勾稽", "613"),
    ("当期勾稽", "G-一季报-7"), ("当期勾稽", "G-二季报-7"),
    ("当期勾稽", "G-三季报-7"), ("当期勾稽", "G-四季报-7"),
})

_SHEET_MODELS = {"当期勾稽": ReconCurrentRule, "跨期勾稽": ReconCrossRule}


def check_dual_write_consistency(db: Session) -> dict:
    report: dict = {}
    for sheet, model in _SHEET_MODELS.items():
        standalone = {r.rule_no: (r.formula or "").strip()
                      for r in db.query(model).all()}
        detail = {r.rule_no: (r.standardized_formula or "").strip()
                  for r in db.query(ReconAuditDetail)
                             .filter(ReconAuditDetail.rule_sheet == sheet).all()}
        only_standalone = sorted(set(standalone) - set(detail))
        only_detail = sorted(set(detail) - set(standalone))
        diverged = {
            no for no in set(standalone) & set(detail)
            if standalone[no] != detail[no]
        }
        new_divergences = sorted(
            no for no in diverged if (sheet, no) not in KNOWN_DIVERGENCES
        )
        report[sheet] = {
            "only_standalone": only_standalone,
            "only_detail": only_detail,
            "new_divergences": new_divergences,
        }
    return report


def has_violations(report: dict) -> bool:
    return any(
        section["only_standalone"] or section["only_detail"] or section["new_divergences"]
        for section in report.values()
    )
```

新建 `backend/scripts/check_recon_dual_write_consistency.py`：

```python
"""对真实 DB 跑双写一致性检查；违规时退出码 1（供 CI / 手工核查）。

用法：cd backend && PYTHONPATH=. python scripts/check_recon_dual_write_consistency.py
"""

from __future__ import annotations

import json
import sys

from app.core.database import SessionLocal
from app.services.ufa.recon_consistency import (
    check_dual_write_consistency, has_violations,
)


def main() -> int:
    db = SessionLocal()
    try:
        report = check_dual_write_consistency(db)
    finally:
        db.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if has_violations(report):
        print("双写一致性违规：存在孤儿 rule_no 或白名单外分叉", file=sys.stderr)
        return 1
    print("双写一致性检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_recon_dual_write_consistency.py -v`
Expected: 4 passed

- [x] **Step 5: 对真实 DB 跑脚本验证当前无违规**

Run: `cd backend && PYTHONPATH=. python scripts/check_recon_dual_write_consistency.py`
Expected: 退出码 0，"双写一致性检查通过"（555/557 已修，8 条分叉在白名单内）

- [x] **Step 6: Commit**

```bash
git add backend/app/services/ufa/recon_consistency.py backend/scripts/check_recon_dual_write_consistency.py backend/tests/test_recon_dual_write_consistency.py
git commit -m "feat(recon): 双写一致性护栏（rule_no 孤儿检测 + 分叉白名单）与 CI 脚本

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 6: DB 唯一约束加固

**Files:**
- Modify: `backend/app/models/models.py`（`ReconAuditDetail.__table_args__`、`ReconCurrentRule`、`ReconCrossRule`）
- Create: `backend/alembic/versions/<NEW_REV>_add_recon_rule_no_unique_constraints.py`（由 `alembic revision` 生成，`down_revision=50af2d57a908`）

**Interfaces:**
- Consumes: alembic head `50af2d57a908`
- Produces: 约束名 `uq_recon_audit_detail_sheet_no` / `uq_recon_current_rule_no` / `uq_recon_cross_rule_no`
- 优先用 `cd backend && alembic revision -m "add recon rule_no unique constraints"` 生成文件，再填入 upgrade/downgrade；勿手写过时 `down_revision`

- [x] **Step 1: 写约束生效测试**

`backend/tests/test_recon_dual_write_consistency.py` 追加：

```python
def test_unique_constraint_blocks_duplicate_detail(db):
    import pytest
    from sqlalchemy.exc import IntegrityError
    db.add(ReconAuditDetail(rule_sheet=SHEET, rule_no="UQ-1",
                            standardized_formula="[A] = [B]", raw_formula="[A] = [B]"))
    db.add(ReconAuditDetail(rule_sheet=SHEET, rule_no="UQ-1",
                            standardized_formula="[C] = [D]", raw_formula="[C] = [D]"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_dual_write_consistency.py::test_unique_constraint_blocks_duplicate_detail -v`
Expected: FAIL（无约束，commit 成功不抛错）

- [x] **Step 3: 模型加约束 + 写迁移**

`backend/app/models/models.py`：

`ReconAuditDetail.__table_args__`（当前 1304-1306 行）改为：

```python
    __table_args__ = (
        Index("ix_recon_audit_sheet", "rule_sheet"),
        UniqueConstraint("rule_sheet", "rule_no", name="uq_recon_audit_detail_sheet_no"),
    )
```

`ReconCurrentRule` / `ReconCrossRule` 类各加：

```python
    __table_args__ = (
        UniqueConstraint("rule_no", name="uq_recon_current_rule_no"),
    )
```

（跨期表用 `uq_recon_cross_rule_no`。）

用 Alembic 从当前 head 生成迁移（revision id 以命令输出为准，下文 `<NEW_REV>` 占位）：

```bash
cd backend && alembic revision -m "add recon rule_no unique constraints"
```

在生成文件中实现：

```python
def upgrade() -> None:
    op.create_unique_constraint(
        "uq_recon_audit_detail_sheet_no", "recon_audit_detail",
        ["rule_sheet", "rule_no"],
    )
    op.create_unique_constraint(
        "uq_recon_current_rule_no", "recon_current_rule", ["rule_no"],
    )
    op.create_unique_constraint(
        "uq_recon_cross_rule_no", "recon_cross_rule", ["rule_no"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_recon_cross_rule_no", "recon_cross_rule", type_="unique")
    op.drop_constraint("uq_recon_current_rule_no", "recon_current_rule", type_="unique")
    op.drop_constraint("uq_recon_audit_detail_sheet_no", "recon_audit_detail", type_="unique")
```

确认生成文件的 `down_revision == "50af2d57a908"`（若 head 已前进则跟最新 head）。

- [x] **Step 4: 测试库约束生效**

Run: `cd backend && python -m pytest tests/test_recon_dual_write_consistency.py -v`
Expected: 5 passed（SQLite 测试库由 `Base.metadata.create_all` 建表，自动带上新约束；若其它既有测试种了重复 rule_no 会在此暴露，需一并修）

- [x] **Step 5: 真实 DB 执行迁移并验证**

Run: `cd backend && alembic upgrade head`
Expected: 迁移成功；随后 `alembic current` 显示 `<NEW_REV> (head)`；再跑 `PYTHONPATH=. python scripts/check_recon_dual_write_consistency.py` 退出码 0

- [x] **Step 6: Commit**

```bash
git add backend/app/models/models.py backend/alembic/versions/*_add_recon_rule_no_unique_constraints.py backend/tests/test_recon_dual_write_consistency.py
git commit -m "feat(recon): rule_no 唯一约束（audit_detail 复合 + 当期/跨期独立表）

Co-Authored-By: Claude <noreply@anthropic.com>"
```
---

### Task 7: 全量回归

**Files:** 无新增

- [x] **Step 1: 后端全量测试**

Run: `cd backend && python -m pytest tests/ -x -q`
Expected: 全部通过。重点关注既有种数测试是否因唯一约束/双写逻辑破损（如 `test_ufa_rules_manager_db.py`、`test_validate_excel_vs_db.py`、`test_cross_rule_routing.py`）；若有破损，按"测试意图"修种数（避免重复 rule_no），不改新逻辑语义。

- [x] **Step 2: 前端类型/单测（确认 API 响应新增字段不破坏前端）**

Run: `cd frontend && npx vue-tsc --noEmit && npm run test -- --run`
Expected: 通过（`sync_warnings` 为新增可选字段，前端不消费也不应报错；如前端对响应做严格校验，按其类型补充可选字段）

- [x] **Step 3: 真实 DB 端到端冒烟（手工）**

1. 后端服务运行中，前端规则页面新增一条跨期勾稽规则（序号 `SMOKE-1`）；
2. `cd backend && PYTHONPATH=. python scripts/check_recon_dual_write_consistency.py` 退出码 0；
3. 前端修改 `SMOKE-1` 公式 → 再跑检查 → 退出码 0；
4. 前端删除 `SMOKE-1` → 再跑检查 → 退出码 0。

- [x] **Step 4: 更新 AGENTS.md 常见陷阱（一条）**

在「常见陷阱（Gotchas）」追加：

```markdown
- 钩稽规则当期/跨期为双表存储：独立表（UI）+ `recon_audit_detail`（运行时权威源）。
  任何绕过 `/api/recon-rules` 端点的直写脚本必须自行双写两表，否则运行时读不到变更；
  可用 `scripts/check_recon_dual_write_consistency.py` 校验漂移。
```

- [x] **Step 5: Commit**

```bash
git add AGENTS.md
git commit -m "docs: 记录钩稽规则双表存储陷阱与一致性检查脚本

Co-Authored-By: Claude <noreply@anthropic.com>"
```
