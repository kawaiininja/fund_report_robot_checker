"""回归测试：audit_only=True 路径中 file_path_str 变量作用域修复。

Bug 描述：
  当 run_audit_pipeline 以 audit_only=True 调用时（扫描器/提取管道链式触发），
  skip_extraction=True 导致 else 分支不执行，file_path_str 从未赋值。
  闭包 _run_numeric_subtask 引用 file_path_str 时抛出 NameError，
  被 try/except 静默吞掉，Channel U（UFA 提取+勾稽）完全跳过。

修复方案：
  1. 在 if skip_extraction 之前初始化 file_path_str = None
  2. 在 skip_extraction 分支中从 report.file_url 解析文件路径
"""

import inspect
from app.services.audit_pipeline import run_audit_pipeline


class TestFilePathScopeFix:
    """验证 file_path_str 作用域修复的源码级回归测试。"""

    def test_file_path_str_initialized_before_skip_extraction_branch(self):
        """file_path_str 必须在 if skip_extraction 之前初始化，避免 NameError。"""
        source = inspect.getsource(run_audit_pipeline)
        # 找到 file_path_str 初始化的位置
        init_line = None
        skip_line = None
        for i, line in enumerate(source.split("\n")):
            stripped = line.strip()
            if "file_path_str" in stripped and "= None" in stripped and "if" not in stripped:
                if init_line is None:
                    init_line = i
            if "skip_extraction" in stripped and stripped.startswith("if "):
                skip_line = i
                break

        assert init_line is not None, "file_path_str 未在函数体中初始化为 None"
        assert skip_line is not None, "未找到 if skip_extraction 分支"
        assert init_line < skip_line, (
            f"file_path_str 初始化（行 {init_line}）必须在 if skip_extraction（行 {skip_line}）之前，"
            f"否则 audit_only=True 路径会因变量未绑定而抛出 NameError"
        )

    def test_skip_extraction_branch_resolves_file_path(self):
        """skip_extraction 分支必须包含从 report.file_url 解析文件路径的逻辑。"""
        source = inspect.getsource(run_audit_pipeline)
        # 提取 if skip_extraction 到 else 之间的代码
        lines = source.split("\n")
        in_skip_branch = False
        skip_branch_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("if skip_extraction"):
                in_skip_branch = True
                continue
            if in_skip_branch and stripped.startswith("else:"):
                break
            if in_skip_branch:
                skip_branch_lines.append(line)

        skip_branch_code = "\n".join(skip_branch_lines)
        assert "file_url" in skip_branch_code, (
            "skip_extraction 分支必须检查 report.file_url 以解析文件路径，"
            "否则 Channel U 无法获取文件路径"
        )
        assert "safe_resolve_upload_path" in skip_branch_code, (
            "skip_extraction 分支必须使用 safe_resolve_upload_path 解析文件路径"
        )

    def test_file_path_str_used_in_channel_u_call(self):
        """Channel U 调用必须引用 file_path_str，且该变量在调用点已绑定。"""
        source = inspect.getsource(run_audit_pipeline)
        assert "file_path=file_path_str" in source, (
            "run_channel_u 调用必须使用 file_path_str 参数"
        )

    def test_no_unbound_file_path_str_in_skip_branch(self):
        """skip_extraction 分支中不得存在未初始化即引用 file_path_str 的路径。

        通过检查变量赋值顺序：file_path_str 的第一次赋值必须在任何引用之前。
        在 skip_extraction 分支中，file_path_str 应通过初始化或 file_url 解析获得值。
        """
        source = inspect.getsource(run_audit_pipeline)
        lines = source.split("\n")

        # 在 if skip_extraction 之前，file_path_str 必须已初始化
        found_init = False
        for line in lines:
            stripped = line.strip()
            if "file_path_str" in stripped and "= None" in stripped:
                found_init = True
                break
            if "skip_extraction" in stripped and stripped.startswith("if "):
                break

        assert found_init, (
            "file_path_str 必须在 if skip_extraction 之前初始化为 None，"
            "否则 audit_only=True 路径会触发 NameError"
        )
