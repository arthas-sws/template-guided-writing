#!/usr/bin/env python3
"""Extract anchored source text; this does not perform semantic interpretation.

Usage:
    python3 extract_sources.py --role reference --out sources.json example.docx

Only the requested output is written. Input files are never modified. Exit codes:
0 = every source is ok; 1 = manifest written, but some source is not ok;
2 = invalid arguments or output could not be written. No network/API is used.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import sys
import warnings
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, time, timedelta


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
SUPPORTED = {".md", ".markdown", ".txt", ".csv", ".tsv", ".docx", ".pdf", ".xlsx"}


class ExtractionError(Exception):
    """An intentionally non-sensitive, user-facing extraction error."""


def q(namespace, name):
    return "{%s}%s" % (namespace, name)


def warn(source, message, partial=False):
    if message not in source["warnings"]:
        source["warnings"].append(message)
    if partial and source["extraction_status"] == "ok":
        source["extraction_status"] = "partial"


def add_unit(source, kind, anchor, text, formatting=None):
    unit = {
        "id": "%s.U%04d" % (source["id"], len(source["units"]) + 1),
        "kind": kind,
        "anchor": anchor,
        "text": text,
    }
    if formatting:
        unit["format"] = formatting
    source["units"].append(unit)


def decode_text(data, encoding=None):
    if encoding:
        return data.decode(encoding)
    # Do not guess a legacy encoding or silently replace undecodable characters.
    for bom, codec in (
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(codec)
    return data.decode("utf-8")


def extract_plain(source, data, suffix, encoding):
    lines = decode_text(data, encoding).splitlines(keepends=True)
    first = None

    def emit(start, end):
        block = "".join(lines[start:end])
        kind = "paragraph"
        if suffix in {".md", ".markdown"}:
            visible = [line.rstrip("\r\n") for line in lines[start:end]]
            if (len(visible) == 1 and re.match(r"^ {0,3}#{1,6}(?:\s|$)", visible[0])) or (
                len(visible) == 2 and re.fullmatch(r" {0,3}(?:=+|-+)\s*", visible[1])
            ):
                kind = "heading"
            elif len(visible) == 1 and re.match(r"^\s*(?:[-+*]|\d+[.)])\s+", visible[0]):
                kind = "list_item"
            elif visible and re.match(r"^ {0,3}(?:`{3,}|~{3,}|>)", visible[0]):
                kind = "other"
        add_unit(source, kind, "lines:%d-%d" % (start + 1, end), block)

    for index, line in enumerate(lines):
        if line.strip():
            if first is None:
                first = index
        elif first is not None:
            emit(first, index)
            first = None
    if first is not None:
        emit(first, len(lines))


def extract_delimited(source, data, suffix, encoding):
    reader = csv.reader(
        io.StringIO(decode_text(data, encoding), newline=""),
        delimiter="\t" if suffix == ".tsv" else ",",
        strict=True,
    )
    previous_end = 0
    for row_number, row in enumerate(reader, 1):
        start_line, end_line = previous_end + 1, reader.line_num
        previous_end = end_line
        for column, value in enumerate(row, 1):
            add_unit(
                source,
                "table_cell",
                "row:%d/column:%d/lines:%d-%d" % (row_number, column, start_line, end_line),
                value,
            )


def attr(element, name, namespace=W):
    return element.get(q(namespace, name)) if element is not None else None


def direct_run_format(run):
    props = run.find(q(W, "rPr"))
    if props is None:
        return {}
    result = {}
    fonts = props.find(q(W, "rFonts"))
    if fonts is not None:
        explicit = {
            key: attr(fonts, key)
            for key in ("ascii", "hAnsi", "eastAsia", "cs", "asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme", "hint")
            if attr(fonts, key) is not None
        }
        if explicit:
            result["fonts"] = explicit
    for tag, key in (("sz", "font_size_pt"), ("szCs", "complex_script_font_size_pt")):
        value = attr(props.find(q(W, tag)), "val")
        if value is not None:
            try:
                result[key] = float(value) / 2
            except ValueError:
                result[key + "_xml"] = value
    for tag, key in (("b", "bold"), ("i", "italic"), ("strike", "strike"), ("vanish", "hidden")):
        node = props.find(q(W, tag))
        if node is not None:
            value = attr(node, "val")
            result[key] = value is None or value.lower() not in {"0", "false", "off"}
    for tag, key in (("u", "underline"), ("color", "color"), ("highlight", "highlight"), ("vertAlign", "vertical_alignment"), ("rStyle", "character_style")):
        node = props.find(q(W, tag))
        if node is not None:
            value = attr(node, "val")
            if value is not None:
                result[key] = value
            elif tag == "u":
                result[key] = "single"
    return result


IGNORED_INLINE = {
    q(W, "rPr"), q(W, "pPr"), q(W, "drawing"), q(W, "pict"),
    q(W, "object"), q(W, "txbxContent"), q(M, "oMath"), q(M, "oMathPara"),
}


def paragraph_text(paragraph):
    pieces, runs = [], []
    length = 0

    def walk(node):
        nonlocal length
        if node.tag in IGNORED_INLINE:
            return
        if node.tag == q(W, "r"):
            start = length
            for child in node:
                walk(child)
            explicit = direct_run_format(node)
            if explicit and length > start:
                runs.append(dict(start=start, end=length, **explicit))
            return
        value = None
        if node.tag in {q(W, "t"), q(W, "delText")}:
            value = node.text or ""
        elif node.tag == q(W, "tab"):
            value = "\t"
        elif node.tag in {q(W, "br"), q(W, "cr")}:
            value = "\n"
        elif node.tag == q(W, "noBreakHyphen"):
            value = "\u2011"
        elif node.tag == q(W, "softHyphen"):
            value = "\u00ad"
        if value is not None:
            pieces.append(value)
            length += len(value)
        else:
            for child in node:
                walk(child)

    walk(paragraph)
    return "".join(pieces), runs


def paragraph_format(paragraph, style_names):
    result = {}
    props = paragraph.find(q(W, "pPr"))
    if props is None:
        return result
    style = attr(props.find(q(W, "pStyle")), "val")
    if style is not None:
        result["paragraph_style"] = style
        if style in style_names:
            result["paragraph_style_name"] = style_names[style]
    for tag, key in (("jc", "alignment"), ("outlineLvl", "outline_level")):
        value = attr(props.find(q(W, tag)), "val")
        if value is not None:
            result[key] = value
    for tag, key in (("spacing", "spacing_xml"), ("ind", "indent_xml")):
        node = props.find(q(W, tag))
        if node is not None and node.attrib:
            result[key] = {name.split("}")[-1]: value for name, value in node.attrib.items()}
    numbering = props.find(q(W, "numPr"))
    if numbering is not None:
        explicit = {}
        for tag in ("numId", "ilvl"):
            value = attr(numbering.find(q(W, tag)), "val")
            if value is not None:
                explicit[tag] = value
        if explicit:
            result["numbering_xml"] = explicit
    return result


TRANSPARENT_BLOCKS = {q(W, name) for name in ("sdt", "sdtContent", "customXml", "ins", "del", "moveFrom", "moveTo")}


def contained_blocks(node, wanted):
    """Descend through wrappers, never into another target block's children."""
    for child in node:
        if child.tag in wanted:
            yield child
        elif child.tag in TRANSPARENT_BLOCKS:
            yield from contained_blocks(child, wanted)


