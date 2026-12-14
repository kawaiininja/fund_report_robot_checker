"""输出接口"""

from typing import Protocol


class IOutputSink(Protocol):
    def begin_run(self, meta: dict) -> str:
        """创建 run 记录，返回 run_id"""
        ...

    def write_fields(self, run_id: str, ufa_fields: list) -> None:
        """写入字段值"""
        ...

    def write_event(self, run_id: str, level: str, stage: str, message: str, context: dict | None = None) -> None:
        """写入审计事件"""
        ...

    def commit(self, run_id: str) -> None:
        """提交 run"""
        ...
