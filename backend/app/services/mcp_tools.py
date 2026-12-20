"""无状态 Streamable HTTP MCP 工具注册表与 JSON-RPC 处理（Phase 1b Task 6）。

§1.2：固定 14 个公开工具（`sections` 端点按 mode 拆为 `get_sections_toc` /
`get_sections_text`）。`tools/list` 与 `tools/call` 都由本模块在本次请求内
实时计算 `scopes = effective_scopes(user, api_key)` 交集：列表调用
`list_tools_for_scopes(scopes)`，调用用同一 `scopes` 检查 `required_scope`，
注册表不自行从角色补 Scope。

工具 handler 全部是 `async def` 并直接在当前事件循环执行（`trigger_audit` /
`upload_and_audit` 触发的 `schedule_*` 依赖 `asyncio.get_running_loop()`，
禁止 `asyncio.to_thread`），经 `integration_service` / `memory_service`
模块属性直调服务层（便于单测替换），绝不走 loopback HTTP。

业务异常（HTTPException / ConcurrentWriteError / ZeroLlmModeEnabled /
ValidationError / ValueError）在 `tools/call` 内部脱敏为 JSON-RPC `result` +
`isError=True`，绝不让其逃逸到 `IntegrationAPIRoute` 变成 HTTP 4xx/5xx；
协议错误（-32700 / -32600 / -32601 / -32602）固定
`{jsonrpc, id, error: {code, message, data?}}`。
"""

from __future__ import annotations

import base64
import binascii
import inspect
import logging
import re
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Awaitable, Callable

from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..core.data_access import require_report_access
from ..core.file_safety import max_upload_bytes
from ..core.llm_client import ZeroLlmModeEnabled
from ..models.models import User
from ..schemas.integration import ExternalIssuesWriteRequest
from . import external_issue_writer, integration_service, memory_service
from .api_key_service import effective_scopes
from .external_issue_writer import ConcurrentWriteError

logger = logging.getLogger(__name__)

JSONRPC_VERSION = "2.0"
MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_INFO = {"name": "fund-report-integration", "version": "1.0.0"}
MCP_MAX_TEXT_BYTES = 24_576

RPC_PARSE_ERROR = -32700
RPC_INVALID_REQUEST = -32600
RPC_METHOD_NOT_FOUND = -32601
RPC_INVALID_PARAMS = -32602
RPC_INTERNAL_ERROR = -32603

