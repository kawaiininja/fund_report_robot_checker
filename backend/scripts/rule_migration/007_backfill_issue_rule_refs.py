"""issue 回填 CLI 入口 —— 回填历史 audit_issue 的 unified_rule_id。

核心逻辑在 scripts/rule_migration/issue_backfill.py。

用法：
    cd backend && python scripts/rule_migration/007_backfill_issue_rule_refs.py
"""
from app.core.database import SessionLocal
from scripts.rule_migration.issue_backfill import backfill_issues


def main():
    db = SessionLocal()
    try:
        stats = backfill_issues(db)
        print(f"issue 回填完成：")
        print(f"  待回填: {stats['total']}")
        print(f"  成功回填: {stats['backfilled']}")
        print(f"  无匹配: {stats['no_match']}")
        print(f"  已有 unified_rule_id: {stats['already_set']}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
