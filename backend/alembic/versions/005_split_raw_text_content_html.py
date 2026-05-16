"""split_raw_text_and_content_html_from_parsed_structure

将 Report 的 raw_text 和 content_html 从 parsed_structure JSONB 拆分到独立列，
避免大型报告查询时全量加载数十 MB 的 JSONB 数据。

Revision ID: 005_split_raw_text_content_html
Revises: 004_kimi_fusion
Create Date: 2026-05-15
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "005_split_raw_text_content_html"
down_revision = "004_kimi_fusion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. 添加独立列
    op.add_column("report", sa.Column("raw_text", sa.Text(), nullable=True))
    op.add_column("report", sa.Column("content_html", sa.Text(), nullable=True))

    # 2. 从 parsed_structure JSONB 迁移数据到独立列
    #    使用 PostgreSQL 的 ->> 运算符提取 JSON 字段
    op.execute("""
        UPDATE report
        SET raw_text = parsed_structure ->> 'raw_text',
            content_html = parsed_structure ->> 'content_html'
        WHERE parsed_structure IS NOT NULL
          AND parsed_structure ? 'raw_text'
    """)

    # 3. 从 parsed_structure 中移除已迁移的大字段（可选，减小 JSONB 体积）
    #    注意：保留 raw_text 和 content_html 键以兼容旧代码的回退读取
    #    如需完全清理，取消注释以下 SQL：
    # op.execute("""
    #     UPDATE report
    #     SET parsed_structure = parsed_structure - '{raw_text, content_html}'::text[]
    #     WHERE parsed_structure ? 'raw_text'
    # """)


def downgrade() -> None:
    # 降级前将独立列数据回写 parsed_structure
    op.execute("""
        UPDATE report
        SET parsed_structure = COALESCE(parsed_structure, '{}')::jsonb
            || jsonb_build_object(
                'raw_text', raw_text,
                'content_html', content_html
            )
        WHERE raw_text IS NOT NULL OR content_html IS NOT NULL
    """)

    op.drop_column("report", "content_html")
    op.drop_column("report", "raw_text")
