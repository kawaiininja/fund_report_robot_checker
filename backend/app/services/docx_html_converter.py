"""
DOCX → HTML 高保真转换器

直接遍历 Word XML 结构，生成保留段落样式、run 级内联格式、表格结构、
合并单元格及图片的 HTML。用于替代 extraction_pipeline 中
"纯文本 → Markdown → HTML" 的二次转换，减少原文内容丢失。
"""

import html
import re
import uuid
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import qn

from .docx_numbering import load_style_numbering, compute_display_number


# Word 默认命名空间前缀映射（lxml 查询用）
_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
}


class DocxHtmlConverter:
    """将 .docx 转换为高保真 HTML，并支持注入章节锚点。"""

    def __init__(self, docx_path: str, sections: list[Any] | None = None):
        self.docx_path = docx_path
        self.doc = Document(docx_path)
        self.sections = sections or []
        self._matched_section_ids: set[str] = set()
        self._html_parts: list[str] = []
        self._numbering_counters: dict[str, list[int]] = {}
        self._table_index = 0
        self._style_numbering = load_style_numbering(docx_path)

    def convert(self) -> str:
        """执行转换，返回完整 HTML 字符串（按章节包裹 <div data-node-id>）。"""
        self._html_parts = []
        self._matched_section_ids = set()
        self._table_index = 0
        current_section_id: str | None = None

        for element in self.doc.element.body:
            tag = element.tag.split("}")[-1] if "}" in element.tag else element.tag
            if tag == "p":
                para_html, sec_meta = self._para_to_html_with_meta(element)
                # 遇到非空标题段落后，维持同级/下级计数器归零与 Word 列表行为一致
                if sec_meta:
                    if current_section_id:
                        self._html_parts.append("</div>")
                    sec_id, sec_level = sec_meta
                    self._html_parts.append(
                        f'<div data-node-id="{html.escape(str(sec_id))}" section-level="{sec_level}">'
                    )
                    current_section_id = sec_id
                self._html_parts.append(para_html)
            elif tag == "tbl":
                self._html_parts.append(self._table_to_html(element))
            # w:sectPr 等其它元素忽略

        if current_section_id:
            self._html_parts.append("</div>")

        return "\n".join(self._html_parts)

    # ---- 段落 ----

    def _para_to_html_with_meta(self, p_element) -> tuple[str, tuple[str, int] | None]:
        """
        转换单个段落，并返回 (html, section_meta)。
        section_meta 为 (section_id, section_level) 当该段落是某章节标题时。
        """
        text = self._para_text(p_element)
        style = self._para_style_name(p_element)
        level = self._heading_level(style)

        sec_meta: tuple[str, int] | None = None
        data_attr = ""
        matched_sec = None
        if level > 0:
            matched_sec = self._find_best_section(text, level)
            if matched_sec is not None:
                data_attr = f' data-node-id="{html.escape(str(matched_sec.id))}"'
                sec_meta = (str(matched_sec.id), matched_sec.level)
                self._matched_section_ids.add(str(matched_sec.id))

        inner = self._para_inner_html(p_element)
        if not inner.strip():
            return "", sec_meta

        # 为标题注入 Word 自动编号，使原文面板与文档树保持一致
        if level > 0:
            display_number = compute_display_number(
                p_element, style, self._style_numbering, self._numbering_counters, qn
            )
            # 若与传入的章节标题前缀不一致，优先使用章节标题中的前缀，
            # 保证文档树和原文面板编号完全一致。
            if matched_sec is not None:
                sec_prefix = self._extract_number_prefix(matched_sec.title)
                if sec_prefix:
                    display_number = sec_prefix
            if display_number:
                inner = self._prefix_display_number(inner, display_number)
        if not inner.strip():
            return "", sec_meta

        if level == 1:
            return f"<h1{data_attr}>{inner}</h1>", sec_meta
        if level == 2:
            return f"<h2{data_attr}>{inner}</h2>", sec_meta
        if level == 3:
            return f"<h3{data_attr}>{inner}</h3>", sec_meta
        if level == 4:
            return f"<h4{data_attr}>{inner}</h4>", sec_meta
        if level == 5:
            return f"<h5{data_attr}>{inner}</h5>", sec_meta
        return f"<p{data_attr}>{inner}</p>", sec_meta

    def _para_inner_html(self, p_element) -> str:
        """遍历段落子元素（run / hyperlink / smartTag 等），生成 HTML。"""
        parts: list[str] = []
        for child in p_element:
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "r":
                parts.append(self._run_to_html(child))
            elif tag == "hyperlink":
                parts.append(self._hyperlink_to_html(child))
            elif tag in ("bookmarkStart", "bookmarkEnd", "proofErr", "commentRangeStart", "commentRangeEnd"):
                continue
            elif tag == "smartTag":
                # 递归处理智能标记内的 run
                parts.append(self._para_inner_html(child))
        return "".join(parts)

    def _run_to_html(self, run_element) -> str:
        """单个 run：文本 + tab + 换行 + 图片 + 内联格式。"""
        fmt = self._run_format(run_element)
        pieces: list[str] = []
        for child in run_element:
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "t":
                pieces.append(html.escape(child.text or ""))
            elif tag == "tab":
                pieces.append("&emsp;")
            elif tag == "br":
                pieces.append("<br/>")
            elif tag == "drawing":
                img = self._drawing_to_html(child)
                if img:
                    pieces.append(img)
            elif tag == "pict":
                img = self._pict_to_html(child)
                if img:
                    pieces.append(img)

        text = "".join(pieces)
        if not text:
            return ""

        # 应用内联格式（注意嵌套顺序：sub/sup 应在 bold/italic 内层）
        if fmt.get("sub"):
            text = f"<sub>{text}</sub>"
        if fmt.get("sup"):
            text = f"<sup>{text}</sup>"
        if fmt.get("bold"):
            text = f"<strong>{text}</strong>"
        if fmt.get("italic"):
            text = f"<em>{text}</em>"
        if fmt.get("underline"):
            text = f"<u>{text}</u>"
        if fmt.get("strike"):
            text = f"<s>{text}</s>"
        color = fmt.get("color")
        if color:
            text = f'<span style="color:#{color}">{text}</span>'
        size = fmt.get("sz")
        if size:
            text = f'<span style="font-size:{size}pt">{text}</span>'
        return text

    def _hyperlink_to_html(self, hyperlink_element) -> str:
        """超链接：保留 href，内部复用 run 处理。"""
        rel_id = hyperlink_element.get(f'{{{_NS["r"]}}}id')
        url = ""
        if rel_id:
            try:
                rel = self.doc.part.rels[rel_id]
                url = rel.target_ref
            except Exception:
                url = ""
        if not url:
            url = hyperlink_element.get("anchor") or ""

        inner = ""
        for child in hyperlink_element:
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "r":
                inner += self._run_to_html(child)
            elif tag == "smartTag":
                inner += self._para_inner_html(child)
        if not inner:
            return ""
        return f'<a href="{html.escape(url)}" target="_blank" rel="noopener">{inner}</a>'

    # ---- 表格 ----

    def _table_to_html(self, tbl_element) -> str:
        """表格：保留 colspan / rowspan、单元格内格式。"""
        from docx.table import Table as DocxTable

        tbl = DocxTable(tbl_element, self.doc)
        table_node_id = f"table_{self._table_index}"
        self._table_index += 1
        html_parts = [f"<table class='doc-table' data-node-id=\"{table_node_id}\">"]

        # 追踪纵向合并：col_idx -> 剩余行数
        rowspans: dict[int, int] = {}
        # python-docx 在合并单元格后，row.cells 会返回重复 tc，需要按 tc 去重
        seen_tcs: set[int] = set()

        for row in tbl.rows:
            html_parts.append("<tr>")
            col_idx = 0
            seen_tcs.clear()

            for cell in row.cells:
                tc_id = id(cell._tc)
                if tc_id in seen_tcs:
                    continue
                seen_tcs.add(tc_id)

                # 跳过已被纵向合并占用的单元格
                while col_idx in rowspans and rowspans[col_idx] > 0:
                    rowspans[col_idx] -= 1
                    if rowspans[col_idx] == 0:
                        del rowspans[col_idx]
                    col_idx += 1

                tc = cell._tc
                tc_pr = tc.tcPr

                # colspan
                grid_span = 1
                if tc_pr is not None:
                    gs = tc_pr.gridSpan
                    if gs is not None:
                        grid_span = int(gs.val)

                # rowspan
                attrs = ""
                vmerge = None
                if tc_pr is not None:
                    vm = tc_pr.vMerge
                    if vm is not None:
                        vmerge = vm.val

                rowspan = 1
                if vmerge == "restart":
                    rowspan = self._count_vmerge_down(tbl, cell, col_idx)
                    if rowspan > 1:
                        attrs += f' rowspan="{rowspan}"'
                        # 标记后续行该视觉列需要跳过
                        for r in range(1, rowspan):
                            rowspans[col_idx] = rowspan - r

                if grid_span > 1:
                    attrs += f' colspan="{grid_span}"'

                cell_html = self._cell_to_html(cell)
                html_parts.append(f"<td{attrs}>{cell_html}</td>")
                col_idx += grid_span

            html_parts.append("</tr>")

        html_parts.append("</table>")
        return "".join(html_parts)

    def _cell_to_html(self, cell) -> str:
        """单元格：递归处理段落（不开启新章节）。"""
        parts: list[str] = []
        for p in cell.paragraphs:
            para_html, _ = self._para_to_html_with_meta(p._element)
            parts.append(para_html)
        return "".join(parts)

    def _count_vmerge_down(self, tbl, start_cell, col_idx: int) -> int:
        """计算纵向合并跨越的行数（通过比较逻辑列位置的 tc 身份）。"""
        start_tc = start_cell._tc
        rows_xml = tbl._element.findall(qn("w:tr"))
        start_tr = start_tc.getparent()
        start_row_idx = rows_xml.index(start_tr)
        count = 1
        for row in list(tbl.rows)[start_row_idx + 1 :]:
            if col_idx >= len(row.cells):
                break
            if row.cells[col_idx]._tc is start_tc:
                count += 1
            else:
                break
        return count

    # ---- 图片 ----

    def _drawing_to_html(self, drawing_element) -> str:
        """现代 Word 图片（w:drawing -> a:blip）。"""
        blip = drawing_element.find(".//a:blip", namespaces=_NS)
        if blip is None:
            return ""
        embed = blip.get(f'{{{_NS["r"]}}}embed')
        if not embed:
            return ""
        return self._save_image_part(embed)

    def _pict_to_html(self, pict_element) -> str:
        """旧版 Word 图片（w:pict -> v:imagedata）。"""
        imagedata = pict_element.find(".//{urn:schemas-microsoft-com:vml}imagedata")
        if imagedata is None:
            return ""
        embed = imagedata.get(f'{{{_NS["r"]}}}id')
        if not embed:
            return ""
        return self._save_image_part(embed)

    def _save_image_part(self, r_id: str) -> str:
        """将图片 part 保存到上传目录并返回 <img> 标签。"""
        try:
            image_part = self.doc.part.related_parts[r_id]
            content_type = image_part.content_type
            ext = content_type.split("/")[-1]
            if ext == "jpeg":
                ext = "jpg"
            if ext not in ("png", "jpg", "jpeg", "gif", "bmp", "tiff", "wmf", "emf"):
                ext = "png"

            from ..core.file_safety import UPLOAD_ROOT, ensure_upload_root

            ensure_upload_root()
            stored_name = f"{uuid.uuid4()}.{ext}"
            dest_path = Path(UPLOAD_ROOT) / stored_name
            with open(dest_path, "wb") as f:
                f.write(image_part.blob)

            return f'<img src="/uploads/{stored_name}" alt="文档图片" style="max-width:100%;height:auto;" />'
        except Exception:
            return ""

    # ---- 格式/样式辅助 ----

    def _para_style_name(self, p_element) -> str:
        """获取段落样式名。"""
        pPr = p_element.find(qn("w:pPr"))
        if pPr is None:
            return ""
        pStyle = pPr.find(qn("w:pStyle"))
        if pStyle is None:
            return ""
        return pStyle.get(qn("w:val"), "") or ""

    def _heading_level(self, style_name: str) -> int:
        """从样式名推断标题层级，0 表示正文。"""
        if not style_name:
            return 0
        if style_name.startswith("Heading"):
            try:
                return min(int(style_name[len("Heading"):].strip()), 5)
            except (ValueError, IndexError):
                pass
        if "标题" in style_name:
            try:
                return min(int(style_name.split("标题")[-1].strip()), 5)
            except (ValueError, IndexError):
                pass
        if "XBRLTitle" in style_name:
            try:
                return min(int(style_name.replace("XBRLTitle", "")), 5)
            except (ValueError, IndexError):
                pass
        if any(kw in style_name for kw in ("Heading", "heading", "Title", "title", "标题")):
            return 1
        return 0

    def _run_format(self, run_element) -> dict[str, Any]:
        """提取 run 级格式：bold/italic/underline/strike/color/sz/sub/sup。"""
        fmt: dict[str, Any] = {}
        rPr = run_element.find(qn("w:rPr"))
        if rPr is None:
            return fmt

        if rPr.find(qn("w:b")) is not None:
            fmt["bold"] = True
        if rPr.find(qn("w:i")) is not None:
            fmt["italic"] = True
        if rPr.find(qn("w:u")) is not None:
            fmt["underline"] = True
        if rPr.find(qn("w:strike")) is not None or rPr.find(qn("w:dstrike")) is not None:
            fmt["strike"] = True

        vert = rPr.find(qn("w:vertAlign"))
        if vert is not None:
            val = vert.get(qn("w:val"), "")
            if val == "superscript":
                fmt["sup"] = True
            elif val == "subscript":
                fmt["sub"] = True

        color = rPr.find(qn("w:color"))
        if color is not None:
            val = color.get(qn("w:val"))
            if val and val != "auto":
                fmt["color"] = val

        sz = rPr.find(qn("w:sz"))
        if sz is not None:
            try:
                fmt["sz"] = int(sz.get(qn("w:val"), "0")) / 2  # half-points -> pt
            except (ValueError, TypeError):
                pass

        return fmt

    # ---- 文本/匹配辅助 ----

    def _para_text(self, p_element) -> str:
        """提取段落纯文本（用于标题匹配）。"""
        parts: list[str] = []
        for t in p_element.findall(".//" + qn("w:t")):
            parts.append(t.text or "")
        return "".join(parts).strip()

    def _find_best_section(self, para_text: str, para_level: int) -> Any | None:
        """在所有未匹配 sections 中查找与段落标题最匹配的章节（顺序无关）。

        评分规则（降序优先）：
          1. level 一致优于不一致
          2. 标题完全相等 > 后缀匹配 > 互相包含
          3. 短标题（规范化后 <4 字符）禁止“互相包含”匹配，避免短标题误匹配
        """
        norm_para = self._normalize_title(para_text)
        if not norm_para:
            return None

        best_sec = None
        best_score = 0
        for sec in self.sections:
            sec_id = str(sec.id)
            if sec_id in self._matched_section_ids:
                continue
            norm_sec = self._normalize_title(sec.title)
            if not norm_sec:
                continue

            score = 0
            if norm_para == norm_sec:
                score = 1000
            elif norm_para.endswith(norm_sec) or norm_sec.endswith(norm_para):
                score = 500 + min(len(norm_para), len(norm_sec))
            elif len(norm_para) >= 4 and len(norm_sec) >= 4 and (
                norm_para in norm_sec or norm_sec in norm_para
            ):
                score = 100 + min(len(norm_para), len(norm_sec))

            if score == 0:
                continue

            # level 一致加分（允许 ±1 容差，兼容 docx_preprocessor 的层级推断差异）
            level_diff = abs(sec.level - para_level)
            if level_diff == 0:
                score += 50
            elif level_diff == 1:
                score += 20

            if score > best_score:
                best_score = score
                best_sec = sec

        return best_sec

    def _titles_match(self, para_text: str, sec_title: str) -> bool:
        """判断段落标题是否与章节标题匹配（忽略空白和编号差异）。"""
        a = self._normalize_title(para_text)
        b = self._normalize_title(sec_title)
        if not a or not b:
            return False
        if a == b:
            return True
        # 允许正文标题包含章节标题开头（如 "3.1 主要财务指标" 匹配 "主要财务指标"）
        if a.endswith(b) or b.endswith(a):
            return True
        # 互相包含仅对足够长的标题放行，避免短标题误匹配
        if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
            return True
        return False

    @staticmethod
    def _normalize_title(text: str) -> str:
        """规范化标题用于匹配：去空白、去编号前缀。"""
        text = text.strip().replace(" ", "").replace("\t", "")
        # 去掉常见编号前缀
        text = re.sub(r"^(§\d+|\d+(?:\.\d+)*[、.．]?|[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十]+[)）]|第[一二三四五六七八九十\d]+[节部分章])", "", text)
        return text.strip()

    @staticmethod
    def _extract_number_prefix(title: str) -> str:
        """从章节标题中提取最前面的编号部分（如 '§1 重要提示' -> '§1'）。"""
        m = re.match(
            r"^(§\s*\d+|\d+(?:\.\d+)*\s*[、.．]?|[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十]+[)）]|第\s*[一二三四五六七八九十\d]+\s*[节部分章])",
            title.strip(),
        )
        return m.group(1).rstrip("、.．") if m else ""

    @staticmethod
    def _prefix_display_number(inner_html: str, display_number: str) -> str:
        """将 display_number 插入到 inner_html 开头，避免破坏已有内联标签。"""
        display_number = display_number.strip()
        if not display_number:
            return inner_html
        # 若 inner_html 开头已包含该编号（可能 Word 段落文本本身就带了编号），不再重复
        plain_start = re.sub(r"<[^>]+>", "", inner_html).strip()
        if plain_start.startswith(display_number):
            return inner_html
        prefix_html = f'<span class="docx-list-number">{html.escape(display_number)}</span>'
        # 编号与正文之间保留一个空格
        return f"{prefix_html} {inner_html}"


def convert_docx_to_html(docx_path: str, sections: list[Any] | None = None) -> str:
    """便捷函数：将 DOCX 转为 HTML。"""
    return DocxHtmlConverter(docx_path, sections).convert()


