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
    from .preprocessor import Section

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
            ))
        return sections

    # 回退：用正则从段落文本中识别章节标题
    # 基金报告常见格式：§1重要提示、§2基金产品概况、3.1主要财务指标
    FUND_SECTION_PATTERNS = [
        # §N + 中文标题（一级章节）
        re.compile(r"^§(\d+)\s*[\u4e00-\u9fff]"),
        # N.N + 中文标题（二级章节，如 "3.1主要财务指标"）
        re.compile(r"^(\d+\.\d+)\s*[\u4e00-\u9fff]"),
        # N.N.N + 中文标题（三级，如 "3.2.1基金份额净值增长率"）
        re.compile(r"^(\d+\.\d+\.\d+)\s*[\u4e00-\u9fff]"),
    ]

    sections = []
    for para in paragraphs:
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
            # 截取标题（去掉过长的正文内容，只保留前50字符）
            title = text[:50].split("\n")[0].split("\t")[0].strip()
            sec_id = f"sec{len(sections) + 1}"
            sections.append(Section(
                id=sec_id,
                title=title,
                level=level,
                parent_id=None,
                page_number=1,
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

    # 章节标题对应的段落索引（使用 startswith 匹配，因为段落可能包含标题+正文）
    section_para_indices = {}
    for i, para in enumerate(paragraphs):
        text = para.text.strip()
        if not text:
            continue
        for sec in sections:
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

    sorted_sections = sorted(sections, key=lambda s: section_para_indices.get(s.id, 0))

    # 构建表格位置映射：根据文档 body 中表格的位置确定其属于哪个章节
    table_section_map = _map_tables_to_sections(parse_result, sorted_sections, section_para_indices)

    structured = []
    for i, sec in enumerate(sorted_sections):
        start_idx = section_para_indices.get(sec.id, 0)
        next_idx = len(paragraphs)
        if i + 1 < len(sorted_sections):
            next_idx = section_para_indices.get(sorted_sections[i + 1].id, len(paragraphs))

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

        structured.append(StructuredSection(
            id=sec.id,
            title=sec.title,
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
