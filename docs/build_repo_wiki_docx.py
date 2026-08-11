#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 .qoder/repowiki 内容生成为 Word 版仓库 Wiki 文档。

用法：
    python3 docs/build_repo_wiki_docx.py [--no-images]

流程：
1. 遍历 .qoder/repowiki/zh/content/ 章节树（225 篇 Markdown），按章节顺序合并；
   剥离 <cite> 引用块、文内目录、文末「章节来源」引用清单，统一标题层级。
2. 遍历 .qoder/repowiki/knowledge/zh/ 知识卡片（98 篇）作为附录。
3. Mermaid 图默认每篇文档仅渲染首图（mermaid.ink 在线渲染为 PNG 内嵌），
   其余保留 Mermaid 源码块；--all-images 全量渲染（耗时长、文件大）；
   --no-images 全部退化为代码块。
4. 调用 pandoc 输出 .docx，并用 python-docx 注入带页码的 TOC 域、设置中文字体。

输出：docs/定期报告数字员工-仓库Wiki.docx
依赖：pandoc ≥ 3、python-docx（backend/requirements-lock.txt 已含）。
"""

import argparse
import base64
import concurrent.futures
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WIKI = REPO / ".qoder" / "repowiki"
CONTENT = WIKI / "zh" / "content"
KNOWLEDGE = WIKI / "knowledge" / "zh"
META = WIKI / "zh" / "meta" / "repowiki-metadata.json"
OUTPUT = REPO / "docs" / "定期报告数字员工-仓库Wiki.docx"
TMP_DIR = REPO / "docs" / ".wiki_build_tmp"

RENDER_IMAGES = True   # --no-images 关闭
RENDER_ALL = False     # --all-images 开启：每篇全部渲染（默认仅首图）
IMG_WORKERS = 6

# 顶层章节阅读顺序
CHAPTER_ORDER = [
    "项目概述",
    "快速开始.md",
    "架构设计",
    "核心业务逻辑",
    "后端API参考",
    "数据库设计",
    "前端组件架构",
    "安全与认证",
    "部署与运维",
    "监控与可观测性",
    "测试策略.md",
    "故障排除与FAQ.md",
    "开发指南.md",
    "扩展开发",
]

# 知识卡片内单模块卡片的呈现顺序
CARD_ORDER = ["概述.md", "技术栈.md", "架构设计.md", "编码规范.md", "特殊配置与命令.md"]

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
CITE_RE = re.compile(r"\n?<cite>.*?</cite>\n?", re.S)
SOURCE_TAIL_RE = re.compile(
    r"\n+章节来源\n(?:\s*-\s*\[[^\]]*\]\(file://[^)]*\)\s*\n?)+\s*$"
)


def load_catalog_hints():
    """从元数据读取 wiki_item 标题 → catalog 描述（slug）映射，用于同级排序提示。"""
    try:
        with open(META, encoding="utf-8") as f:
            data = json.load(f)
        cats = {c["id"]: (c.get("description") or "") for c in data.get("wiki_catalogs", [])}
        hints = {}
        for item in data.get("wiki_items", []):
            title = (item.get("title") or "").strip()
            desc = cats.get(item.get("catalog_id"), "")
            if title:
                hints[title] = desc
        return hints
    except Exception:
        return {}


def dir_sort_key(name: str, hints: dict):
    """目录排序键：目录同名 md 的描述 slug 优先，其次中文名，最后英文/其他。"""
    slug = hints.get(name, "")
    if slug:
        return (0, slug)
    if re.match(r"[\u4e00-\u9fff（）() ]", name):
        return (1, name)
    return (2, name.lower())


def leaf_sort_key(path: Path, hints: dict):
    """叶子文件排序：与所在目录同名的总览文档排最前，其余按 slug/名称。"""
    stem = path.stem
    if stem == path.parent.name:
        return (0, "")
    slug = hints.get(stem, "")
    if slug:
        return (1, slug)
    if re.match(r"[\u4e00-\u9fff（）() ：\-]", stem):
        return (2, stem)
    return (3, stem.lower())


# ---------------------------------------------------------------- mermaid 渲染

_PNG_CACHE = {}  # code hash -> (本地路径 或 None)


def _shrink_png(png: bytes) -> bytes:
    """限制图片宽度上限，减小 docx 体积；失败时返回原图。"""
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(png))
        if img.width > 1600:
            ratio = 1600 / img.width
            img = img.resize((1600, int(img.height * ratio)), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return png


def fetch_mermaid_png(code: str) -> bytes:
    """渲染 mermaid → PNG：优先 mermaid.ink GET，失败回退 Kroki POST。"""
    b64 = base64.urlsafe_b64encode(code.encode("utf-8")).decode("ascii")
    url = f"https://mermaid.ink/img/{b64}?type=png&bgColor=white"
    if len(url) <= 7000:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "repo-wiki-builder/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                png = resp.read()
            if png:
                return _shrink_png(png)
        except Exception:  # noqa: BLE001
            pass
    req = urllib.request.Request(
        "https://kroki.io/mermaid/png", data=code.encode("utf-8"),
        headers={"Content-Type": "text/plain", "User-Agent": "repo-wiki-builder/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        png = resp.read()
    return _shrink_png(png)


def render_pending_images(pending: dict):
    """并发渲染收集到的 mermaid 图（按 code 去重），结果写入 _PNG_CACHE。"""
    if not pending:
        return

    def _one(item):
        key, code = item
        cached = TMP_DIR / f"mermaid_{key}.png"
        if cached.exists() and cached.stat().st_size > 0:
            return key, cached.read_bytes()
        for attempt in range(3):
            try:
                png = fetch_mermaid_png(code)
                if png:
                    return key, png
            except Exception:  # noqa: BLE001
                pass
        return key, None

    print(f"→ 渲染 Mermaid 图 {len(pending)} 张（并发 {IMG_WORKERS}）…")
    with concurrent.futures.ThreadPoolExecutor(max_workers=IMG_WORKERS) as pool:
        for i, (key, png) in enumerate(pool.map(_one, pending.items()), 1):
            if png:
                out = TMP_DIR / f"mermaid_{key}.png"
                out.write_bytes(png)
                _PNG_CACHE[key] = out
            else:
                _PNG_CACHE[key] = None
            if i % 25 == 0 or i == len(pending):
                print(f"  进度 {i}/{len(pending)}")


MERMAID_FENCE_RE = re.compile(r"```mermaid\n(.*?)```", re.S)


def replace_mermaid(text: str, doc_counter: list, global_counter: list) -> str:
    """替换 mermaid 块：按策略渲染首图/全部/全部不渲染。

    doc_counter: [本篇已渲染数, 本篇降级块序号]
    global_counter: [全局块序号]，用于降级块编号。
    """
    def _sub(m):
        global_counter[0] += 1
        code = m.group(1).strip()
        render = RENDER_IMAGES and (RENDER_ALL or doc_counter[0] == 0)
        if render:
            doc_counter[0] += 1
            key = hashlib.md5(code.encode("utf-8")).hexdigest()[:12]
            img = _PNG_CACHE.get(key)
            if img is not None:
                return f"![架构图]({img})\n"
        doc_counter[1] += 1
        return f"> 架构图 {global_counter[0]}（Mermaid 源码，可用 Mermaid 工具渲染查看）\n\n```text\n{code}\n```\n"
    return MERMAID_FENCE_RE.sub(_sub, text)


# ---------------------------------------------------------------- markdown 清洗

def strip_internal_toc(lines: list) -> list:
    """删除文内「目录」小节（## 目录 后紧跟的有序列表）。"""
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if line.strip() in ("## 目录", "##目录"):
            j = i + 1
            while j < len(lines) and (
                re.match(r"^\s*\d+\.\s", lines[j]) or not lines[j].strip()
            ):
                j += 1
            i = j
            continue
        out.append(line)
        i += 1
    return out


