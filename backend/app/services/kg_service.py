"""知识图谱检索服务

加载 docs/agents 下的 markdown 知识图谱，按标题层级切块，
对用户查询（经语义理解后的关键词 + 原始问题）做相关性检索。
"""

import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import settings

logger = logging.getLogger(__name__)

# 相关性得分阈值：低于该值视为知识图谱中未检索到内容
_RETRIEVE_THRESHOLD = 0.12
_MAX_CHUNKS = 3
_MAX_CHUNK_TEXT_LEN = 2500

_STOPWORDS = {
    "什么", "怎么", "怎样", "如何", "请问", "一下", "告诉", "介绍", "哪些", "哪个",
    "是否", "有没有", "的", "了", "吗", "呢", "吧", "我", "你", "这", "那", "在",
    "是", "有", "和", "与", "请", "想", "知道", "了解",
    # 时间/闲聊泛词：二字滑窗分词会把它们切成高 IDF bigram，需显式排除
    "今天", "今日", "昨天", "昨日", "明天", "现在", "天气",
}

# 同义词/缩写映射——对 LLM 提取的关键词做语义扩展，弥补纯字面匹配的召回缺口
_SYNONYMS: dict[str, list[str]] = {
    "勾稽": ["校验", "核对", "比对", "reconciliation"],
    "校验": ["勾稽", "核对", "比对"],
    "提取": ["抽取", "extract"],
    "抽取": ["提取", "extract"],
    "审核": ["审查", "检查", "audit"],
    "规则": ["规则引擎", "rule"],
    "通道": ["channel"],
    "工作台": ["workbench"],
    "报表": ["报告", "report"],
    "报告": ["报表", "report"],
    "附注": ["备注", "注释", "note"],
    "净值": ["净资产", "netvalue"],
    "净资产": ["净值", "netvalue"],
    "基金": ["fund"],
    "问题": ["issue", "缺陷"],
    "严重": ["danger", "高危"],
    "警告": ["warning", "告警"],
    "提示": ["info", "提醒"],
    "跳过": ["skip", "忽略"],
    "UFA": ["统一字段地址", "unifiedfield"],
    "流水线": ["管线", "pipeline"],
}


def _expand_keywords(keywords: list[str]) -> list[str]:
    """对关键词做同义词扩展，弥补纯字面匹配的语义召回缺口。"""
    expanded = list(keywords)
    for kw in keywords:
        for key, syns in _SYNONYMS.items():
            if key in kw:
                expanded.extend(syns)
    return expanded


@dataclass
class KGChunk:
    source: str       # 文件名，如 business-flows.md
    heading: str      # 所属标题路径，如 "2. A / B / U / C 四审核通道"
    text: str         #  chunk 正文（含标题）
    tokens: set = field(default_factory=set)


def _tokenize(text: str) -> set[str]:
    """中文友好的轻量分词：英文/数字单词 + 中文二字/三字滑窗。"""
    text = text.lower()
    tokens = set(re.findall(r"[a-z0-9_]{2,}", text))
    han = re.findall(r"[一-鿿]+", text)
    for seg in han:
        for n in (2, 3):
            for i in range(len(seg) - n + 1):
                tokens.add(seg[i:i + n])
    return tokens


def _split_markdown(path: Path) -> list[KGChunk]:
    """按 markdown 标题切块，标题行并入块文本以保留语义。"""
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as e:
        logger.warning("KG 文件读取失败 %s: %s", path, e)
        return []

    chunks: list[KGChunk] = []
    heading_re = re.compile(r"^(#{1,3})\s+(.*)$")
    current_heading = path.stem
    buf: list[str] = []

    def flush():
        text = "\n".join(buf).strip()
        if not text:
            return
        chunk = KGChunk(
            source=path.name,
            heading=current_heading,
            text=text[:_MAX_CHUNK_TEXT_LEN],
        )
        chunk.tokens = _tokenize(chunk.heading + "\n" + chunk.text)
        chunks.append(chunk)

    for line in content.splitlines():
        m = heading_re.match(line)
        if m:
            flush()
            buf = []
            current_heading = m.group(2).strip()
            buf.append(line)
        else:
            buf.append(line)
    flush()
    return chunks


