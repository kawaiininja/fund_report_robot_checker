"""
Word 多级列表编号计算工具

从 docx 的 word/numbering.xml 与 word/styles.xml 读取列表定义，
按 Word 实际渲染规则计算段落前应该显示的编号字符串。

被 docx_parser.py 与 docx_html_converter.py 共享，避免重复实现。
"""

import zipfile
from typing import Any
from xml.etree import ElementTree as ET

_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_W_VAL = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"
_W_STYLE_ID = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId"
_W_ABSTRACT_NUM_ID = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNumId"
_W_NUM_ID = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numId"


def load_style_numbering(file_path: str) -> dict[str, Any]:
    """
    读取 docx 的 numbering.xml 与 styles.xml，构建样式级列表编号查询表。

    返回：{
        "style_to_num": {style_id: (num_id, ilvl)},
        "abstract_nums": {abstract_num_id: {ilvl: {"lvlText": ..., "numFmt": ...}}},
        "num_to_abstract": {num_id: abstract_num_id},
    }
    """
    result: dict[str, Any] = {
        "style_to_num": {},
        "abstract_nums": {},
        "num_to_abstract": {},
    }
    try:
        with zipfile.ZipFile(file_path) as z:
            if "word/numbering.xml" not in z.namelist():
                return result
            numbering_xml = z.read("word/numbering.xml").decode("utf-8")
            styles_xml = z.read("word/styles.xml").decode("utf-8")
    except Exception:
        return result

    try:
        num_root = ET.fromstring(numbering_xml)
    except Exception:
        return result

    for abstract in num_root.findall("w:abstractNum", _NS):
        abs_id = abstract.get(_W_ABSTRACT_NUM_ID)
        levels: dict[int, dict[str, str]] = {}
        for lvl in abstract.findall("w:lvl", _NS):
            ilvl = int(lvl.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ilvl", 0))
            lvl_text = lvl.find("w:lvlText", _NS)
            num_fmt = lvl.find("w:numFmt", _NS)
            levels[ilvl] = {
                "lvlText": lvl_text.get(_W_VAL, "") if lvl_text is not None else "",
                "numFmt": num_fmt.get(_W_VAL, "") if num_fmt is not None else "",
            }
        result["abstract_nums"][abs_id] = levels

    for num in num_root.findall("w:num", _NS):
        num_id = num.get(_W_NUM_ID)
        abstract_ref = num.find("w:abstractNumId", _NS)
        abstract_ref_val = abstract_ref.get(_W_VAL, "") if abstract_ref is not None else ""
        result["num_to_abstract"][num_id] = abstract_ref_val

    try:
        style_root = ET.fromstring(styles_xml)
    except Exception:
        return result

    for style in style_root.findall("w:style", _NS):
        style_id = style.get(_W_STYLE_ID)
        num_pr = style.find(".//w:numPr", _NS)
        if num_pr is not None:
            num_id = num_pr.find("w:numId", _NS)
            ilvl = num_pr.find("w:ilvl", _NS)
            num_id_val = num_id.get(_W_VAL) if num_id is not None else None
            ilvl_val = int(ilvl.get(_W_VAL, "0")) if ilvl is not None else 0
            if num_id_val:
                result["style_to_num"][style_id] = (num_id_val, ilvl_val)

    return result


def compute_display_number(
    p_element,
    style_name: str,
    style_numbering: dict[str, Any],
    counters: dict[str, list[int]],
    qn_func,
) -> str:
    """
    根据段落/样式级列表编号定义，计算该段落渲染时前面的编号字符串。
    例如：XBRLTitle1 -> "§1"，XBRLTitle2 -> "3.1"。

    Args:
        p_element: 段落 XML 元素（lxml Element）
        style_name: 段落样式 ID
        style_numbering: load_style_numbering 返回的查询表
        counters: 每个 numId 对应的 9 级计数器状态，会被本函数修改
        qn_func: 命名空间Qualified Name函数，如 docx.oxml.ns.qn
    """
    style_to_num = style_numbering.get("style_to_num", {})
    abstract_nums = style_numbering.get("abstract_nums", {})
    num_to_abstract = style_numbering.get("num_to_abstract", {})

    num_id: str | None = None
    ilvl: int | None = None

    # 1. 优先读取段落自身 numPr
    pPr = p_element.find(qn_func("w:pPr"))
    if pPr is not None:
        num_pr = pPr.find(qn_func("w:numPr"))
        if num_pr is not None:
            num_id_elem = num_pr.find(qn_func("w:numId"))
            ilvl_elem = num_pr.find(qn_func("w:ilvl"))
            if num_id_elem is not None:
                num_id = num_id_elem.get(qn_func("w:val"))
            if ilvl_elem is not None:
                ilvl = int(ilvl_elem.get(qn_func("w:val")))

    # 2. 段落无 numPr 时继承样式编号
    if num_id is None and style_name in style_to_num:
        num_id, ilvl = style_to_num[style_name]

    if not num_id or num_id == "0":
        return ""

    abstract_id = num_to_abstract.get(num_id)
    if abstract_id is None:
        return ""

    levels = abstract_nums.get(abstract_id, {})
    if ilvl is None or ilvl not in levels:
        return ""

    if num_id not in counters:
        counters[num_id] = [0] * 9
    counters[num_id][ilvl] += 1
    for j in range(ilvl + 1, 9):
        counters[num_id][j] = 0

    lvl_text = levels[ilvl].get("lvlText", "")
    display = lvl_text
    for j in range(9):
        display = display.replace(f"%{j + 1}", str(counters[num_id][j]))

    # 去掉末尾可能多余的空格
    return display.strip()
