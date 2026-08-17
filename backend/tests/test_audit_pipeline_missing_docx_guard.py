"""回归测试：DOCX 源文件丢失时 pipeline 不得静默清空 content_html。

Bug 描述（华安安平6个月定开债 2024年中报 修订稿, report_id=8a70393a）：
  UPLOAD_DIR=/tmp/audit-uploads，上传的 DOCX 被 macOS 定期清理。
  之后任何一次"重新审核"（trigger_audit）都会走到 Stage 1 文件缺失分支：
  旧代码仅在 parsed_structure 为空时才报错；有缓存时静默降级——
  file_path_str=None → 文本预处理把章节树坍塌成单节点「全文」→
  docx 分支仍调 convert_docx_to_html(None, ...)，而 python-docx 的
  Document(None) 会打开内置空白模板（不抛异常），转换结果为空字符串，
  最终空 HTML 被 commit 覆盖 report.content_html，工作台"报告原文"空白。

修复方案（audit_pipeline.py）：
  1. Stage 1 文件缺失分支：file_type == "docx" 时直接 fail_task
     （"源文件已丢失，请重新上传后再审核"），不再静默降级。
  2. Stage 2.5 DOCX 转换后：content_html 为空则 fail_task，
     空转换结果永远不落库。
"""

import inspect

from app.services.audit_pipeline import run_audit_pipeline
from app.services.docx_html_converter import convert_docx_to_html


class TestMissingDocxSourceGuard:
    """验证 DOCX 源文件缺失时 pipeline 报错而非静默损坏数据。"""

    def test_docx_missing_file_fails_loudly(self):
        """文件缺失分支必须先检查 docx 并报错，再考虑缓存降级。"""
        source = inspect.getsource(run_audit_pipeline)
        assert "源文件已丢失" in source, (
            "Stage 1 必须在 DOCX 源文件丢失时 fail_task（源文件已丢失），"
            "否则会静默降级并覆盖 content_html 为空"
        )

    def test_docx_guard_precedes_parsed_structure_fallback(self):
        """docx 丢失检查必须位于 parsed_structure 缓存降级判断之前（同一 else 分支内）。"""
        source = inspect.getsource(run_audit_pipeline)
        docx_guard = source.find("源文件已丢失")
        cache_fallback = source.find('fail_task(task_id, f"文件不存在')
        assert docx_guard != -1 and cache_fallback != -1
        assert docx_guard < cache_fallback, (
            "docx 源文件丢失的 fail_task 必须出现在通用「文件不存在」分支之前，"
            "否则有缓存时仍会静默降级"
        )

    def test_empty_conversion_result_never_persisted(self):
        """DOCX 转 HTML 结果为空时必须 fail_task，且出现在 content_html 赋值之前。"""
        source = inspect.getsource(run_audit_pipeline)
        empty_guard = source.find("DOCX 转 HTML 结果为空")
        assign = source.find("report.content_html = content_html")
        assert empty_guard != -1, "缺少空转换结果保护：空 HTML 会覆盖已有 content_html"
        assert assign != -1
        assert empty_guard < assign, (
            "空转换结果保护必须出现在 report.content_html 赋值之前"
        )

    def test_python_docx_none_path_opens_blank_template(self):
        """钉住底层隐患：python-docx Document(None) 打开空白模板、转换结果为 ''。

        这是本 bug 的机制根因——它【不抛异常】，所以上游必须显式守卫。
        若未来 python-docx 改为抛异常，此测试失败时应同步调整 guard 的注释。
        """
        assert convert_docx_to_html(None, []) == ""