_cache: dict[str, object] = {"dir": None, "mtime": 0.0, "chunks": []}


def get_kg_dir() -> Path:
    return Path(settings.KG_DOCS_DIR) if settings.KG_DOCS_DIR else settings.repo_root / "docs" / "agents"


def load_kg_chunks(force: bool = False) -> list[KGChunk]:
    """加载知识图谱块，按目录 mtime 缓存（文件增删后自动失效）。"""
    kg_dir = get_kg_dir()
    if not kg_dir.is_dir():
        logger.warning("知识图谱目录不存在: %s", kg_dir)
        return []

    try:
        mtime = max((f.stat().st_mtime for f in kg_dir.glob("*.md")), default=0.0)
    except OSError:
        mtime = 0.0

    if not force and _cache["dir"] == str(kg_dir) and _cache["mtime"] == mtime:
        return _cache["chunks"]  # type: ignore[return-value]

    chunks: list[KGChunk] = []
    for f in sorted(kg_dir.glob("*.md")):
        chunks.extend(_split_markdown(f))

    _cache.update({"dir": str(kg_dir), "mtime": mtime, "chunks": chunks})
    logger.info("知识图谱加载完成: %s, %d 块", kg_dir, len(chunks))
    return chunks


def _idf_map(chunks: list[KGChunk]) -> dict[str, float]:
    """token → IDF（跨块文档频率），用于区分度加权。"""
    df: dict[str, int] = {}
    for c in chunks:
        for t in c.tokens:
            df[t] = df.get(t, 0) + 1
    n = len(chunks)
    return {t: math.log((n + 1) / (d + 1)) + 1.0 for t, d in df.items()}


def retrieve(
    message: str,
    keywords: list[str] | None = None,
    top_k: int = _MAX_CHUNKS,
    threshold: float = _RETRIEVE_THRESHOLD,
) -> list[KGChunk]:
    """检索与查询最相关的知识图谱块。

    得分 = 命中 token 的 IDF 加权和 / 查询中存在于语料的 token 的 IDF 总和
    （语料外 token 不参与，避免无效分词稀释得分），标题命中加倍，
    LLM 提取的关键词命中额外加分。低于 threshold 的块被丢弃。
    """
    chunks = load_kg_chunks()
    if not chunks:
        return []

    idf = _idf_map(chunks)
    query_tokens = {t for t in _tokenize(message) if t not in _STOPWORDS}
    kw_tokens: set[str] = set()
    for kw in _expand_keywords(keywords or []):
        kw_tokens |= _tokenize(kw)
    kw_tokens -= _STOPWORDS

    # 仅保留语料中存在的查询 token；全部不在语料 → 未命中
    effective = {t for t in (query_tokens | kw_tokens) if t in idf}
    if not effective:
        return []
    total_w = sum(idf[t] for t in effective)

    scored: list[tuple[float, KGChunk]] = []
    for chunk in chunks:
        hits = effective & chunk.tokens
        if not hits:
            continue
        heading_hits = _tokenize(chunk.heading) & hits
        score = sum(idf[t] for t in hits) / total_w
        score += sum(idf[t] for t in heading_hits) / total_w  # 标题命中加倍
        score += 0.05 * len(hits & kw_tokens)                 # 关键词命中加成
        if score >= threshold:
            scored.append((score, chunk))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:top_k]]


def format_kg_context(chunks: list[KGChunk]) -> str:
    """将检索结果格式化为注入 prompt 的文本。"""
    parts = []
    for c in chunks:
        parts.append(f"### 来源：{c.source} · {c.heading}\n{c.text}")
    return "\n\n---\n\n".join(parts)