# 与端点 #2 共用单一配置上限（settings.MAX_UPLOAD_SIZE_MB），保留模块常量以兼容单测替换。
_DEFAULT_UPLOAD_MAX_BYTES = max_upload_bytes()
_DEFAULT_UPLOAD_BASE64_MAX_CHARS = ((_DEFAULT_UPLOAD_MAX_BYTES + 2) // 3) * 4
_UPLOAD_MAX_BYTES = _DEFAULT_UPLOAD_MAX_BYTES
_UPLOAD_BASE64_MAX_CHARS = _DEFAULT_UPLOAD_BASE64_MAX_CHARS


def _effective_upload_limits() -> tuple[int, int]:
    max_bytes = (
        _UPLOAD_MAX_BYTES
        if _UPLOAD_MAX_BYTES != _DEFAULT_UPLOAD_MAX_BYTES
        else max_upload_bytes()
    )
    max_b64 = (
        _UPLOAD_BASE64_MAX_CHARS
        if _UPLOAD_BASE64_MAX_CHARS != _DEFAULT_UPLOAD_BASE64_MAX_CHARS
        else ((max_bytes + 2) // 3) * 4
    )
    return max_bytes, max_b64

_CODE_TOKEN_RE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")

# 脱敏业务错误默认文案：只输出受控中文，绝不透出原始异常文本/SQL/堆栈/密钥。
_BUSINESS_ERROR_MESSAGES = {
    "INVALID_REQUEST": "请求参数或格式不正确",
    "INVALID_PARAMS": "参数校验失败",
    "INVALID_CURSOR": "分页游标无效",
    "CONCURRENT_WRITE": "相同报告与来源正在回写，请稍后重试",
    "ZERO_LLM_MODE_ENABLED": "服务端已切换为纯规则模式，文字与智能对话审核请通过 HuaAnWork 平台执行",
    "RESPONSE_TOO_LARGE": "工具结果超过 24,576 字节上限",
}
_HTTP_STATUS_DEFAULT_CODES = {
    400: "INVALID_REQUEST",
    401: "NOT_AUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "FILE_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "INVALID_REQUEST",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
}
_HTTP_STATUS_DEFAULT_MESSAGES = {
    401: "缺少或无效的认证凭据",
    403: "无权执行该操作",
    404: "资源不存在",
    409: "资源状态冲突",
    413: "请求体过大",
    415: "不支持的文件类型",
    429: "请求过于频繁",
    503: "服务暂不可用",
}
_MAX_ERROR_MESSAGE_CHARS = 200


class ToolExecutionError(Exception):
    """工具处理内部的受控业务错误（code 为稳定对外枚举，message 已脱敏）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ToolContext:
    """单次 `tools/call` 的请求上下文（认证用户 + 数据库会话 + 审计透传字段）。"""

    db: Session
    user: User
    api_key: Any | None = None
    ip_address: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True)
class McpToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    required_scope: str
    handler: Callable[..., Awaitable[dict[str, Any]]]


def rpc_result(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def rpc_error(
    request_id: Any,
    code: int,
    message: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


# ---------------------------------------------------------------------------
# JSON Schema 子集校验（无新增依赖；仅覆盖本注册表使用的关键字）
# ---------------------------------------------------------------------------

_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
}


def _validate_value(value: Any, schema: dict[str, Any], path: str) -> str | None:
    expected_type = schema.get("type")
    check = _TYPE_CHECKS.get(expected_type) if expected_type else None
    if check is not None and not check(value):
        return f"参数 {path} 类型应为 {expected_type}"
    if "enum" in schema and value not in schema["enum"]:
        return f"参数 {path} 取值不在允许范围"
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            return f"参数 {path} 长度不足"
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"参数 {path} 超过最大长度"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return f"参数 {path} 不能小于 {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"参数 {path} 不能大于 {schema['maximum']}"
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return f"参数 {path} 至少需要 {schema['minItems']} 项"
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return f"参数 {path} 最多允许 {schema['maxItems']} 项"
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                error = _validate_value(item, item_schema, f"{path}[{index}]")
                if error is not None:
                    return error
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                return f"缺少必填参数: {key}"
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    return f"不支持的参数: {str(key)[:80]}"
        for key, prop_schema in properties.items():
            if key in value:
                error = _validate_value(value[key], prop_schema, key)
                if error is not None:
                    return error
    return None


def validate_tool_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """校验 tools/call arguments（schema 校验必须先于 handler 执行）。"""
    return _validate_value(arguments, schema, "arguments")


# ---------------------------------------------------------------------------
# 工具 handler：全部 async def，直接在当前事件循环执行
# ---------------------------------------------------------------------------


async def _call_service(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """在事件循环内直调服务函数：同步服务直接执行，awaitable（async 服务或
    单测 AsyncMock）则 await；绝不丢进 `asyncio.to_thread`。"""
    result = func(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


async def _handle_get_integration_health(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(integration_service.build_integration_health, ctx.db)


async def _handle_upload_and_audit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    content_base64 = args["content_base64"]
    max_bytes, max_b64 = _effective_upload_limits()
    # 文本长度预检先于 b64decode：超限输入不进入解码器。
    if len(content_base64) > max_b64:
        raise ToolExecutionError("FILE_TOO_LARGE", "文件大小超过上传限制")
    try:
        raw_bytes = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ToolExecutionError(
            "INVALID_CONTENT_BASE64", "content_base64 不是有效的 Base64 编码"
        ) from None
    if len(raw_bytes) > max_bytes:
        raise ToolExecutionError("FILE_TOO_LARGE", "文件大小超过上传限制")
    upload = UploadFile(file=BytesIO(raw_bytes), filename=args["filename"])
    return await _call_service(
        integration_service.upload_and_audit_stream,
        ctx.db,
        ctx.user,
        upload=upload,
        idempotency_key=args.get("idempotency_key"),
        fund_code=args.get("fund_code"),
        report_type=args.get("report_type"),
        period_end=args.get("period_end"),
    )


async def _handle_trigger_audit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.trigger_audit,
        ctx.db,
        ctx.user,
        args["report_id"],
        force_rerun=bool(args.get("force_rerun", False)),
        api_key=ctx.api_key,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )


async def _handle_get_audit_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.get_task_status, ctx.db, ctx.user, args["task_id"],
    )


async def _handle_list_reports(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.list_reports,
        ctx.db,
        ctx.user,
        fund_code=args.get("fund_code"),
        report_type=args.get("report_type"),
        period=args.get("period"),
        status=args.get("status"),
        issue_level=args.get("issue_level"),
        limit=args["limit"] if "limit" in args else 20,
        cursor=args.get("cursor"),
    )


async def _handle_get_report_summary(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.get_report_summary, ctx.db, ctx.user, args["report_id"],
    )


async def _handle_get_sections_toc(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.get_sections,
        ctx.db,
        ctx.user,
        args["report_id"],
        mode="toc",
    )


async def _handle_get_sections_text(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    # offset 原样透传：与上一页响应 next_offset 处于同一 unicode_codepoint 空间。
    return await _call_service(
        integration_service.get_sections,
        ctx.db,
        ctx.user,
        args["report_id"],
        mode="content",
        section_ids=args.get("section_ids"),
        offset=args["offset"] if "offset" in args else 0,
    )


async def _handle_query_audit_issues(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.query_issues,
        ctx.db,
        ctx.user,
        args["report_id"],
        severity=args.get("severity"),
        issue_source=args.get("issue_source"),
        status=args.get("status"),
        section=args.get("section"),
        limit=args["limit"] if "limit" in args else 20,
        cursor=args.get("cursor"),
    )


async def _handle_get_ufa_summary(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.get_ufa_summary, ctx.db, ctx.user, args["report_id"],
    )


async def _handle_get_evidence_pack(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(
        integration_service.get_evidence_pack,
        ctx.db,
        ctx.user,
        report_id=args["report_id"],
        issue_id=args.get("issue_id"),
        rule_code=args.get("rule_code"),
    )


async def _handle_write_external_issues(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    report = require_report_access(ctx.db, ctx.user, args["report_id"])
    payload = ExternalIssuesWriteRequest(
        issue_source=args["issue_source"],
        sync_mode=args.get("sync_mode", "diff"),
        scanned_section_ids=list(args.get("scanned_section_ids") or []),
        agent_run_ref=args.get("agent_run_ref"),
        issues=list(args.get("issues") or []),
    )
    # Task 0 已固定锁内 commit：不传 auto_commit，透传 api_key/ip/user_agent。
    result = await _call_service(
        external_issue_writer.write_external_issues,
        ctx.db,
        report=report,
        user=ctx.user,
        api_key=ctx.api_key,
        req=payload,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    return result.model_dump()


async def _handle_get_daily_brief(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return await _call_service(integration_service.get_daily_brief, ctx.db, ctx.user)


async def _handle_export_confirmed_memory(
    ctx: ToolContext, args: dict[str, Any],
) -> dict[str, Any]:
    return await _call_service(
        integration_service.export_confirmed_memories_page,
        limit=args.get("limit", 20),
        cursor=args.get("cursor"),
    )


# ---------------------------------------------------------------------------
# 工具注册表（§1.2 固定 14 个；所有 inputSchema 为闭合 object）
# ---------------------------------------------------------------------------

_REPORT_ID_SCHEMA = {"type": "string", "minLength": 1, "description": "报告 UUID"}
_LIMIT_SCHEMA = {"type": "integer", "minimum": 1, "maximum": 100, "description": "分页大小（1-100）"}


def _object_schema(
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


TOOL_REGISTRY: dict[str, McpToolSpec] = {
    "get_integration_health": McpToolSpec(
        name="get_integration_health",
        description=(
            "端点 #1：集成健康检查（llm_mode、UFA 规则数、规则修订号、"
            "禁用词统计与扫描器状态）。"
        ),
        input_schema=_object_schema(),
        required_scope="metrics:read",
        handler=_handle_get_integration_health,
    ),
    "upload_and_audit": McpToolSpec(
        name="upload_and_audit",
        description=(
            "端点 #2：以 Base64 上传 .docx/.pdf 报告（解码后 ≤ 50 MiB）并触发真实"
            "异步提取与审核；不接受服务端本地路径。缺省的 fund_code/report_type/"
            "period_end 从文件名推断；idempotency_key 支持同键幂等重放。"
        ),
        input_schema=_object_schema(
            {
                "filename": {"type": "string", "description": "原始文件名（.docx/.pdf）"},
                "content_base64": {
                    "type": "string",
                    "description": "文件内容的 Base64 编码（解码后 ≤ 50 MiB）",
                },
                "fund_code": {"type": "string", "description": "基金代码（缺省从文件名推断）"},
                "report_type": {"type": "string", "maxLength": 20, "description": "报告类型（缺省从文件名推断）"},
                "period_end": {
                    "type": "string",
                    "description": "报告期末 YYYY-MM-DD（缺省从文件名推断）",
                },
                "idempotency_key": {
                    "type": "string",
                    "maxLength": 128,
                    "description": "幂等键（可选，最长 128 字符）",
                },
            },
            required=["filename", "content_base64"],
        ),
        required_scope="reports:audit",
        handler=_handle_upload_and_audit,
    ),
    "trigger_audit": McpToolSpec(
        name="trigger_audit",
        description=(
            "端点 #3：触发报告重跑纯规则审核（默认 Scoped Diff）；"
            "force_rerun=true 为破坏性替换重跑，仅 rule_admin 及以上角色可用。"
        ),
        input_schema=_object_schema(
            {
                "report_id": _REPORT_ID_SCHEMA,
                "force_rerun": {
                    "type": "boolean",
                    "description": "是否强制替换重跑（仅 rule_admin+）",
                },
            },
            required=["report_id"],
        ),
        required_scope="reports:audit",
        handler=_handle_trigger_audit,
    ),
    "get_audit_status": McpToolSpec(
        name="get_audit_status",
        description=(
            "端点 #4：查询审核/提取任务状态（Redis 优先，缺失时降级 "
            "AuditSession 持久化推导）。"
        ),
        input_schema=_object_schema(
            {"task_id": {"type": "string", "minLength": 1, "description": "任务 ID"}},
            required=["task_id"],
        ),
        required_scope="reports:read",
        handler=_handle_get_audit_status,
    ),
    "list_reports": McpToolSpec(
        name="list_reports",
        description=(
            "端点 #5：按基金白名单实时过滤的报告列表（复合游标分页，"
            "单次结果 ≤ 24,576 字节）。"
        ),
        input_schema=_object_schema(
            {
                "fund_code": {"type": "string", "description": "基金代码过滤"},
                "report_type": {"type": "string", "description": "报告类型过滤"},
                "period": {"type": "string", "description": "年份 YYYY 或期末 YYYY-MM-DD"},
                "status": {"type": "string", "description": "状态过滤（可逗号分隔多值）"},
                "issue_level": {
                    "type": "string",
                    "description": "问题级别过滤：danger/warning/info/none",
                },
                "limit": _LIMIT_SCHEMA,
                "cursor": {"type": "string", "description": "上一页 next_cursor"},
            },
        ),
        required_scope="reports:read",
        handler=_handle_list_reports,
    ),
    "get_report_summary": McpToolSpec(
        name="get_report_summary",
        description=(
            "端点 #6：报告摘要（来源×严重度聚合、活跃问题计数与最新 UFA 章节摘要）。"
        ),
        input_schema=_object_schema(
            {"report_id": _REPORT_ID_SCHEMA}, required=["report_id"],
        ),
        required_scope="reports:read",
        handler=_handle_get_report_summary,
    ),
    "get_sections_toc": McpToolSpec(
        name="get_sections_toc",
        description=(
            "端点 #7（mode=toc）：报告章节目录（section_id、标题、层级、"
            "字符数与 content_hint）。"
        ),
        input_schema=_object_schema(
            {"report_id": _REPORT_ID_SCHEMA}, required=["report_id"],
        ),
        required_scope="reports:read",
        handler=_handle_get_sections_toc,
    ),
    "get_sections_text": McpToolSpec(
        name="get_sections_text",
        description=(
            "端点 #7（mode=content）：按 24,576 字节预算分页读取章节正文。"
            "section_ids 为可选白名单数组（至少 1 项；省略表示全部章节，"
            "显式空数组会被拒绝，不会回退为全部章节）。offset 使用 "
            "unicode_codepoint 坐标，与上一页响应的 next_offset 处于同一空间："
            "续读时原样传回上一页的 next_offset，next_offset 为 null 表示已读完。"
        ),
        input_schema=_object_schema(
            {
                "report_id": _REPORT_ID_SCHEMA,
                "section_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "章节白名单（至少 1 项；省略表示全部章节）",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "续读偏移，原样传回上一页 next_offset",
                },
            },
            required=["report_id"],
        ),
        required_scope="reports:read",
        handler=_handle_get_sections_text,
    ),
    "query_audit_issues": McpToolSpec(
        name="query_audit_issues",
        description=(
            "端点 #8：报告内问题查询（复合游标分页 + 工作台深链接，"
            "报告级权限先于过滤）。"
        ),
        input_schema=_object_schema(
            {
                "report_id": _REPORT_ID_SCHEMA,
                "severity": {"type": "string", "description": "严重度过滤"},
                "issue_source": {"type": "string", "description": "问题来源过滤"},
                "status": {"type": "string", "description": "状态过滤"},
                "section": {"type": "string", "description": "章节 ID 过滤"},
                "limit": _LIMIT_SCHEMA,
                "cursor": {"type": "string", "description": "上一页 next_cursor"},
            },
            required=["report_id"],
        ),
        required_scope="reports:read",
        handler=_handle_query_audit_issues,
    ),
    "get_ufa_summary": McpToolSpec(
        name="get_ufa_summary",
        description=(
            "端点 #9：最新一次 UFA 提取运行汇总（状态计数、Top 失败规则与"
            "章节分布）。"
        ),
        input_schema=_object_schema(
            {"report_id": _REPORT_ID_SCHEMA}, required=["report_id"],
        ),
        required_scope="reports:read",
        handler=_handle_get_ufa_summary,
    ),
    "get_evidence_pack": McpToolSpec(
        name="get_evidence_pack",
        description=(
            "端点 #10：确定性证据包（issue_id 与 rule_code 至少提供一个，"
            "同时给出时 issue_id 优先；结果 ≤ 24,576 字节）。"
        ),
        input_schema=_object_schema(
            {
                "report_id": _REPORT_ID_SCHEMA,
                "issue_id": {"type": "string", "description": "问题 UUID"},
                "rule_code": {"type": "string", "description": "规则编码"},
            },
            required=["report_id"],
        ),
        required_scope="evidence:read",
        handler=_handle_get_evidence_pack,
    ),
    "write_external_issues": McpToolSpec(
        name="write_external_issues",
        description=(
            "端点 #11：外部问题回写（Quote Gate + Redis 并发锁 + Per-source "
            "Scoped Diff + 消除前完整性守卫）。逐条字段错误进入 rejected[]；并发冲突返回 "
            "CONCURRENT_WRITE。声明已扫不等于可消除：原文引用仍在正文或无法核实的旧行保留为待处理，计入 preserved_stale。"
        ),
        input_schema=_object_schema(
            {
                "report_id": _REPORT_ID_SCHEMA,
                "issue_source": {
                    "type": "string",
                    "enum": ["huaanwork_compliance", "huaanwork_typo"],
                    "description": "外部问题来源",
                },
                "sync_mode": {
                    "type": "string",
                    "enum": ["diff"],
                    "description": "同步模式（仅 diff）",
                },
                "scanned_section_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "本次已扫描章节声明；消除前服务端仍复检原文引用是否已离开正文，未离开或无法核实的行保留为待处理并计入 preserved_stale",
                },
                "agent_run_ref": {
                    "type": "string",
                    "maxLength": 128,
                    "description": "智能体运行引用（最长 128 字符）",
                },
                "issues": {
                    "type": "array",
                    "items": {"type": "object"},
                    "maxItems": 500,
                    "description": "外部问题条目列表（最多 500 条）",
                },
            },
            required=["report_id", "issue_source"],
        ),
        required_scope="issues:write_external",
        handler=_handle_write_external_issues,
    ),
    "get_daily_brief": McpToolSpec(
        name="get_daily_brief",
        description=(
            "端点 #12：每日简报（披露窗口进度、近 3 工作日审核质量、"
            "高危待处理 Top 10 与扫描器状态）。"
        ),
        input_schema=_object_schema(),
        required_scope="metrics:read",
        handler=_handle_get_daily_brief,
    ),
    "export_confirmed_memory": McpToolSpec(
        name="export_confirmed_memory",
        description=(
            "端点 #13：只读分页导出 confirmed 工作记忆（需 memory:read，仅 "
            "rule_admin+）；按 (updated_at, name) 升序稳定游标分页，单次结果 "
            "≤ 24,576 字节。"
        ),
        input_schema=_object_schema(
            {
                "limit": _LIMIT_SCHEMA,
                "cursor": {"type": "string", "description": "上一页 next_cursor"},
            },
        ),
        required_scope="memory:read",
        handler=_handle_export_confirmed_memory,
    ),
}


def list_tools_for_scopes(scopes: set[str]) -> list[dict[str, Any]]:
    """入参必须是本次请求实时计算的 effective_scopes(user, api_key) 交集。"""
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "inputSchema": spec.input_schema,
        }
        for spec in TOOL_REGISTRY.values()
        if spec.required_scope in scopes
    ]


# ---------------------------------------------------------------------------
# tools/call：业务异常脱敏与 24,576 B 文本门禁
# ---------------------------------------------------------------------------


def _sanitize_http_exception(exc: HTTPException) -> tuple[str, str]:
    detail = exc.detail
    default_code = _HTTP_STATUS_DEFAULT_CODES.get(exc.status_code, "INTEGRATION_ERROR")
    if isinstance(detail, dict):
        raw_code = str(detail.get("code") or "")
        code = raw_code if _CODE_TOKEN_RE.fullmatch(raw_code) else default_code
        raw_message = detail.get("message") or detail.get("error")
        message = raw_message if isinstance(raw_message, str) and raw_message else ""
    else:
        code = default_code
        message = ""
    if not message:
        message = (
            _BUSINESS_ERROR_MESSAGES.get(code)
            or _HTTP_STATUS_DEFAULT_MESSAGES.get(exc.status_code)
            or ("请求字段或格式不正确" if exc.status_code == 422 else "集成请求失败")
        )
    return code, message[:_MAX_ERROR_MESSAGE_CHARS]


def _sanitized_business_error(exc: Exception) -> tuple[str, str]:
    """把业务异常映射为对外稳定的 (code, 中文 error)，绝不透出原始异常文本。"""
    if isinstance(exc, ToolExecutionError):
        return exc.code, exc.message
    if isinstance(exc, ValidationError):
        # Pydantic v2 ValidationError 是 ValueError 子类：必须先于 ValueError 判定。
        return "INVALID_PARAMS", _BUSINESS_ERROR_MESSAGES["INVALID_PARAMS"]
    if isinstance(exc, HTTPException):
        return _sanitize_http_exception(exc)
    if isinstance(exc, ConcurrentWriteError):
        return "CONCURRENT_WRITE", _BUSINESS_ERROR_MESSAGES["CONCURRENT_WRITE"]
    if isinstance(exc, ZeroLlmModeEnabled):
        return "ZERO_LLM_MODE_ENABLED", _BUSINESS_ERROR_MESSAGES["ZERO_LLM_MODE_ENABLED"]
    if isinstance(exc, ValueError):
        token = str(exc)
        if _CODE_TOKEN_RE.fullmatch(token):
            return token, _BUSINESS_ERROR_MESSAGES.get(token, "请求参数无效")
        if "24576" in token:
            return "RESPONSE_TOO_LARGE", _BUSINESS_ERROR_MESSAGES["RESPONSE_TOO_LARGE"]
        return "INVALID_REQUEST", _BUSINESS_ERROR_MESSAGES["INVALID_REQUEST"]
    return "INTEGRATION_ERROR", "集成请求失败"


def _serialize_tool_result(result: Any) -> str:
    """MCP 文本结果门禁：`mcp_text_size(result) <= 24,576` 字节。"""
    if integration_service.mcp_text_size(result) > MCP_MAX_TEXT_BYTES:
        raise ToolExecutionError("RESPONSE_TOO_LARGE", _BUSINESS_ERROR_MESSAGES["RESPONSE_TOO_LARGE"])
    return integration_service.compact_json_bytes(result).decode("utf-8")


def _tool_error_result(code: str, message: str) -> dict[str, Any]:
    payload = {"ok": False, "code": code, "error": message}
    text = integration_service.compact_json_bytes(payload).decode("utf-8")
    return {"content": [{"type": "text", "text": text}], "isError": True}


async def _handle_tools_call(
    request_id: Any,
    params: Any,
    *,
    scopes: set[str],
    ctx: ToolContext,
) -> dict[str, Any]:
    if not isinstance(params, dict):
        return rpc_error(
            request_id, RPC_INVALID_PARAMS, "params 必须为对象", {"code": "INVALID_PARAMS"},
        )
    name = params.get("name")
    if not isinstance(name, str) or not name:
        return rpc_error(
            request_id, RPC_INVALID_PARAMS, "缺少工具名 name", {"code": "INVALID_PARAMS"},
        )
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return rpc_error(
            request_id, RPC_INVALID_PARAMS, "arguments 必须为对象", {"code": "INVALID_PARAMS"},
        )

    spec = TOOL_REGISTRY.get(name)
    if spec is None:
        return rpc_error(
            request_id,
            RPC_INVALID_PARAMS,
            f"未知工具: {name[:80]}",
            {"code": "UNKNOWN_TOOL"},
        )
    # 越权检查先于 Schema 校验与 handler：越权调用永远不触达业务层。
    if spec.required_scope not in scopes:
        return rpc_error(
            request_id,
            RPC_INVALID_PARAMS,
            f"缺少所需集成权限: {spec.required_scope}",
            {"code": "FORBIDDEN_SCOPE"},
        )
    schema_error = validate_tool_arguments(spec.input_schema, arguments)
    if schema_error is not None:
        return rpc_error(
            request_id, RPC_INVALID_PARAMS, schema_error, {"code": "INVALID_PARAMS"},
        )

    try:
        result = await spec.handler(ctx, arguments)
        text = _serialize_tool_result(result)
    except (
        HTTPException,
        ConcurrentWriteError,
        ZeroLlmModeEnabled,
        ValidationError,
        ValueError,
        ToolExecutionError,
    ) as exc:
        # 业务异常绝不逃逸到 IntegrationAPIRoute 变成 HTTP 4xx/5xx。
        code, message = _sanitized_business_error(exc)
        logger.warning("MCP 工具业务错误 tool=%s code=%s", name, code)
        return rpc_result(request_id, _tool_error_result(code, message))
    except Exception:
        logger.exception("MCP 工具未预期异常 tool=%s", name)
        return rpc_error(request_id, RPC_INTERNAL_ERROR, "Internal error")
    return rpc_result(request_id, {"content": [{"type": "text", "text": text}]})


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 子集分发（无状态）
# ---------------------------------------------------------------------------


async def _dispatch(
    method: str,
    message: dict[str, Any],
    ctx: ToolContext,
) -> dict[str, Any] | None:
    request_id = message.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return rpc_result(request_id, {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": dict(MCP_SERVER_INFO),
        })
    if method == "ping":
        return rpc_result(request_id, {})
    if method == "tools/list":
        scopes = effective_scopes(ctx.user, ctx.api_key)
        return rpc_result(request_id, {"tools": list_tools_for_scopes(scopes)})
    if method == "tools/call":
        scopes = effective_scopes(ctx.user, ctx.api_key)
        return await _handle_tools_call(request_id, message.get("params"), scopes=scopes, ctx=ctx)
    if "id" not in message:
        # 其余通知按 JSON-RPC 2.0 不回复（Router 返回 HTTP 202 空体）。
        return None
    return rpc_error(request_id, RPC_METHOD_NOT_FOUND, f"Method not found: {method[:80]}")


async def handle_jsonrpc(
    message: Any,
    *,
    db: Session,
    user: User,
    api_key: Any | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any] | None:
    """处理一条已解析的 JSON-RPC 2.0 消息；通知返回 None（HTTP 202 空体）。

    JSON 语法错误（-32700）由 Router 在 `json.loads(raw)` 阶段直接返回，
    不会进入本函数；非 dict（含 batch list）、缺失合法 method 或 jsonrpc
    版本不是 "2.0" 统一返回 -32600。
    """
    if not isinstance(message, dict):
        return rpc_error(None, RPC_INVALID_REQUEST, "Invalid Request")
    request_id = message.get("id")
    if "id" in message and request_id is not None and (
        isinstance(request_id, bool) or not isinstance(request_id, (str, int, float))
    ):
        return rpc_error(None, RPC_INVALID_REQUEST, "Invalid Request")
    if message.get("jsonrpc") != JSONRPC_VERSION:
        return rpc_error(request_id, RPC_INVALID_REQUEST, "Invalid Request")
    method = message.get("method")
    if not isinstance(method, str) or not method:
        return rpc_error(request_id, RPC_INVALID_REQUEST, "Invalid Request")
    ctx = ToolContext(
        db=db,
        user=user,
        api_key=api_key,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return await _dispatch(method, message, ctx)
