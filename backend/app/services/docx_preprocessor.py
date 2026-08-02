"""
Word 文档预处理 — 简化版

Word 文档结构化程度高，无需 PDF 的跨行合并/去噪声等复杂处理。
直接利用 docx_parser 提供的段落/章节结构，生成 Stage4Output 格式，
与 PDF pipeline 对齐，可无缝接入下游 extraction + rules_engine。

与 preprocessor.py 的关系：
  - PDF → preprocessor.py（5阶段管道）
  - Word → docx_preprocessor.py（简化管道，跳过 Stage 1/2）
"""

import re
from .preprocessor import (
    LogicalParagraph,
    Section,
    StructuredSection,
    Stage4Output,
    SECTION_PATTERNS,
)
from .docx_parser import parse_docx


def preprocess_docx(file_path: str, report_id: str = "") -> Stage4Output:
    """
    Word 文档预处理：解析 → 章节结构化

    跳过 PDF 的 Stage1(去噪声)和 Stage2(跨行合并)，
    直接利用 Word 段落结构进行章节切分和结构化输出。
    """
    parse_result = parse_docx(file_path)

    # 将 docx 段落转为 LogicalParagraph（复用 preprocessor 的数据模型）
    paragraphs = []
    char_offset = 0
    for i, para in enumerate(parse_result.get("paragraphs", [])):
        text = para.get("text", "")
        p = LogicalParagraph(
            id=f"p{i}",
            text=text,
            source_lines=[para.get("line_index", i)],
            page_number=1,
            start_offset=char_offset,
            end_offset=char_offset + len(text),
        )
        paragraphs.append(p)
        char_offset += len(text) + 1

    # 章节切分：优先使用 Word 样式识别的章节，回退到正则匹配
    sections = _build_sections_from_docx(parse_result, paragraphs)

    # 结构化输出
    return _build_stage4_output(paragraphs, sections, report_id, parse_result)


def preprocess_docx_parse_result(parse_result: dict, report_id: str = "") -> Stage4Output:
    """
    从已解析的 docx 结果生成 Stage4Output（避免重复解析文件）
    """
    paragraphs = []
    char_offset = 0
    for i, para in enumerate(parse_result.get("paragraphs", [])):
        text = para.get("text", "")
        p = LogicalParagraph(
            id=f"p{i}",
            text=text,
            source_lines=[para.get("line_index", i)],
            page_number=1,
            start_offset=char_offset,
            end_offset=char_offset + len(text),
        )
        paragraphs.append(p)
        char_offset += len(text) + 1

    sections = _build_sections_from_docx(parse_result, paragraphs)
    return _build_stage4_output(paragraphs, sections, report_id, parse_result)