def inspect_docx_features(source, root):
    tags = {node.tag for node in root.iter()}
    checks = [
        ({q(W, n) for n in ("ins", "del", "moveFrom", "moveTo", "pPrChange", "rPrChange", "tblPrChange", "trPrChange", "tcPrChange")},
         "含修订：按 XML 顺序保留可读取文字，包括删除文字；未重建接受/拒绝修订后的视图。"),
        ({q(W, n) for n in ("drawing", "pict", "object")},
         "含图片、绘图或嵌入对象：未读取对象内部内容、图中文字或版面关系，需人工核对/OCR。"),
        ({q(W, "txbxContent")}, "含文本框：未将文本框内容混入正文；其内容和阅读顺序需人工提取。"),
        ({q(M, "oMath"), q(M, "oMathPara")}, "含公式：未可靠提取公式结构或公式文字，需人工核对。"),
        ({q(W, "altChunk")}, "含 altChunk 外部内容部件：未展开其内容。"),
        ({q(W, "sym")}, "含字体编码符号：未推断字形对应的 Unicode 文字。"),
        ({q(W, "numPr")}, "自动列表编号/符号未展开为正文文字；仅保留明确的编号属性。"),
    ]
    for wanted, message in checks:
        if tags & wanted:
            warn(source, message, partial=True)
    if tags & {q(W, "instrText"), q(W, "fldSimple"), q(W, "fldChar")}:
        warn(source, "域仅提取已有文字结果；未计算或刷新目录、日期、交叉引用等域。")
    if tags & {q(W, "footnoteReference"), q(W, "endnoteReference")}:
        warn(source, "脚注/尾注按独立部件列出；正文中的自动注号及关联关系需人工核对。", partial=True)


