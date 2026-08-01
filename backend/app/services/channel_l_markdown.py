"""Channel L 按需机器人技能 —— Markdown 导入/导出交换格式

Hybrid Approach C：数据库是运行时唯一真相源；Markdown 仅用于技能的导入/导出
交换，运行时【永不】读取 Markdown 文件。

校验原则：任何违规都整包拒绝（ValueError 指明违规字段，API 层映射为 400），
绝不截断后写入、不静默钳制超上限的数值。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# 限制（spec §3.2）
# ---------------------------------------------------------------------------
MAX_MARKDOWN_BYTES = 64 * 1024          # 上传的 Markdown 文件总大小
MAX_NAME_LEN = 128
MAX_TITLE_LEN = 128
MAX_DESCRIPTION_LEN = 5000
MAX_SYSTEM_PROMPT_LEN = 10_000
MAX_USER_PROMPT_TEMPLATE_LEN = 10_000
MAX_CHANGELOG_LEN = 2000
MAX_CONFIG_BYTES = 16 * 1024            # config 序列化后大小

# ---------------------------------------------------------------------------
# 配置上限（锁定值）
# ---------------------------------------------------------------------------
# llm client 对 max_tokens 只透传、无服务端硬上限（默认 4096，
# 见 app/core/llm_client.py chat()/chat_json()），故采用计划给定的 8000。
MAX_LLM_MAX_TOKENS = 8000
MAX_PER_ITEM_TIMEOUT_SEC = 300
TEMPERATURE_MIN, TEMPERATURE_MAX = 0.0, 2.0

VALID_MODES = ("filter", "discover")

_SLUG_RE = re.compile(r"^[a-z0-9-]+$")
_KNOWN_SECTION_RE = re.compile(
    r"^#{1,6}\s+(说明|System Prompt|User Prompt Template|Config)\s*$"
)
_FENCE_RE = re.compile(r"```(?:json)?[ \t]*\n(.*?)```", re.DOTALL)
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")

# 占位符白名单（按 mode 隔离）
FILTER_PLACEHOLDERS = frozenset(
    {"issue_title", "issue_description", "section_text", "rule_description"}
)
DISCOVER_PLACEHOLDERS = frozenset(
    {"report_meta", "section_bundle", "existing_issues_summary"}
)

_FRONTMATTER_KEYS = frozenset({"slug", "name", "mode", "version"})

# config 结构白名单（spec §3.2.1）：顶层键 → 子键 → 期望类型
_CONFIG_SCHEMA: dict[str, dict[str, type | tuple[type, ...]]] = {
    "scope": {
        "issue_sources_include": list,
        "issue_sources_exclude": list,
        "skip_ufa": bool,
        "section_ids": (list, type(None)),
        "max_candidates": int,
    },
    "llm": {
        "temperature": (int, float),
        "max_tokens": int,
        "per_item_timeout_sec": (int, float),
    },
    "filter": {
        "on_confirmed_false": str,
        "on_confirmed_null": str,
    },
    "discover": {
        "output_schema": str,
        "max_new_issues": int,
    },
}


@dataclass
class SkillMarkdownPayload:
    """Markdown 交换格式的内存表示。version 仅导出时使用；导入忽略 frontmatter.version。"""

    slug: str
    name: str
    mode: str
    description: str = ""
    system_prompt: str = ""
    user_prompt_template: str = ""
    config: dict = field(default_factory=dict)
    version: int | None = None
    title: str | None = None
    changelog: str | None = None


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
def parse_skill_markdown(text: str) -> SkillMarkdownPayload:
    """解析技能 Markdown，全部校验通过后返回 payload；任何违规抛 ValueError。"""
    if not isinstance(text, str):
        raise ValueError("markdown: 必须是字符串")
    text = text.lstrip("\ufeff").replace("\r\n", "\n")  # 去 BOM + 统一换行
    if len(text.encode("utf-8")) > MAX_MARKDOWN_BYTES:
        raise ValueError(f"markdown: 文件超过 {MAX_MARKDOWN_BYTES} 字节上限")

    fm, body = _split_frontmatter(text)
    for required in ("slug", "name", "mode"):
        if not fm.get(required):
            raise ValueError(f"{required}: frontmatter 缺少必填字段")

    sections = _split_sections(body)
    config_raw = sections.get("Config")
    if config_raw is None:
        raise ValueError("config: 缺少 ## Config 段落")

    payload = SkillMarkdownPayload(
        slug=fm["slug"],
        name=fm["name"],
        mode=fm["mode"],
        description=sections.get("说明", ""),
        system_prompt=sections.get("System Prompt", ""),
        user_prompt_template=sections.get("User Prompt Template", ""),
        config=_parse_config_json(config_raw),
        # frontmatter.version 为导出专用，导入一律忽略
    )
    validate_payload(payload)
    return payload


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("frontmatter: 文件须以 --- 起始")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("frontmatter: 未找到结束 ---")
    fm: dict[str, str] = {}
    for lineno, line in enumerate(lines[1:end], start=2):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError(f"frontmatter: 第 {lineno} 行不是 key: value 形式")
        key = key.strip()
        if key not in _FRONTMATTER_KEYS:
            raise ValueError(f"frontmatter.{key}: 未知字段")
        fm[key] = value.strip()
    return fm, "\n".join(lines[end + 1 :])


def _split_sections(body: str) -> dict[str, str]:
    """按固定格式的已知标题切段：{标题文本: 段内容}。

    只识别交换格式的四个已知标题（# 说明 / ## System Prompt /
    ## User Prompt Template / ## Config）；内容中出现的其他标题行
    （如 discover 模板里的 ## 报告信息）一律视为段内容，保证 round-trip 无损。
    首个已知标题前的内容忽略。
    """
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line in body.split("\n"):
        m = _KNOWN_SECTION_RE.match(line)
        if m:
            if current is not None:
                if current in sections:
                    raise ValueError(f"{current}: 重复段落")
                sections[current] = "\n".join(buf).strip("\n")
            current = m.group(1)
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        if current in sections:
            raise ValueError(f"{current}: 重复段落")
        sections[current] = "\n".join(buf).strip("\n")
    return sections


def _parse_config_json(section_text: str) -> dict:
    m = _FENCE_RE.search(section_text)
    raw = m.group(1) if m else section_text
    try:
        config = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"config: JSON 解析失败（{e.msg}）") from e
    if not isinstance(config, dict):
        raise ValueError("config: 必须是 JSON 对象")
    return config


# ---------------------------------------------------------------------------
# 校验（parse 与 export 共用）
# ---------------------------------------------------------------------------
def validate_payload(p: SkillMarkdownPayload) -> None:
    if not _SLUG_RE.match(p.slug or ""):
        raise ValueError("slug: 必须匹配 [a-z0-9-]+")
    if p.mode not in VALID_MODES:
        raise ValueError(f"mode: 必须是 {VALID_MODES} 之一，收到 {p.mode!r}")
    if not p.name:
        raise ValueError("name: 不能为空")
    _check_len("name", p.name, MAX_NAME_LEN)
    _check_len("description", p.description, MAX_DESCRIPTION_LEN)
    if p.title is not None:
        _check_len("title", p.title, MAX_TITLE_LEN)
    _check_len("system_prompt", p.system_prompt, MAX_SYSTEM_PROMPT_LEN)
    _check_len("user_prompt_template", p.user_prompt_template, MAX_USER_PROMPT_TEMPLATE_LEN)
    if p.changelog is not None:
        _check_len("changelog", p.changelog, MAX_CHANGELOG_LEN)
    _validate_config(p.config)
    _validate_placeholders(p.mode, p.user_prompt_template)


def _check_len(field_name: str, value: str, limit: int) -> None:
    if value is not None and len(value) > limit:
        raise ValueError(f"{field_name}: 长度 {len(value)} 超过上限 {limit}")


def _validate_config(config: Any) -> None:
    if not isinstance(config, dict):
        raise ValueError("config: 必须是对象")
    try:
        size = len(json.dumps(config, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as e:
        raise ValueError(f"config: 无法序列化为 JSON（{e}）") from e
    if size > MAX_CONFIG_BYTES:
        raise ValueError(f"config: 序列化后 {size} 字节超过上限 {MAX_CONFIG_BYTES}")

    for key, value in config.items():
        schema = _CONFIG_SCHEMA.get(key)
        if schema is None:
            raise ValueError(f"config.{key}: 未知配置键")
        if not isinstance(value, dict):
            raise ValueError(f"config.{key}: 必须是对象")
        for sub_key, sub_value in value.items():
            expected = schema.get(sub_key)
            dotted = f"config.{key}.{sub_key}"
            if expected is None:
                raise ValueError(f"{dotted}: 未知配置键")
            if not _type_ok(sub_value, expected):
                raise ValueError(f"{dotted}: 类型错误，期望 {expected}")

    llm = config.get("llm") or {}
    if "temperature" in llm and not (TEMPERATURE_MIN <= llm["temperature"] <= TEMPERATURE_MAX):
        raise ValueError(
            f"config.llm.temperature: {llm['temperature']} 超出 "
            f"{TEMPERATURE_MIN}-{TEMPERATURE_MAX} 范围"
        )
    if "max_tokens" in llm and llm["max_tokens"] > MAX_LLM_MAX_TOKENS:
        raise ValueError(
            f"config.llm.max_tokens: {llm['max_tokens']} 超过系统上限 {MAX_LLM_MAX_TOKENS}"
        )
    if "per_item_timeout_sec" in llm and llm["per_item_timeout_sec"] > MAX_PER_ITEM_TIMEOUT_SEC:
        raise ValueError(
            f"config.llm.per_item_timeout_sec: {llm['per_item_timeout_sec']} "
            f"超过系统上限 {MAX_PER_ITEM_TIMEOUT_SEC}"
        )


def _type_ok(value: Any, expected: type | tuple[type, ...]) -> bool:
    types = expected if isinstance(expected, tuple) else (expected,)
    # bool 是 int 子类，但配置中布尔与数值必须严格区分
    if isinstance(value, bool) and bool not in types:
        return False
    return isinstance(value, types)


def _validate_placeholders(mode: str, template: str) -> None:
    allowed = FILTER_PLACEHOLDERS if mode == "filter" else DISCOVER_PLACEHOLDERS
    for m in _PLACEHOLDER_RE.finditer(template or ""):
        name = m.group(1)
        if name not in allowed:
            raise ValueError(
                f"user_prompt_template: 占位符 {{{{{name}}}}} 不在 mode={mode} 的白名单内"
            )


def _reject_known_heading_lines(p: SkillMarkdownPayload) -> None:
    """导出守卫：内容中若含与已知段标题相同的行，再导入会被当作段边界截断，
    直接拒绝以保证 round-trip 无损（宁可导出失败，不写不可还原的文件）。"""
    for field_name in ("description", "system_prompt", "user_prompt_template"):
        for line in (getattr(p, field_name) or "").split("\n"):
            if _KNOWN_SECTION_RE.match(line):
                raise ValueError(
                    f"{field_name}: 内容行 {line.strip()!r} 与段标题冲突，无法无损导出"
                )


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def export_skill_markdown(skill: Any, version: Any = None) -> str:
    """导出技能为 Markdown 文本。

    两种调用形态：
    - export_skill_markdown(skill_orm, version_orm)：skill 提供 slug/name/mode/
      description，version 提供 system_prompt/user_prompt_template/config/版本号
    - export_skill_markdown(payload, version=1)：payload 自带全部内容字段，
      version 为 int（或 None，导出时省略 version 行）
    """
    payload = _coerce_payload(skill, version)
    validate_payload(payload)
    _reject_known_heading_lines(payload)

    fm_lines = [f"slug: {payload.slug}", f"name: {payload.name}", f"mode: {payload.mode}"]
    if payload.version is not None:
        fm_lines.append(f"version: {payload.version}")
    config_json = json.dumps(payload.config, ensure_ascii=False, indent=2)
    return "\n".join(
        [
            "---",
            *fm_lines,
            "---",
            "",
            "# 说明",
            payload.description,
            "",
            "## System Prompt",
            payload.system_prompt,
            "",
            "## User Prompt Template",
            payload.user_prompt_template,
            "",
            "## Config",
            "```json",
            config_json,
            "```",
            "",
        ]
    )


def _coerce_payload(skill: Any, version: Any) -> SkillMarkdownPayload:
    if version is not None and not isinstance(version, int):
        # ORM 版本对象路径
        return SkillMarkdownPayload(
            slug=skill.slug,
            name=skill.name,
            mode=skill.mode,
            description=skill.description,
            system_prompt=version.system_prompt,
            user_prompt_template=version.user_prompt_template,
            config=dict(version.config or {}),
            version=version.version,
            title=getattr(version, "title", None),
            changelog=getattr(version, "changelog", None),
        )
    # payload-like 路径：skill 自带内容字段，version 为 int/None
    return SkillMarkdownPayload(
        slug=skill.slug,
        name=skill.name,
        mode=skill.mode,
        description=skill.description,
        system_prompt=skill.system_prompt,
        user_prompt_template=skill.user_prompt_template,
        config=dict(skill.config or {}),
        version=version,
        title=getattr(skill, "title", None),
        changelog=getattr(skill, "changelog", None),
    )