def _build_sections_from_docx(parse_result: dict, paragraphs: list[LogicalParagraph]) -> list:
    """利用 Word 样式识别的章节构建 Section 列表"""
    docx_sections = parse_result.get("sections", [])

    # 仅当 Word 样式识别到多个有意义的章节时使用
    if docx_sections and len(docx_sections) > 1:
        sections = []
        for sec in docx_sections:
            sections.append(Section(
                id=sec["id"],
                title=sec["title"],
                level=sec["level"],
                parent_id=sec.get("parent_id"),
                page_number=1,
                line_index=sec.get("line_index"),
            ))
        return sections

    # 回退：用正则从段落文本中识别章节标题
    # 基金报告常见格式：§1重要提示、3.1主要财务指标、一、重要提示、（一）主要财务指标
    FUND_SECTION_PATTERNS = [
        # §N + 中文标题（一级章节）
        re.compile(r"^§\d+\s*[\u4e00-\u9fff]"),
        # 第N节/部分/章 + 中文标题
        re.compile(r"^第\s*[一二三四五六七八九十\d]+\s*[节部分章]\s*[\u4e00-\u9fff]?"),
        # 中文一级序号：一、二、三…
        re.compile(r"^[一二三四五六七八九十]+[、.．]\s*[\u4e00-\u9fff]"),
        # 中文二级序号：（一）（二）…
        re.compile(r"^[（(][一二三四五六七八九十]+[)）]\s*[\u4e00-\u9fff]"),
        # N.N(.N)... + 中文标题（二级/三级，如 "3.1主要财务指标"）
        re.compile(r"^\d+(?:\.\d+){0,2}\s*[、.．]?\s*[\u4e00-\u9fff]"),
    ]

    sections = []
    for para_idx, para in enumerate(paragraphs):
        text = para.text.strip()
        if not text:
            continue

        is_section = False
        level = 1

        # 先尝试基金报告特有格式
        for pat_idx, pattern in enumerate(FUND_SECTION_PATTERNS):
            m = pattern.match(text)
            if m:
                is_section = True
                if pat_idx == 0:
                    level = 1  # §N → 一级
                elif pat_idx == 1:
                    level = 2  # N.N → 二级
                elif pat_idx == 2:
                    level = 3  # N.N.N → 三级
                break

        # 再尝试通用 SECTION_PATTERNS
        if not is_section:
            for pattern in SECTION_PATTERNS:
                m = pattern.match(text)
                if m:
                    is_section = True
                    if re.match(r"^\d+\.\d+\.\d+", text):
                        level = 3
                    elif re.match(r"^\d+\.\d+", text):
                        level = 2
                    break

        if is_section:
            # 截取标题（去掉过长的正文内容，只保留前80字符）
            title = text[:80].split("\n")[0].split("\t")[0].strip()
            # 根据匹配到的模式推断更合理的层级
            if re.match(r"^[一二三四五六七八九十]+[、.．]", text):
                level = 1
            elif re.match(r"^[（(][一二三四五六七八九十]+[)）]", text):
                level = 2
            elif re.match(r"^第\s*[一二三四五六七八九十\d]+\s*[节部分章]", text):
                level = 1
            elif re.match(r"^§\d+", text):
                level = 1
            elif re.match(r"^\d+\.\d+\.\d+", text):
                level = 3
            elif re.match(r"^\d+\.\d+", text):
                level = 2
            sec_id = f"sec{len(sections) + 1}"
            sections.append(Section(
                id=sec_id,
                title=title,
                level=level,
                parent_id=None,
                page_number=1,
                line_index=para_idx,
            ))

    # 未识别到任何章节
    if not sections and paragraphs:
        sections.append(Section(
            id="sec1",
            title="全文",
            level=1,
            parent_id=None,
            page_number=1,
        ))

    # 建立父子关系
    parent_stack = []
    for sec in sections:
        while parent_stack and parent_stack[-1].level >= sec.level:
            parent_stack.pop()
        if parent_stack:
            sec.parent_id = parent_stack[-1].id
            parent_stack[-1].children_ids.append(sec.id)
        parent_stack.append(sec)

    return sections