def extract_docx(source, data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = set(archive.namelist())
        if "word/document.xml" not in members:
            raise ExtractionError("DOCX 缺少 word/document.xml；不是可读取的 Word OOXML 文档。")
        style_names = {}
        if "word/styles.xml" in members:
            try:
                styles = ET.fromstring(archive.read("word/styles.xml"))
                for style in styles.findall(q(W, "style")):
                    sid, name = attr(style, "styleId"), attr(style.find(q(W, "name")), "val")
                    if sid is not None and name is not None:
                        style_names[sid] = name
            except (ET.ParseError, KeyError):
                warn(source, "无法读取样式定义；仍保留段落中明确的样式 ID。", partial=True)

        def emit_paragraph(paragraph, anchor, region, force_kind=None, cell_format=None):
            text, runs = paragraph_text(paragraph)
            formatting = paragraph_format(paragraph, style_names)
            formatting["source_part"] = region
            if cell_format:
                formatting["cell_xml"] = cell_format
            if runs:
                formatting["runs"] = runs
            style = formatting.get("paragraph_style", "")
            name = formatting.get("paragraph_style_name", "")
            kind = "paragraph"
            if formatting.get("outline_level") in {str(n) for n in range(9)} or re.match(
                r"^(?:heading\s*[1-9]|标题\s*[1-9]|title|subtitle)$", style + "", re.I
            ) or re.match(r"^(?:heading\s*[1-9]|标题\s*[1-9]|title|subtitle)$", name, re.I):
                kind = "heading"
            elif style.lower() in {"caption", "题注"} or name.lower() in {"caption", "题注"}:
                kind = "caption"
            elif "numbering_xml" in formatting:
                kind = "list_item"
            add_unit(source, force_kind or kind, anchor, text, formatting)

        def walk_blocks(container, prefix, region, force_kind=None, cell_format=None):
            counts = {"paragraph": 0, "table": 0}
            emitted = False
            for block in contained_blocks(container, {q(W, "p"), q(W, "tbl")}):
                if block.tag == q(W, "p"):
                    counts["paragraph"] += 1
                    emit_paragraph(block, prefix + "/paragraph:%d" % counts["paragraph"], region, force_kind, cell_format)
                else:
                    counts["table"] += 1
                    walk_table(block, prefix + "/table:%d" % counts["table"], region)
                emitted = True
            return emitted

        def walk_table(table, prefix, region):
            for row_index, row in enumerate(contained_blocks(table, {q(W, "tr")}), 1):
                for cell_index, cell in enumerate(contained_blocks(row, {q(W, "tc")}), 1):
                    anchor = prefix + "/row:%d/cell:%d" % (row_index, cell_index)
                    cell_format = {}
                    props = cell.find(q(W, "tcPr"))
                    if props is not None:
                        span = attr(props.find(q(W, "gridSpan")), "val")
                        merge = props.find(q(W, "vMerge"))
                        if span is not None:
                            cell_format["grid_span"] = span
                        if merge is not None:
                            cell_format["vertical_merge"] = attr(merge, "val") or "continue"
                    if cell_format:
                        warn(source, "表格行/单元格锚点按 XML 中的实际单元格顺序编号；合并单元格的可视网格需核对。")
                    if not walk_blocks(cell, anchor, region, "table_cell", cell_format):
                        formatting = {"source_part": region}
                        if cell_format:
                            formatting["cell_xml"] = cell_format
                        add_unit(source, "table_cell", anchor, "", formatting)

        document = ET.fromstring(archive.read("word/document.xml"))
        body = document.find(q(W, "body"))
        if body is None:
            raise ExtractionError("DOCX 正文 body 元素缺失。")
        inspect_docx_features(source, document)
        walk_blocks(body, "word/document.xml/body", "body")
        parts = sorted(name for name in members if re.fullmatch(r"word/(?:header|footer)\d*\.xml", name))
        parts.extend(name for name in ("word/footnotes.xml", "word/endnotes.xml", "word/comments.xml") if name in members)
        for part in parts:
            try:
                root = ET.fromstring(archive.read(part))
                inspect_docx_features(source, root)
                if "/header" in part or "/footer" in part:
                    region = "header" if "/header" in part else "footer"
                    walk_blocks(root, part, region)
                    warn(source, "页眉/页脚按独立部件列出；未推断适用节、页次或单双页关系。")
                else:
                    region = "footnote" if "footnotes" in part else "endnote" if "endnotes" in part else "comment"
                    if region == "comment":
                        warn(source, "含批注：提取独立批注文字，但未重建批注范围、线程及正文关联。", partial=True)
                    for entry in root.findall(q(W, region)):
                        identifier = attr(entry, "id")
                        if region != "comment" and (identifier in {"-1", "0"} or attr(entry, "type") is not None):
                            continue
                        walk_blocks(entry, part + "/%s:%s" % (region, identifier if identifier is not None else "unknown"), region)
            except Exception as exc:
                warn(source, "无法完整读取 %s 部件（%s）。" % (part, type(exc).__name__), partial=True)
        if any(name.startswith("word/embeddings/") for name in members):
            warn(source, "含嵌入附件：未读取附件内部内容。", partial=True)
        if any("comments" in name.lower() and name.endswith(".xml") and name != "word/comments.xml" for name in members):
            warn(source, "含扩展批注元数据：未重建现代批注线程或状态。", partial=True)
        warn(source, "DOCX 仅记录明确的段落属性和文字 run 属性；不解析样式继承、主题最终字体、分页或完整排版。")


def available_module(names):
    for name in names:
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
    return None


def extract_pdf(source, data):
    pymupdf = available_module(("pymupdf", "fitz"))
    empty_pages, failed_pages = [], []
    warn(source, "PDF 仅提取文本层；未对图像执行 OCR，表格/公式结构及多栏阅读顺序需人工核对。")

    def emit_page(number, getter):
        try:
            text = getter() or ""
            if text.strip():
                add_unit(source, "other", "page:%d" % number, text)
            else:
                empty_pages.append(number)
        except Exception as exc:
            failed_pages.append(number)
            warn(source, "PDF 第 %d 页读取失败（%s）。" % (number, type(exc).__name__), partial=True)

    if pymupdf is not None:
        with pymupdf.open(stream=data, filetype="pdf") as document:
            if document.needs_pass:
                raise ExtractionError("PDF 需要密码；未尝试绕过访问保护。")
            count = len(document)
            for index in range(count):
                emit_page(index + 1, lambda i=index: document[i].get_text("text", sort=False))
    else:
        pypdf = available_module(("pypdf",))
        if pypdf is None:
            raise ExtractionError("PDF 提取需要可选依赖 PyMuPDF 或 pypdf；未自动安装依赖。")
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("PDF 需要密码；未尝试绕过访问保护。")
        count = len(reader.pages)
        for index in range(count):
            emit_page(index + 1, lambda i=index: reader.pages[i].extract_text())
    if not count:
        raise ExtractionError("PDF 不含页面。")
    if empty_pages:
        shown = ",".join(map(str, empty_pages[:30]))
        if len(empty_pages) > 30:
            shown += " …（共 %d 页）" % len(empty_pages)
        warn(source, "无可提取文字的页：%s。可能是扫描页、图像页或空白页；需 OCR 或人工确认。" % shown)
        source["extraction_status"] = "partial" if source["units"] else "needs_ocr"
    if failed_pages:
        source["extraction_status"] = "partial" if source["units"] else "failed"


def scalar(value):
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def cell_text(value):
    value = scalar(value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def xlsx_sheet_parts(archive):
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {}
    for rel in relationships.findall(q(P, "Relationship")):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target", "")
        member = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        targets[rel.get("Id")] = member
    for sheet in workbook.findall("%s/%s" % (q(S, "sheets"), q(S, "sheet"))):
        member = targets.get(sheet.get(q(R, "id")))
        if member:
            yield sheet.get("name", ""), member


def extract_xlsx(source, data):
    openpyxl = available_module(("openpyxl",))
    if openpyxl is None:
        raise ExtractionError("XLSX 提取需要可选依赖 openpyxl；未自动安装依赖。")
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=False, read_only=False, keep_links=False)
        values = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=False, keep_links=False)
    if recorded:
        warn(source, "openpyxl 报告文件特性兼容性警告；未保证这些特性已完整提取。", partial=True)
    formula_count, missing_cache = 0, 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = set(archive.namelist())
            for name, member in xlsx_sheet_parts(archive):
                try:
                    root = ET.fromstring(archive.read(member))
                    if root.tag != q(S, "worksheet"):
                        warn(source, "工作表 %s 不是普通单元格工作表，未提取其图形等内容。" % name, partial=True)
                        continue
                    sheet, cached_sheet = workbook[name], values[name]
                    # Use stored XML coordinates rather than iterating a possibly
                    # enormous, formatting-inflated worksheet dimension.
                    for node in root.findall("%s/%s/%s" % (q(S, "sheetData"), q(S, "row"), q(S, "c"))):
                        coordinate = node.get("r")
                        if not coordinate:
                            warn(source, "工作表 %s 含无坐标单元格，无法建立可靠锚点。" % name, partial=True)
                            continue
                        cell = sheet[coordinate]
                        formula_node = node.find(q(S, "f"))
                        if cell.value is None and formula_node is None:
                            continue
                        formatting = {}
                        if sheet.sheet_state != "visible":
                            formatting["sheet_state"] = sheet.sheet_state
                        if cell.number_format not in {None, "General"}:
                            formatting["number_format"] = cell.number_format
                        if formula_node is not None or cell.data_type == "f":
                            formula_count += 1
                            formula = cell.value if isinstance(cell.value, str) else getattr(cell.value, "text", None)
                            if formula is None and formula_node is not None and formula_node.text is not None:
                                formula = "=" + formula_node.text
                            if formula is None:
                                formula = ""
                                warn(source, "工作表 %s 的 %s 含不能完整还原的公式对象。" % (name, coordinate), partial=True)
                            formatting["formula"] = formula
                            if formula_node is not None:
                                if formula_node.text is not None:
                                    formatting["formula_xml_text"] = formula_node.text
                                if formula_node.attrib:
                                    formatting["formula_xml_attributes"] = dict(formula_node.attrib)
                            value_node = node.find(q(S, "v"))
                            if value_node is not None and value_node.text is not None:
                                formatting["cached_value_raw"] = value_node.text
                                cached_value = cached_sheet[coordinate].value
                                if cached_value is not None:
                                    formatting["cached_value"] = scalar(cached_value)
                                    formatting["cached_value_status"] = "present"
                                else:
                                    formatting["cached_value_status"] = "raw_only"
                            else:
                                formatting["cached_value_status"] = "unavailable"
                                missing_cache += 1
                            text = formula
                        else:
                            text = cell_text(cell.value)
                        if cell.hyperlink is not None:
                            target = cell.hyperlink.target or cell.hyperlink.location
                            if target is not None:
                                formatting["hyperlink"] = target
                        # JSON quoting makes sheet names containing /, :, or newline unambiguous.
                        anchor = "sheet:%s/cell:%s" % (json.dumps(name, ensure_ascii=False), coordinate)
                        add_unit(source, "table_cell", anchor, text, formatting)
                    if sheet.merged_cells.ranges:
                        warn(source, "工作表 %s 有合并单元格：文字只出现在实际存储值的单元格，需核对合并范围。" % name)
                except Exception as exc:
                    warn(source, "工作表 %s 未完整提取（%s）。" % (name, type(exc).__name__), partial=True)
            if any(name.startswith(("xl/media/", "xl/charts/", "xl/embeddings/")) for name in members):
                warn(source, "XLSX 含图片、图表或嵌入对象：未提取其内部文字/数据含义。", partial=True)
            if any("comment" in name.lower() for name in members):
                warn(source, "XLSX 含批注：本工具未提取批注文字和关联。", partial=True)
    finally:
        workbook.close()
        values.close()
    if formula_count:
        warn(source, "公式保留原有表达式及可取得的缓存值；缓存值不等于重新计算，可能缺失或过期。")
        if missing_cache:
            warn(source, "%d 个公式单元格无可取得的缓存值；未代替电子表格程序计算。" % missing_cache)
    warn(source, "XLSX 仅输出有值/公式的单元格；日期等使用可读取值，不保证与 Excel 显示文本或完整排版一致。")


