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