def transform_leaf_md(text: str, counter: list) -> str:
    """清洗叶子文档：去 cite/来源、去文内目录、mermaid 替换、标题层级 +1。"""
    text = CITE_RE.sub("\n", text)
    text = SOURCE_TAIL_RE.sub("", text)
    lines = strip_internal_toc(text.splitlines())
    text = "\n".join(lines)
    text = replace_mermaid(text, [0, 0], counter)
    out = []
    for line in text.splitlines():
        m = HEADING_RE.match(line)
        if m:
            out.append("#" * min(len(m.group(1)) + 1, 6) + " " + m.group(2))
        else:
            out.append(line)
    return "\n".join(out).strip()


def strip_first_heading(body: str) -> str:
    """去掉正文首个标题行（总览文档标题与章节标题重复）。"""
    lines = body.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and HEADING_RE.match(lines[i]):
        lines = lines[i + 1:]
    return "\n".join(lines).strip()


# ---------------------------------------------------------------- 文档树遍历

def collect_parts(hints: dict):
    """按章节顺序遍历 content 树，返回 [(kind, title, body_md), ...]。"""
    parts = []
    counter = [0]
    names = list(CHAPTER_ORDER)
    # 兜底：纳入 CHAPTER_ORDER 未列出的顶层项
    for entry in sorted(CONTENT.iterdir()):
        if entry.name not in names and not entry.name.startswith("."):
            names.append(entry.name)

    def walk_dir(d: Path, depth: int):
        subdirs = sorted(
            [p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")],
            key=lambda p: dir_sort_key(p.name, hints),
        )
        mds = sorted(
            [p for p in d.iterdir() if p.suffix == ".md"],
            key=lambda p: leaf_sort_key(p, hints),
        )
        for md in mds:
            body = transform_leaf_md(md.read_text(encoding="utf-8"), counter)
            if md.stem == d.name:
                # 目录同名总览文档：去掉重复标题后作为章节引言
                parts.append(("overview_body", 0, strip_first_heading(body)))
            else:
                parts.append(("leaf", md.stem, body))
        for sub in subdirs:
            parts.append(("heading", depth, sub.name))
            walk_dir(sub, depth + 1)

    for name in names:
        entry = CONTENT / name
        if not entry.exists():
            print(f"  ! 跳过不存在的顶层项：{name}", file=sys.stderr)
            continue
        chapter = name[:-3] if name.endswith(".md") else name
        parts.append(("chapter", 1, chapter))
        if entry.is_file():
            body = transform_leaf_md(entry.read_text(encoding="utf-8"), counter)
            parts.append(("overview_body", 0, strip_first_heading(body)))
        else:
            walk_dir(entry, 2)
    return parts, counter[0]


def collect_knowledge(counter_start: int):
    """遍历 knowledge 卡片树，返回 (parts, 图片计数)。"""
    parts = [("chapter", 1, "附录：项目知识卡片")]
    parts.append(("body", "", (
        "以下内容导出自仓库知识库（`.qoder/repowiki/knowledge/`），"
        "按模块组织的知识卡片描述各模块的边界、职责、技术栈、架构设计与编码规范。"
    )))
    counter = [counter_start]

    def emit_card(md: Path, depth: int):
        parts.append(("heading", min(depth, 5), md.stem))
        body = transform_leaf_md(md.read_text(encoding="utf-8"), counter)
        # 卡片正文首行通常是与文件名相同的标题，去掉以免重复
        lines = body.splitlines()
        while lines and not lines[0].strip():
            lines.pop(0)
        if lines:
            m = HEADING_RE.match(lines[0])
            if m and m.group(2).strip() == md.stem:
                lines = lines[1:]
        parts.append(("body", "", "\n".join(lines).strip()))

    def walk_module(d: Path, depth: int):
        cards = sorted(
            [p for p in d.iterdir() if p.suffix == ".md"],
            key=lambda p: (CARD_ORDER.index(p.name)
                           if p.name in CARD_ORDER else len(CARD_ORDER), p.name),
        )
        for md in cards:
            emit_card(md, depth)
        subs = sorted(
            [p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")],
            key=lambda p: p.name,
        )
        for sub in subs:
            parts.append(("heading", min(depth, 5), sub.name))
            walk_module(sub, depth + 1)

    # 顶层：独立知识卡（目录名 == 卡片名）+ 模块树
    module_dirs = []
    for entry in sorted(KNOWLEDGE.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.name.endswith(".yaml"):
            continue
        if entry.is_dir() and not list(entry.rglob("*.md")):
            continue  # 跳过空目录
        if entry.is_dir() and (entry / "_module.yaml").exists():
            module_dirs.append(entry)
            continue
        if entry.is_dir():
            cards = list(entry.glob("*.md"))
            if len(cards) == 1 and cards[0].stem == entry.name:
                emit_card(cards[0], 2)
                continue
        # 其余情况按目录整体处理
        if entry.is_dir():
            parts.append(("heading", 2, entry.name))
            walk_module(entry, 3)

    # 模块树（根模块卡片）放最后，层级从 H2 起
    for md_dir in module_dirs:
        parts.append(("heading", 2, md_dir.name))
        walk_module(md_dir, 3)
    return parts, counter[0]


# ---------------------------------------------------------------- 组装与转换

def collect_pending_images() -> dict:
    """预扫描所有 md，收集待渲染的 mermaid 图（默认每篇首图，--all-images 全部）。"""
    if not RENDER_IMAGES:
        return {}
    pending = {}
    md_files = list(CONTENT.rglob("*.md")) + list(KNOWLEDGE.rglob("*.md"))
    for md in md_files:
        try:
            text = md.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        blocks = MERMAID_FENCE_RE.findall(text)
        if not blocks:
            continue
        chosen = blocks if RENDER_ALL else blocks[:1]
        for code in chosen:
            code = code.strip()
            key = hashlib.md5(code.encode("utf-8")).hexdigest()[:12]
            pending.setdefault(key, code)
    return pending


def load_overview() -> str:
    try:
        with open(META, encoding="utf-8") as f:
            data = json.load(f)
        content = data.get("wiki_overview", {}).get("content", "")
        if content and not content.startswith("WikiEncrypted"):
            return content
    except Exception:
        pass
    return ""


LUA_FILTER = r"""
-- 兜底：未被 Python 侧处理的 mermaid 块转为提示文字
function CodeBlock(el)
  if el.classes and el.classes[1] == "mermaid" then
    return pandoc.Para({pandoc.Str("（Mermaid 架构图，请参见对应 Markdown 源文件）")})
  end
  return nil
end
"""


def build_docx(parts):
    if shutil.which("pandoc") is None:
        sys.exit("错误：未找到 pandoc，请先安装（brew install pandoc）。")
    try:
        import docx  # noqa: F401
    except ImportError:
        sys.exit("错误：缺少 python-docx，请执行 pip install python-docx。")

    TMP_DIR.mkdir(parents=True, exist_ok=True)

    # 1. 组装合并 Markdown
    chunks = []
    for part in parts:
        kind = part[0]
        if kind == "chapter":
            chunks.append(f"\n\n# {part[2]}\n")
        elif kind == "heading":
            chunks.append(f"\n\n{'#' * part[1]} {part[2]}\n")
        elif kind == "overview_body":
            chunks.append(f"\n\n{part[2]}\n")
        elif kind == "leaf":
            chunks.append(f"\n\n## {part[1]}\n\n{part[2]}\n")
        elif kind == "body":
            chunks.append(f"\n\n{part[2]}\n")
    merged_md = "".join(chunks).strip() + "\n"

    md_path = TMP_DIR / "merged_wiki.md"
    md_path.write_text(merged_md, encoding="utf-8")
    lua_path = TMP_DIR / "mermaid.lua"
    lua_path.write_text(LUA_FILTER, encoding="utf-8")

    # 2. 封面与元数据
    overview = load_overview()
    cover_lines = [
        "---",
        'title: "定期报告数字员工 — 仓库 Wiki"',
        'subtitle: "基于 .qoder/repowiki 自动汇编（含项目概述、架构设计、API 参考、部署运维与知识卡片）"',
        'date: "生成日期：' + __import__("datetime").date.today().isoformat() + '"',
        "toc: true",
        "toc-depth: 3",
        "number-sections: false",
        "---",
        "",
    ]
    if overview:
        cover_lines += ["", "## Wiki 总览", "", overview, ""]
    cover_md = "\n".join(cover_lines)
    cover_path = TMP_DIR / "cover.md"
    cover_path.write_text(cover_md, encoding="utf-8")

    # 3. pandoc → docx（先写临时文件再替换，避免目标被占用）
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = TMP_DIR / "output.docx"
    if tmp_output.exists():
        tmp_output.unlink()
    cmd = [
        "pandoc", str(cover_path), str(md_path),
        "-f", "gfm+pipe_tables",
        "-t", "docx",
        "--toc", "--toc-depth=3",
        "--resource-path", str(TMP_DIR),
        "--syntax-highlighting=tango",
        f"--lua-filter={lua_path}",
        "-o", str(tmp_output),
    ]
    img_count = len([p for p in TMP_DIR.glob("mermaid_*.png")])
    print(f"→ pandoc 转换中（合并文档 {len(merged_md) // 1024} KB，内嵌图片 {img_count} 张）…")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        sys.exit(f"错误：pandoc 退出码 {proc.returncode}")
    if proc.stderr.strip():
        print(proc.stderr[:2000], file=sys.stderr)
    shutil.move(str(tmp_output), str(OUTPUT))

    # 4. python-docx 后处理：TOC 域 + 中文字体
    postprocess_docx()
    print(f"✓ 已生成：{OUTPUT}")
    print(f"  （Word 中首次打开若提示更新域，选“是”即可生成带页码的目录）")


def postprocess_docx():
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    doc = docx.Document(str(OUTPUT))

    # Normal 样式中文字体
    def set_cjk(style_name: str, ascii_font: str, cjk_font: str, size=None):
        try:
            style = doc.styles[style_name]
        except KeyError:
            return
        style.font.name = ascii_font
        if size:
            style.font.size = Pt(size)
        rpr = style.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        rfonts.set(qn("w:ascii"), ascii_font)
        rfonts.set(qn("w:hAnsi"), ascii_font)
        rfonts.set(qn("w:eastAsia"), cjk_font)

    set_cjk("Normal", "Calibri", "Microsoft YaHei", 10.5)
    set_cjk("Source Code", "Consolas", "Microsoft YaHei", 9)

    # 找到 pandoc 生成的 TOC 标题段落，替换为 TOC 域
    for i, para in enumerate(doc.paragraphs):
        if para.style.name.startswith("TOC Heading") or (
            para.text.strip() == "目录" and para.style.name.startswith("Heading")
        ):
            para.text = "目录"
            para.style = doc.styles["Heading 1"] if para.style.name.startswith("Heading") else para.style
            anchor = para._element
            break
    else:
        anchor = doc.paragraphs[0]._element

    toc_para = OxmlElement("w:p")
    run = OxmlElement("w:r")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = r'TOC \o "1-3" \h \z \u'
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_hint = OxmlElement("w:t")
    fld_hint.text = "（右键此处 → 更新域，即可生成带页码的目录）"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run.append(fld_begin)
    run.append(instr)
    run.append(fld_sep)
    t_run = OxmlElement("w:r")
    t_run.append(fld_hint)
    run.append(fld_end)
    toc_para.append(run)

    # 删除 pandoc 生成的静态 TOC 条目段落（TOC 1/2/3 样式）
    toc_entry_styles = {"TOC 1", "TOC 2", "TOC 3", "目录"}
    removed = 0
    for para in list(doc.paragraphs):
        if para.style.name in toc_entry_styles and para.text.strip():
            if para.text.strip() == "目录":
                continue
            para._element.getparent().remove(para._element)
            removed += 1
    anchor.addnext(toc_para)

    doc.save(str(OUTPUT))
    print(f"  后处理：移除静态目录条目 {removed} 条，已注入 TOC 域。")


def main():
    global RENDER_IMAGES, RENDER_ALL
    parser = argparse.ArgumentParser(description="生成 Word 版仓库 Wiki")
    parser.add_argument("--no-images", action="store_true",
                        help="不渲染 Mermaid 图（离线快速模式，图表退化为代码块）")
    parser.add_argument("--all-images", action="store_true",
                        help="渲染每篇文档的全部 Mermaid 图（默认仅首图；耗时长、文件大）")
    args = parser.parse_args()
    RENDER_IMAGES = not args.no_images
    RENDER_ALL = args.all_images

    if not CONTENT.exists():
        sys.exit(f"错误：repowiki 内容目录不存在：{CONTENT}")

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    pending = collect_pending_images()
    if pending:
        render_pending_images(pending)
        ok = sum(1 for v in _PNG_CACHE.values() if v)
        print(f"  渲染完成：成功 {ok}/{len(pending)}")

    hints = load_catalog_hints()
    print("→ 汇编 Wiki 章节树（zh/content）…")
    parts, _cnt = collect_parts(hints)
    print(f"  章节部分 {len(parts)} 块")

    print("→ 汇编知识卡片附录（knowledge/zh）…")
    kparts, _cnt = collect_knowledge(_cnt)
    parts.extend(kparts)
    print(f"  附录部分 {len(kparts)} 块")

    build_docx(parts)


if __name__ == "__main__":
    main()