def extract_source(path, role, number, encoding):
    identifier = ("R" if role == "reference" else "M") + "%03d" % number
    source = {
        "id": identifier,
        "role": role,
        "path": str(path),
        "sha256": None,
        "extraction_status": "ok",
        "warnings": [],
        "units": [],
    }
    try:
        data = path.read_bytes()
        source["sha256"] = hashlib.sha256(data).hexdigest()
    except (OSError, ValueError) as exc:
        source["extraction_status"] = "failed"
        warn(source, "无法读取所指定的输入文件（%s）；SHA-256 不可用。" % type(exc).__name__)
        return source
    suffix = path.suffix.lower()
    try:
        if suffix not in SUPPORTED:
            raise ExtractionError("不支持此扩展名；支持 MD/TXT/CSV/TSV/DOCX/PDF/XLSX。")
        if suffix in {".md", ".markdown", ".txt"}:
            extract_plain(source, data, suffix, encoding)
        elif suffix in {".csv", ".tsv"}:
            extract_delimited(source, data, suffix, encoding)
        elif suffix == ".docx":
            extract_docx(source, data)
        elif suffix == ".pdf":
            extract_pdf(source, data)
        elif suffix == ".xlsx":
            extract_xlsx(source, data)
    except ExtractionError as exc:
        source["extraction_status"] = "partial" if source["units"] else "failed"
        warn(source, str(exc))
    except UnicodeError:
        source["extraction_status"] = "failed"
        warn(source, "文本编码无法可靠解码；默认仅识别 Unicode BOM/UTF-8，请用 --encoding 指定真实编码。")
    except Exception as exc:
        source["extraction_status"] = "partial" if source["units"] else "failed"
        # Do not expose exception messages that may contain unrelated local paths
        # or source contents. The category and input's own manifest entry suffice.
        warn(source, "解析未完成（%s）；可能是损坏、受保护或不受支持的文件结构。" % type(exc).__name__)
    if not any(unit["text"].strip() for unit in source["units"]):
        if source["extraction_status"] not in {"failed", "needs_ocr"}:
            source["extraction_status"] = "failed"
        warn(source, "未取得非空文字；空文本不代表来源已成功读取。")
    return source


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", required=True, choices=("reference", "material"))
    parser.add_argument("--out", required=True, type=Path, help="JSON manifest output path")
    parser.add_argument("--overwrite", action="store_true", help="explicitly allow replacing an existing output")
    parser.add_argument("--encoding", help="explicit text/CSV/TSV encoding; default: BOM-aware Unicode/UTF-8")
    parser.add_argument("files", metavar="FILE", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.encoding:
        try:
            codecs.lookup(args.encoding)
        except LookupError:
            parser.error("unknown --encoding")
    try:
        output = args.out.expanduser().absolute()
        inputs = [path.expanduser().absolute() for path in args.files]
        if output.exists() and not args.overwrite:
            parser.error("output already exists; choose another path or use --overwrite")
        for path in inputs:
            same_target = output.resolve() == path.resolve()
            if not same_target and output.exists() and path.exists():
                same_target = os.path.samefile(output, path)
            if same_target:
                parser.error("output must not be any input file, even with --overwrite")
    except OSError as exc:
        print("Output/input path check failed (%s)." % type(exc).__name__, file=sys.stderr)
        return 2
    sources = [extract_source(path, args.role, number, args.encoding) for number, path in enumerate(inputs, 1)]
    payload = {"schema_version": "1.0", "sources": sources}
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive create prevents a default-mode overwrite even if another
        # process created the path after the initial check.
        with output.open("w" if args.overwrite else "x", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
    except (OSError, ValueError) as exc:
        print("Manifest could not be written (%s)." % type(exc).__name__, file=sys.stderr)
        return 2
    for source in sources:
        print("%s %s %s units=%d warnings=%d" % (
            source["id"], source["role"], source["extraction_status"], len(source["units"]), len(source["warnings"])
        ))
    print("Manifest written: %d source(s)." % len(sources))
    return 0 if all(source["extraction_status"] == "ok" for source in sources) else 1


if __name__ == "__main__":
    raise SystemExit(main())
