"""
文本预处理管道 — 将 PDF 提取的原始文本清洗、合并、切分为结构化章节
对应设计文档 §6.5 五阶段管道

Stage 0: PDF → 原始文本（由 parser.py 负责）
Stage 1: 去空格/去噪声 → 清洗后文本
Stage 2: 合并跨行 → 逻辑段落
Stage 3: 章节切分 → 章节树
Stage 4: 结构化输出 → Section[]
"""

import re
from pydantic import BaseModel


# ---- Stage 1 数据模型 ----

class CleanedLine(BaseModel):
    text: str
    page_number: int = 0
    line_index: int = 0
    is_blank: bool = False


class Stage1Output(BaseModel):
    lines: list[CleanedLine]
    stats: dict = {}


# ---- Stage 2 数据模型 ----

class LogicalParagraph(BaseModel):
    id: str
    text: str
    source_lines: list[int] = []
    page_number: int = 0
    start_offset: int = 0
    end_offset: int = 0


class Stage2Output(BaseModel):
    paragraphs: list[LogicalParagraph]


# ---- Stage 3 数据模型 ----

class Section(BaseModel):
    id: str
    title: str
    level: int
    parent_id: str | None = None
    children_ids: list[str] = []
    page_number: int = 0
    # 来源段落索引（DOCX 管线由 _identify_sections 直接给出，用于跳过文本匹配）
    line_index: int | None = None


class Stage3Output(BaseModel):
    sections: list[Section]


# ---- Stage 4 数据模型 ----

class StructuredSection(BaseModel):
    id: str
    title: str
    level: int
    parent_id: str | None = None
    paragraphs: list[LogicalParagraph] = []
    full_text: str = ""
    page_range: tuple[int, int] = (0, 0)
    char_range: tuple[int, int] = (0, 0)


class Stage4Output(BaseModel):
    report_id: str = ""
    sections: list[StructuredSection]
    metadata: dict = {}


# ---- 章节标题识别正则 ----

SECTION_PATTERNS = [
    re.compile(r"^(\d+)\s+[\u4e00-\u9fff]+"),
    re.compile(r"^(\d+\.\d+)\s+[\u4e00-\u9fff]+"),
    re.compile(r"^（[一二三四五六七八九十]+）[\u4e00-\u9fff]+"),
    re.compile(r"^(附表|附录|附注)[\u4e00-\u9fff]*"),
    re.compile(r"^(重要提示|目录|基金简介|主要财务指标)"),
]


def stage1_clean(raw_text: str) -> Stage1Output:
    """Stage 1: 去空格/去噪声"""
    removed_spaces = 0
    removed_control = 0
    lines: list[CleanedLine] = []

    for i, raw_line in enumerate(raw_text.split("\n")):
        # 去除 Unicode 控制字符
        cleaned = ""
        for ch in raw_line:
            if ord(ch) < 0x20 and ch not in ("\n", "\t"):
                removed_control += 1
                continue
            cleaned += ch

        # 压缩多余空格
        before = len(cleaned)
        cleaned = re.sub(r" {2,}", " ", cleaned)
        removed_spaces += before - len(cleaned)

        # 去除首尾空白
        cleaned = cleaned.strip()

        is_blank = len(cleaned) == 0
        lines.append(CleanedLine(
            text=cleaned,
            page_number=0,
            line_index=i,
            is_blank=is_blank,
        ))

    return Stage1Output(
        lines=lines,
        stats={"removed_spaces": removed_spaces, "removed_control_chars": removed_control},
    )


def stage2_merge(lines: list[CleanedLine]) -> Stage2Output:
    """Stage 2: 合并跨行"""
    paragraphs: list[LogicalParagraph] = []
    current_text = ""
    current_lines: list[int] = []
    current_page = 0
    para_idx = 0
    char_offset = 0

    # 跨行合并启发式
    def should_merge(current: str, next_line: CleanedLine) -> bool:
        text = next_line.text
        if not text:
            return False
        # H1: 当前行无标点结尾 + 下一行无缩进
        if current and not re.search(r"[。；：！？.!;:]$", current):
            if not text.startswith(("  ", "\t", "　")):
                return True
        # H2: 当前行末尾是连接符
        if current and re.search(r"[—\-～~]$", current):
            return True
        # H3: 下一行以右括号/逗号/顿号开头
        if text.startswith(("）", "、", "，", "。")):
            return True
        # H4: 当前行末尾是左括号/如/即
        if current and re.search(r"[（(如即]$", current):
            return True
        return False

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.is_blank:
            # 空行 = 段落边界，保存当前段落
            if current_text:
                paragraphs.append(LogicalParagraph(
                    id=f"p{para_idx}",
                    text=current_text,
                    source_lines=current_lines[:],
                    page_number=current_page,
                    start_offset=char_offset,
                    end_offset=char_offset + len(current_text),
                ))
                char_offset += len(current_text) + 1
                para_idx += 1
                current_text = ""
                current_lines = []
            i += 1
            continue

        if not current_text:
            current_text = line.text
            current_lines = [line.line_index]
            current_page = line.page_number
        else:
            if should_merge(current_text, line):
                current_text += line.text
                current_lines.append(line.line_index)
            else:
                paragraphs.append(LogicalParagraph(
                    id=f"p{para_idx}",
                    text=current_text,
                    source_lines=current_lines[:],
                    page_number=current_page,
                    start_offset=char_offset,
                    end_offset=char_offset + len(current_text),
                ))
                char_offset += len(current_text) + 1
                para_idx += 1
                current_text = line.text
                current_lines = [line.line_index]
                current_page = line.page_number
        i += 1

    # 最后一个段落
    if current_text:
        paragraphs.append(LogicalParagraph(
            id=f"p{para_idx}",
            text=current_text,
            source_lines=current_lines[:],
            page_number=current_page,
            start_offset=char_offset,
            end_offset=char_offset + len(current_text),
        ))

    return Stage2Output(paragraphs=paragraphs)