def _build_stage4_output(
    paragraphs: list[LogicalParagraph],
    sections: list,
    report_id: str,
    parse_result: dict,
) -> Stage4Output:
    """构建 Stage4Output，将段落分配到章节"""

    # 章节标题对应的段落索引
    # 优先使用 line_index（来自 _identify_sections / 回退正则识别，直接对应段落位置），
    # 跳过文本匹配 — 章节标题带 display_number（如 "§1"）而段落文本不带，
    # 文本匹配易被目录页同名字段劫持或完全失败，导致章节错位 / 顺序颠倒。
    section_para_indices = {}
    for sec in sections:
        if sec.line_index is not None and 0 <= sec.line_index < len(paragraphs):
            section_para_indices[sec.id] = sec.line_index

    # 对没有 line_index 的章节，回退到文本匹配
    unmatched = [s for s in sections if s.id not in section_para_indices]
    if unmatched:
        for i, para in enumerate(paragraphs):
            text = para.text.strip()
            if not text:
                continue
            for sec in unmatched:
                if sec.id in section_para_indices:
                    continue  # 已匹配
                title = sec.title.strip()
                if text == title or text.startswith(title):
                    section_para_indices[sec.id] = i
                    break

    if not section_para_indices and sections:
        chunk_size = max(1, len(paragraphs) // len(sections))
        for i, sec in enumerate(sections):
            section_para_indices[sec.id] = i * chunk_size

    # 如果第一个章节标题之前有正文（封面、日期、免责声明等），
    # 将其归入一个合成的“封面”章节，避免前置内容丢失。
    first_heading_idx = min(section_para_indices.values()) if section_para_indices else 0
    if first_heading_idx > 0:
        front_matter = Section(
            id="sec_front_matter",
            title="封面",
            level=1,
            parent_id=None,
            page_number=1,
        )
        sections = [front_matter] + list(sections)
        section_para_indices[front_matter.id] = -1

    sorted_sections = sorted(sections, key=lambda s: section_para_indices.get(s.id, 0))

    # 尝试从目录条目提取编号，用于丰富章节标题
    toc_title_map = _extract_toc_title_map(parse_result, sorted_sections)

    # 对无目录编号的章节，按层级自动生成编号（季报常见无编号标题）
    auto_number_map = _auto_number_sections(sorted_sections)

    # 构建表格位置映射：根据文档 body 中表格的位置确定其属于哪个章节
    table_section_map = _map_tables_to_sections(parse_result, sorted_sections, section_para_indices)

    structured = []
    for i, sec in enumerate(sorted_sections):
        start_idx = section_para_indices.get(sec.id, 0)
        next_idx = len(paragraphs)
        if i + 1 < len(sorted_sections):
            next_idx = section_para_indices.get(sorted_sections[i + 1].id, len(paragraphs))

        if start_idx < 0:
            # 合成封面章节：包含第一个标题之前的所有段落
            sec_paras = paragraphs[:next_idx]
        else:
            sec_paras = paragraphs[start_idx + 1:next_idx] if start_idx + 1 < next_idx else []
        full_text = "\n".join(p.text for p in sec_paras)

        # 附加该章节内的表格数据
        table_indices = table_section_map.get(sec.id, [])
        if table_indices:
            tables_text = _format_tables(parse_result, table_indices)
            if tables_text:
                full_text += "\n\n" + tables_text

        page_start = sec_paras[0].page_number if sec_paras else 1
        page_end = sec_paras[-1].page_number if sec_paras else 1
        char_start = sec_paras[0].start_offset if sec_paras else 0
        char_end = sec_paras[-1].end_offset if sec_paras else 0

        # 使用目录编号丰富标题；无目录编号时自动按层级生成编号
        enriched_title = toc_title_map.get(sec.id, auto_number_map.get(sec.id, sec.title))

        structured.append(StructuredSection(
            id=sec.id,
            title=enriched_title,
            level=sec.level,
            parent_id=sec.parent_id,
            paragraphs=sec_paras,
            full_text=full_text,
            page_range=(page_start, page_end),
            char_range=(char_start, char_end),
        ))

    return Stage4Output(
        report_id=report_id,
        sections=structured,
        metadata={
            "total_sections": len(structured),
            "total_paragraphs": len(paragraphs),
            "total_chars": sum(len(p.text) for p in paragraphs),
            "total_tables": len(parse_result.get("tables", [])),
            "source_format": "docx",
        },
    )


def _extract_toc_title_map(parse_result: dict, sections: list) -> dict[str, str]:
    """
    从 Word 目录（TOC）段落中提取编号，建立 section.id -> 编号标题 的映射。

    基金年度报告通常把章节编号只写在目录条目里（如“§1 重要提示及目录\t2”），
    而正文标题段落（XBRLTitle1/2）只保留标题文本。本函数在保留正文匹配稳定性的
    前提下，用目录信息回填编号，使文档树能显示“§1 重要提示及目录”。

    季报、中报可能采用中文序号（“一、重要提示”）或空格分隔页码，这里一并兼容。
    """
    def _toc_level(number: str) -> int:
        """由编号推断层级：§N→1, 一、→1, （一）→2, N.N→2, N.N.N→3"""
        number = number.strip()
        if number.startswith("§"):
            return 1
        if re.match(r"^[一二三四五六七八九十]+[、.．]", number):
            return 1
        if re.match(r"^[（(][一二三四五六七八九十]+[)）]", number):
            return 2
        if re.match(r"^第\s*[一二三四五六七八九十\d]+\s*[节部分章]", number):
            return 1
        return number.count(".") + 1

    # 1. 收集目录候选条目
    toc_entries: list[dict] = []
    for para in parse_result.get("paragraphs", []):
        text = para.get("text", "").strip()
        style = para.get("style", "")
        if not text:
            continue

        # 支持制表符或 2 个以上空格作为分隔符
        parts = re.split(r"\t|\s{2,}", text)
        if len(parts) < 2:
            continue
        title_part = parts[0].strip()
        page_part = parts[-1].strip()
        if not title_part or not page_part:
            continue

        # 目录条目标题部分支持多种编号：§N、N.N、N.N.N、一、（一）、第1节、第一节
        m = re.match(
            r"^(§\s*\d+|\d+(?:\.\d+)*\s*[、.．]?|[（(][一二三四五六七八九十]+[)）][、.．]?|[一二三四五六七八九十]+[、.．]|第\s*[一二三四五六七八九十\d]+\s*[节部分章])\s*(.+)$",
            title_part,
        )
        if not m:
            continue

        # 样式特征：显式 toc 样式，或纯数字样式 ID（常见于中文基金报告），
        # 或标题本身以常见编号开头
        is_toc_style = (
            bool(re.search(r"toc|TOC|目录", style))
            or (style.isdigit() and len(style) <= 3)
        )
        looks_like_numbered = bool(
            re.match(r"^(§\d+|\d+(?:\.\d+)*[、.．]?|[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十]+[)）]|第[一二三四五六七八九十\d]+[节部分章])", title_part)
        )
        if not is_toc_style and not looks_like_numbered:
            continue

        toc_entries.append({
            "number": m.group(1).strip(),
            "title": m.group(2).strip(),
            "full_title": title_part,
            "level": _toc_level(m.group(1).strip()),
        })

    if not toc_entries:
        return {}

    # 2. 为每个 section 找到最佳匹配的目录条目
    title_map: dict[str, str] = {}
    for sec in sections:
        sec_title = sec.title.strip()
        best_match = None
        best_score = 0

        for entry in toc_entries:
            # 层级允许上下浮动一级，兼容季报层级较浅的情况
            if abs(entry["level"] - sec.level) > 1:
                continue

            entry_title = entry["title"]
            # 去掉目录条目可能存在的省略号后缀
            if entry_title.endswith("..."):
                entry_title = entry_title[:-3].rstrip()

            # 评分：完全匹配 > 互相开头匹配 > 一方包含另一方
            if entry_title == sec_title:
                score = 1000
            elif sec_title.startswith(entry_title) or entry_title.startswith(sec_title):
                score = 500 + min(len(entry_title), len(sec_title))
            elif entry_title in sec_title or sec_title in entry_title:
                score = 100 + min(len(entry_title), len(sec_title))
            else:
                continue

            if score > best_score:
                best_score = score
                best_match = entry

        if best_match and best_score >= 500:
            title_map[sec.id] = best_match["full_title"]

    return title_map


def _auto_number_sections(sections: list) -> dict[str, str]:
    """
    为没有目录/样式编号的章节标题自动生成层级编号。

    规则：
      - 一级：一、二、三…
      - 二级：（一）（二）（三）…
      - 三级及以上：1. 2. 3. …
    标题本身已含编号（§N、N.N、中文序号等）时不覆盖；
    合成封面章节不参与编号。
    """
    counters: dict[tuple[str | None, int], int] = {}
    result: dict[str, str] = {}
    for sec in sections:
        if sec.id == "sec_front_matter" or sec.title == "封面":
            result[sec.id] = sec.title
            continue
        if _has_number_prefix(sec.title):
            result[sec.id] = sec.title
            continue
        key = (sec.parent_id, sec.level)
        counters[key] = counters.get(key, 0) + 1
        idx = counters[key]
        result[sec.id] = _format_section_number(idx, sec.level) + sec.title
    return result


def _has_number_prefix(title: str) -> bool:
    """判断标题是否已以编号开头。"""
    return bool(re.match(
        r"^(§\s*\d+|\d+(?:\.\d+)*\s*[、.．]?|[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十]+[)）]|第\s*[一二三四五六七八九十\d]+\s*[节部分章])",
        title.strip(),
    ))


def _format_section_number(index: int, level: int) -> str:
    """根据层级和序号生成编号前缀。"""
    if level == 1:
        return f"{_arabic_to_chinese(index)}、"
    if level == 2:
        return f"（{_arabic_to_chinese(index)}）"
    return f"{index}. "


def _arabic_to_chinese(num: int) -> str:
    """将 1-99 的阿拉伯数字转为中文数字。"""
    if num <= 0:
        return str(num)
    units = ["", "十", "百"]
    digits = "零一二三四五六七八九"
    if num < 10:
        return digits[num]
    if num < 20:
        return "十" + (digits[num % 10] if num % 10 else "")
    parts = []
    s = str(num)
    for i, ch in enumerate(s):
        n = int(ch)
        if n == 0 and parts and parts[-1] != "零":
            parts.append("零")
        elif n != 0:
            parts.append(digits[n] + units[len(s) - i - 1])
    return "".join(parts).rstrip("零")


def _map_tables_to_sections(
    parse_result: dict,
    sorted_sections: list,
    section_para_indices: dict,
) -> dict[str, list[int]]:
    """
    根据文档 body 元素顺序，将每个表格分配到其所在的章节。
    遍历 body 中的段落和表格交替出现的顺序，确定每个表格的段落位置，
    再映射到对应的章节。
    """
    tables = parse_result.get("tables", [])
    if not tables:
        return {}

    # 从 parse_result 中获取 body 元素顺序
    # 如果 parse_result 提供了 body_order 则使用，否则全部分配到最后匹配的章节
    body_order = parse_result.get("body_order")

    # 构建 section 的段落范围
    sec_ranges = []
    for i, sec in enumerate(sorted_sections):
        start = section_para_indices.get(sec.id, 0)
        end = len(parse_result.get("paragraphs", []))
        if i + 1 < len(sorted_sections):
            end = section_para_indices.get(sorted_sections[i + 1].id, end)
        sec_ranges.append((sec.id, start, end))

    result: dict[str, list[int]] = {}

    if body_order:
        # body_order 是 [("para", para_idx), ("table", table_idx), ...] 的列表
        current_para_idx = 0
        for elem_type, elem_idx in body_order:
            if elem_type == "para":
                current_para_idx = elem_idx
            elif elem_type == "table":
                # 找到 current_para_idx 所属的章节
                assigned = False
                for sec_id, sec_start, sec_end in sec_ranges:
                    if sec_start <= current_para_idx < sec_end:
                        result.setdefault(sec_id, []).append(elem_idx)
                        assigned = True
                        break
                if not assigned and sec_ranges:
                    # 表格在最后一个章节之后，分配给最后一个章节
                    result.setdefault(sec_ranges[-1][0], []).append(elem_idx)
    else:
        # 无 body_order 信息，按表格 index 均匀分配（回退策略）
        # 假设表格均匀分布在文档中
        total_paras = len(parse_result.get("paragraphs", []))
        for t_idx, table in enumerate(tables):
            # 估算表格位置：按比例
            estimated_pos = int((t_idx / max(len(tables), 1)) * total_paras)
            assigned = False
            for sec_id, sec_start, sec_end in sec_ranges:
                if sec_start <= estimated_pos < sec_end:
                    result.setdefault(sec_id, []).append(t_idx)
                    assigned = True
                    break
            if not assigned and sec_ranges:
                result.setdefault(sec_ranges[-1][0], []).append(t_idx)

    return result


def _format_tables(parse_result: dict, table_indices: list[int]) -> str:
    """将指定索引的表格格式化为 Markdown 文本"""
    tables = parse_result.get("tables", [])
    parts = []
    for idx in table_indices:
        if idx >= len(tables):
            continue
        table = tables[idx]
        headers = table.get("headers", [])
        rows = table.get("rows", [])
        if headers:
            parts.append("| " + " | ".join(headers) + " |")
            parts.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for row in rows:
            parts.append("| " + " | ".join(row) + " |")
        parts.append("")
    return "\n".join(parts)