def stage3_section(paragraphs: list[LogicalParagraph]) -> Stage3Output:
    """Stage 3: 章节切分"""
    sections: list[Section] = []
    section_idx = 0

    for para in paragraphs:
        is_section_title = False
        section_level = 1
        match_obj = None

        for pattern in SECTION_PATTERNS:
            m = pattern.match(para.text)
            if m:
                is_section_title = True
                # 判断层级
                text = para.text
                if re.match(r"^\d+\.\d+", text):
                    section_level = 2
                elif re.match(r"^\d+\.\d+\.\d+", text):
                    section_level = 3
                elif re.match(r"^（[一二三四五六七八九十]+）", text):
                    section_level = 2
                match_obj = m
                break

        if is_section_title:
            sec_id = f"sec{section_idx + 1}"
            # 尝试从文本中提取编号作为 ID
            if match_obj:
                numbering = match_obj.group(1) if match_obj.lastindex else ""
                if numbering:
                    sec_id = f"sec{numbering}"

            sections.append(Section(
                id=sec_id,
                title=para.text,
                level=section_level,
                parent_id=None,
                page_number=para.page_number,
            ))
            section_idx += 1

    # 如果没有识别到章节，将全文视为单章节
    if not sections and paragraphs:
        sections.append(Section(
            id="sec1",
            title="全文",
            level=1,
            parent_id=None,
            page_number=0,
        ))

    # 建立父子关系
    parent_stack: list[Section] = []
    for sec in sections:
        while parent_stack and parent_stack[-1].level >= sec.level:
            parent_stack.pop()
        if parent_stack:
            sec.parent_id = parent_stack[-1].id
            parent_stack[-1].children_ids.append(sec.id)
        parent_stack.append(sec)

    return Stage3Output(sections=sections)


def stage4_structure(
    paragraphs: list[LogicalParagraph],
    sections: list[Section],
    report_id: str = "",
) -> Stage4Output:
    """Stage 4: 将段落分配到章节，生成结构化输出"""
    # 为每个章节找其下属段落
    section_map = {s.id: s for s in sections}
    structured: list[StructuredSection] = []

    # 章节标题对应的段落索引
    section_para_indices: dict[str, int] = {}
    for i, para in enumerate(paragraphs):
        for sec in sections:
            if para.text.strip() == sec.title.strip():
                section_para_indices[sec.id] = i
                break

    # 如果没有匹配到，均匀分配
    if not section_para_indices and sections:
        chunk_size = max(1, len(paragraphs) // len(sections))
        for i, sec in enumerate(sections):
            section_para_indices[sec.id] = i * chunk_size

    # 构建排序后的章节列表
    sorted_sections = sorted(sections, key=lambda s: section_para_indices.get(s.id, 0))

    for i, sec in enumerate(sorted_sections):
        start_idx = section_para_indices.get(sec.id, 0)
        # 下一个章节的起始位置
        next_idx = len(paragraphs)
        if i + 1 < len(sorted_sections):
            next_idx = section_para_indices.get(sorted_sections[i + 1].id, len(paragraphs))

        # 跳过标题段落本身
        sec_paras = paragraphs[start_idx + 1:next_idx] if start_idx + 1 < next_idx else []
        full_text = "\n".join(p.text for p in sec_paras)

        page_start = sec_paras[0].page_number if sec_paras else sec.page_number
        page_end = sec_paras[-1].page_number if sec_paras else sec.page_number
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
        },
    )


def preprocess(raw_text: str, report_id: str = "") -> Stage4Output:
    """完整预处理管道：Stage 1 → 2 → 3 → 4"""
    s1 = stage1_clean(raw_text)
    s2 = stage2_merge(s1.lines)
    s3 = stage3_section(s2.paragraphs)
    s4 = stage4_structure(s2.paragraphs, s3.sections, report_id)
    return s4
