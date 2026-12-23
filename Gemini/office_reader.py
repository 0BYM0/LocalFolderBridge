"""Read selected OOXML content from the bounded, read-only documents.Package.

The output describes text and worksheet values, not a rendering of Office.
Never expand fields, calculate formulas, or open external relationships.
"""
from bisect import bisect_right
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _attr(element, name, default=""):
    if element is not None:
        for key, value in element.attrib.items():
            if key.rsplit("}", 1)[-1] == name:
                return value
    return default


def _prop(element, key, default=""):
    return _attr(element.find("{*}" + key), "val", default) if element is not None else default


def _on(value):
    return value.strip().lower() not in ("", "0", "false", "off", "no")


def _boolean(value):
    if value.strip().lower() not in {"0", "1", "false", "true", "on", "off", "yes", "no"}:
        raise ValueError
    return _on(value)


def _targets(doc, folder, relationships, pattern):
    # Accept only known in-package paths. Do not resolve URLs or traverse directories.
    targets = {}
    for rel in relationships:
        if rel.get("TargetMode", "Internal").lower() != "internal":
            continue
        target = rel.get("Target", "")
        path = target[1:] if target.startswith("/") else folder + "/" + target
        if re.fullmatch(pattern, path) and path in doc.names:
            targets[rel.get("Id")] = path
    return targets


def _style_parts(doc, folder, relations):
    names = {folder + "/styles.xml"}
    if folder == "word":
        names.add("word/stylesWithEffects.xml")
    for rel in relations:
        kind = rel.get("Type", "").rsplit("/", 1)[-1]
        if kind not in {"styles", "stylesWithEffects"}:
            continue
        target = rel.get("Target", "")
        path = target[1:] if target.startswith("/") else folder + "/" + target
        if (
            rel.get("TargetMode", "Internal").lower() != "internal"
            or not re.fullmatch(folder + r"/[A-Za-z0-9_-]+\.xml", path)
            or path not in doc.names
        ):
            # Missing style definitions make visibility unknowable.
            raise ValueError
        names.add(path)
    return sorted(names.intersection(doc.names))


def _visibility(props):
    if props is None:
        return False
    for item in props.iter():
        tag = _tag(item)
        # A hidden *style* is absent from the gallery, not hidden document text.
        if tag == "hidden" and _tag(props) == "style" and item in props:
            continue
        if tag in {"vanish", "webHidden", "specVanish", "hidden"} and _on(_attr(item, "val", "1")):
            return True
    return False


class _WordStyles:
    """Exclude potentially hidden text even if styles disagree about toggles."""

    def __init__(self, doc):
        self.hidden = set()
        self.defaults = {}
        self.all_hidden = False
        rels = "word/_rels/document.xml.rels"
        relations = doc.xml(rels) if rels in doc.names else ()
        for name in _style_parts(doc, "word", relations):
            styles = doc.xml(name)
            self.all_hidden |= _visibility(styles.find("{*}docDefaults"))
            children = {}
            for style in styles.iterfind("{*}style"):
                ident = _attr(style, "styleId")
                if _on(_attr(style, "default")):
                    self.defaults.setdefault(_attr(style, "type"), set()).add(ident)
                if _visibility(style):
                    self.hidden.add(ident)
                parent = _prop(style, "basedOn")
                if parent:
                    children.setdefault(parent, set()).add(ident)
            # Propagate once per child, terminating even on cyclic references.
            stack = list(self.hidden)
            while stack:
                for child in children.get(stack.pop(), ()):
                    if child not in self.hidden:
                        self.hidden.add(child)
                        stack.append(child)

    def hides(self, element, kind):
        props, ref, style = {
            "p": ("pPr", "pStyle", "paragraph"),
            "r": ("rPr", "rStyle", "character"),
            "tbl": ("tblPr", "tblStyle", "table"),
        }[kind]
        if self.all_hidden:
            return True
        styled = False
        for node in element.iterfind("{*}" + props):
            ident = _prop(node, ref)
            # pPr/rPr formats the paragraph mark. Check actual runs separately.
            if (kind != "p" and _visibility(node)) or ident in self.hidden:
                return True
            styled |= bool(ident)
        return not styled and bool(self.hidden.intersection(self.defaults.get(style, ())))


def _math(node, styles):
    """Linearize a tested subset of OMML. Reject the entire expression on ambiguity."""
    tag = _tag(node)

    def arg(key):
        children = node.findall("{*}" + key)
        if len(children) != 1:
            raise ValueError
        result = _math(children[0], styles)
        if not result.strip():
            raise ValueError
        return result

    if tag == "t":
        return node.text or ""
    if tag == "r" and (styles.hides(node, "r") if styles else _visibility(node)):
        raise ValueError
    if tag in {"oMath", "r", "num", "den", "e", "deg", "sup", "sub"}:
        return "".join(_math(c, styles) for c in node if _tag(c) not in {"rPr", "argPr", "ctrlPr"})
    if tag == "f":
        if _prop(node.find("{*}fPr"), "type", "bar") not in {"bar", "skw", "lin"}:
            raise ValueError  # for example noBar can denote binomial notation
        return r"\frac{" + arg("num") + "}{" + arg("den") + "}"
    if tag in {"sSup", "sSub", "sSubSup"}:
        base = arg("e")
        result = base if len(base) == 1 else "{" + base + "}"
        if tag != "sSup":
            result += "_{" + arg("sub") + "}"
        if tag != "sSub":
            result += "^{" + arg("sup") + "}"
        return result
    if tag == "rad":
        degree = node.find("{*}deg")
        hidden = node.find("{*}radPr/{*}degHide")
        if hidden is not None and _on(_attr(hidden, "val", "1")):
            degree = None
        index = "[" + arg("deg") + "]" if degree is not None and len(degree) else ""
        return r"\sqrt" + index + "{" + arg("e") + "}"
    raise ValueError


_HIDDEN = "已保守跳过隐藏内容或带隐藏属性的样式。"
_MEDIA = "图片、图表或其他嵌入对象未提取，请对照原件。"


def _inline(node, styles, warn, meta):
    tag = _tag(node)
    if tag == "t":
        return node.text or ""
    if tag in {"tab", "br", "cr"}:
        return "\t" if tag == "tab" else "\n"
    if tag in {"del", "moveFrom", "delText", "instrText"}:
        warn("已跳过删除修订或域指令。")
        return ""
    if tag in {"drawing", "pict", "object", "AlternateContent", "sym", "txbxContent"}:
        warn(_MEDIA)
        return ""
    if tag == "oMath":
        meta["math_count"] += 1
        try:
            result = _math(node, styles)
            if result.strip():
                return result
        except ValueError:
            pass
        meta["omitted_math_count"] += 1
        warn("含隐藏或不支持的公式结构，已省略整式，请对照原件。",
             f'第 {meta["paragraph_count"]} 段' if meta["paragraph_count"] else "独立公式")
        return "〔公式未提取〕"
    if tag not in {
        "p", "r", "hyperlink", "smartTag", "sdt", "sdtContent", "ins", "moveTo",
        "fldSimple", "fld", "customXml", "oMathPara", "dir", "bdo",
    }:
        return ""
    if styles and tag in {"p", "r"} and styles.hides(node, tag):
        warn(_HIDDEN)
        return ""
    text = "".join(_inline(child, styles, warn, meta) for child in node)
    if tag == "r" and styles:
        align = _prop(node.find("{*}rPr"), "vertAlign")
        if align in {"superscript", "subscript"} and text:
            return ("^" if align == "superscript" else "_") + "{" + text + "}"
    return text


def _blocks(node, styles, warn, meta):
    tag = _tag(node)
    if tag in {"p", "oMathPara", "oMath"}:
        if tag == "p":
            meta["paragraph_count"] += 1
        yield _inline(node, styles, warn, meta)
        return
    if tag in {"del", "moveFrom"}:
        warn("已跳过删除修订或域指令。")
        return
    if tag in {"chart", "pic", "drawing", "AlternateContent", "oleObj", "altChunk", "object"}:
        warn(_MEDIA)
        return
    if tag in {"sp", "grpSp", "graphicFrame", "cxnSp"}:
        if any(_on(n.get("hidden", "")) for n in node.iterfind("{*}*/{*}cNvPr")):
            warn(_HIDDEN)
            return
    if tag == "tbl":
        if styles and styles.hides(node, "tbl"):
            warn(_HIDDEN)
            return
        meta["table_count"] += 1
    if tag == "tr":
        if _visibility(node.find("{*}trPr")):
            warn(_HIDDEN)
            return
        cells = []
        for cell in node.iterfind("{*}tc"):
            if (cell.find("{*}tcPr/{*}gridSpan") is not None
                    or cell.find("{*}tcPr/{*}vMerge") is not None
                    or any(k in cell.attrib for k in ("gridSpan", "rowSpan", "hMerge", "vMerge"))):
                warn("表格包含合并单元格，列位置需对照原件。")
            cells.append(" / ".join(_blocks(cell, styles, warn, meta)))
        if cells:
            yield "\t".join(cells)
        return
    for child in node:
        yield from _blocks(child, styles, warn, meta)


_BUILTIN = {
    0: "general", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%",
    14: "m/d/yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy",
    18: "h:mm am/pm", 19: "h:mm:ss am/pm", 20: "h:mm", 21: "h:mm:ss",
    22: "m/d/yy h:mm", 49: "@",
}
_UNKNOWN = "未还原部分单元格的格式或区域设置，请核对原始值。"
_FORMULA = "公式未重新计算。箭头后的缓存值可能过期，结果也可能引用其他单元格。"


def _styles(doc, relations):
    names = _style_parts(doc, "xl", relations)
    if not names:
        return []
    if len(names) > 1:
        raise ValueError
    styles = doc.xml(names[0])
    codes = {int(n.get("numFmtId")): n.get("formatCode", "").lower()
             for n in styles.iterfind("{*}numFmts/{*}numFmt")}
    parents = styles.findall("{*}cellStyleXfs/{*}xf")
    result = []
    for xf in styles.iterfind("{*}cellXfs/{*}xf"):
        idx = int(xf.get("xfId", "-1"))
        base = parents[idx] if 0 <= idx < len(parents) else None
        num = xf.get("numFmtId")
        if base is not None and (not num or not _on(xf.get("applyNumberFormat", "1"))):
            num = base.get("numFmtId")
        index = int(num or 0)
        code = codes.get(index, _BUILTIN.get(index))
        private = any(
            _on(_attr(part.find("{*}protection"), "hidden"))
            for part in (xf, base) if part is not None
        )
        result.append((code, private))
    return result


def _masked(code, kind, raw):
    """An empty section can suppress just negative, zero, positive or text cells."""
    if code is None:
        return False
    if len(code) > 512:
        return True
    sections = re.sub(r'"[^"]*"|\\.', "", code).split(";")
    if not any(section.strip() for section in sections):
        return True
    if len(sections) == 1:
        return False
    if kind in {"s", "str", "inlineStr"}:
        return len(sections) >= 4 and "@" not in sections[3]
    blank = [not part.strip() for part in sections[:3]]
    if not any(blank):
        return False
    if not raw or kind != "n" or "[" in code or len(raw) > 64:
        return True
    number = Decimal(raw)
    if number < 0:
        return blank[1]
    return blank[2] if number == 0 and len(blank) == 3 else blank[0]


def _date(value, epoch1904, has_date, has_time, warn):
    if not 0 <= value < 2958466:
        raise ValueError
    days = int(value)
    if not epoch1904 and has_date and days in (0, 60):
        warn("1900 日期系统的序列 0 或虚构闰日 60，已保留原值，不能直接作为公历日期。")
        return None
    parts = []
    if has_date:
        if not epoch1904 and days > 60:
            days -= 1
        base = date(1904, 1, 1) if epoch1904 else date(1899, 12, 31)
        parts.append((base + timedelta(days=days)).isoformat())
    if has_time:
        seconds = ((value % 1) * 86400).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if seconds >= 86400:
            raise ValueError
        minutes, sec = divmod(seconds, 60)
        hours, minute = divmod(int(minutes), 60)
        parts.append(f"{hours:02d}:{minute:02d}:{sec:06.3f}".rstrip("0").rstrip("."))
    return " ".join(parts)


def _formatted(raw, code, epoch1904, warn):
    """Show simple formats with raw value. Avoid inventing a locale for dates."""
    if code in {"general", "@"}:
        return raw
    if code is None or len(raw) > 64 or len(code) > 128:
        warn(_UNKNOWN)
        return raw
    try:
        number = Decimal(raw)
        if not number.is_finite() or abs(number.adjusted()) > 100:
            raise ValueError
        pattern = re.fullmatch(r"(#,##)?(0{1,32})(?:\.(0{1,12}))?(%?)", code)
        if pattern:
            places = len(pattern[3] or "")
            rounded = (number * (100 if pattern[4] else 1)).quantize(
                Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP
            )
            value = format(rounded, ("," if pattern[1] else "") + f".{places}f")
            width = len(pattern[2]) + (1 + places if places else 0) + int(value.startswith("-"))
            shown = value.zfill(width) + pattern[4]
        else:
            # Excel distinguishes month and minute by context. Only classify simple patterns.
            cleaned = code.replace("\\", "")
            match = re.fullmatch(
                r"(?:(?P<date>[ymd]{1,4}(?:[-/. ][ymd]{1,4}){1,2}) ?)?"
                r"(?P<time>hh?:mm(?::ss)?(?: am/pm)?)?", cleaned
            )
            if not match or not cleaned or (match["date"] and "m" not in match["date"]):
                raise ValueError
            shown = _date(number, epoch1904, bool(match["date"]), bool(match["time"]), warn)
        if shown is not None and shown != raw:
            return f"{shown}〔原值 {raw}〕"
    except (ValueError, InvalidOperation, OverflowError):
        warn(_UNKNOWN)
    return raw


def _excel_text(node):
    # Never mix East Asian phonetic annotations into a cell's actual text.
    if node is None:
        return ""
    return "".join(
        part.text or "" if _tag(part) == "t" else part.findtext("{*}t", "") for part in node
        if _tag(part) in {"t", "r"}
    )


def _position(reference):
    m = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", reference.upper())
    if not m:
        raise ValueError
    index = 0
    for c in m[1]:
        index = 26 * index + ord(c) - 64
    if index > 16384 or int(m[2]) > 1048576:
        raise ValueError
    return index, int(m[2])


def _address(col, row):
    if not 1 <= col <= 16384 or not 1 <= row <= 1048576:
        raise ValueError
    name = ""
    while col:
        col, digit = divmod(col - 1, 26)
        name = chr(65 + digit) + name
    return name + str(row)


def _merged_followers(root, meta):
    """Index only non-anchor rows per column, never expand a whole rectangle."""
    columns = {}
    width = 0
    for merge in root.iterfind("{*}mergeCells/{*}mergeCell"):
        first, _, last = merge.get("ref", "").partition(":")
        left, top = _position(first)
        right, bottom = _position(last or first)
        width += right - left + 1
        if width > 1_000_000:
            raise OverflowError
        if right < left or bottom < top:
            raise ValueError
        meta["merged_count"] += 1
        for col in range(left, right + 1):
            start = top + int(col == left)
            if start <= bottom:
                columns.setdefault(col, []).append((start, bottom))
    for ranges in columns.values():
        ranges.sort()
        if any(a[1] >= b[0] for a, b in zip(ranges, ranges[1:])):
            raise ValueError
    return columns


def _zero(value):
    return value is not None and Decimal(value) == 0


class _Workbook:
    def __init__(self, doc):
        self.doc = doc
        relationships = doc.xml("xl/_rels/workbook.xml.rels")
        self.formats = _styles(doc, relationships)
        self.strings = []
        if "xl/sharedStrings.xml" in doc.names:
            self.strings = [
                _excel_text(item) for item in doc.xml("xl/sharedStrings.xml").iterfind("{*}si")
            ]
        book = doc.xml("xl/workbook.xml")
        self.epoch1904 = _boolean(_attr(book.find("{*}workbookPr"), "date1904", "0"))
        targets = _targets(doc, "xl", relationships, r"xl/worksheets/sheet\d+\.xml")
        self.sheets = []
        self.hidden_sheets = self.unsupported_sheets = 0
        for sheet in book.iterfind("{*}sheets/{*}sheet"):
            path = targets.get(_attr(sheet, "id"))
            state = sheet.get("state", "visible")
            if state in {"hidden", "veryHidden"}:
                self.hidden_sheets += 1
            elif state != "visible" or not path:
                self.unsupported_sheets += 1
            else:
                self.sheets.append((sheet.get("name", ""), path))

    def _omit_formula(self, expr):
        # A visible formula can still name a hidden sheet or an external file.
        return "!" in expr and (self.hidden_sheets or self.unsupported_sheets or "[" in expr)

    def cell(self, element, style, warn, ref, meta, omitted_groups):
        index = int(style)
        if index == 0 and not self.formats:
            code, private = "general", False
        elif 0 <= index < len(self.formats):
            code, private = self.formats[index]
        else:
            warn("单元格样式缺失，已跳过该单元格。", ref)
            return ""
        val = element.findtext("{*}v", "")
        kind = element.get("t", "n")
        if private or _masked(code, kind, val):
            warn(_HIDDEN)
            return ""
        if kind == "s":
            idx = int(val)
            if not 0 <= idx < len(self.strings):
                raise ValueError
            val = self.strings[idx]
        elif kind == "inlineStr":
            val = _excel_text(element.find("{*}is"))
        elif kind == "n" and val:
            val = _formatted(val, code, self.epoch1904, lambda message: warn(message, ref))
        elif kind == "b" and val in ("0", "1"):
            val = ("TRUE" if val == "1" else "FALSE") + f"〔原值 {val}〕"
        formula = element.find("{*}f")
        if formula is not None:
            expr_text = formula.text or ""
            if self._omit_formula(expr_text) or formula.get("si") in omitted_groups:
                warn("跨表或外部引用的可见范围不明，已省略公式和缓存值。", ref)
                return ""
            meta["formula_count"] += 1
            warn(_FORMULA, ref)
            if not expr_text:
                warn("共享或特殊公式未展开，请查原表。", ref)
            if val:
                meta["cached_count"] += 1
            else:
                warn("公式无可用缓存值，请查原表。", ref)
            expr = "=" + expr_text if expr_text else "〔公式未展开〕"
            val = expr + (" → " + val if val else "")
        return val

    def rows(self, path, warn, meta):
        root = self.doc.xml(path)
        # Only the master carries the expression. A follower may still carry a cache.
        omitted_groups = {
            f.get("si") for f in root.iterfind(".//{*}f")
            if "si" in f.attrib and self._omit_formula(f.text or "")
        }
        if self.hidden_sheets:
            warn(f"已跳过 {self.hidden_sheets} 张隐藏工作表，页号仅按可读工作表计。")
        if self.unsupported_sheets:
            warn(f"有 {self.unsupported_sheets} 张工作表无法读取，页号仅按可读工作表计。")
        if (root.find("{*}autoFilter") is not None or root.find("{*}tableParts") is not None
                or _on(_attr(root.find("{*}sheetPr"), "filterMode"))):
            warn("可能有筛选条件，仅按文件中保存的隐藏标记过滤，未重新执行筛选。")
        if root.find("{*}drawing") is not None or root.find("{*}oleObjects") is not None:
            warn(_MEDIA)
        merged = _merged_followers(root, meta)
        if meta["merged_count"]:
            warn("合并单元格只读取左上角值，不向其他行列填充。")
        if root.find("{*}conditionalFormatting") is not None:
            warn("未还原条件格式，显示值可能与 Excel 不同。")
        default_hidden = _on(_attr(root.find("{*}sheetFormatPr"), "zeroHeight"))
        hidden = bytearray(16385)
        column_styles = {}
        for col in root.iterfind("{*}cols/{*}col"):
            start, end = int(col.get("min")), int(col.get("max"))
            if not 1 <= start <= end <= 16384:
                raise ValueError
            if _on(col.get("hidden", "")) or _zero(col.get("width")):
                hidden[start:end + 1] = b"\1" * (end - start + 1)
                warn(_HIDDEN)
            if "style" in col.attrib:
                column_styles.update(dict.fromkeys(range(start, end + 1), col.get("style")))
        row_num = 0
        for row in root.iterfind(".//{*}row"):
            row_num = int(row.get("r", row_num + 1))
            if _on(row.get("hidden", "1" if default_hidden else "0")) or _zero(row.get("ht")):
                warn(_HIDDEN)
                continue
            values = []
            col = 0
            for cell in row.iterfind("{*}c"):
                ref = cell.get("r", "")
                if ref:
                    col, row_num = _position(ref)
                else:
                    col += 1
                    ref = _address(col, row_num)
                if hidden[col]:
                    continue
                if col in merged:
                    ranges = merged[col]
                    idx = bisect_right(ranges, (row_num, 1048576)) - 1
                    if idx >= 0 and ranges[idx][1] >= row_num:
                        continue
                style = cell.get("s", row.get("s", column_styles.get(col, "0")))
                val = self.cell(cell, style, warn, ref, meta, omitted_groups)
                if val:
                    if not meta["first_cell"]:
                        meta["first_cell"] = ref
                    meta["last_cell"] = ref
                    values.append(ref + " " + val)
            if values:
                yield "\t".join(values)


def _slides(doc):
    parts = {"ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"}
    if parts & doc.names:
        if not parts <= doc.names:
            raise ValueError
        rels = doc.xml("ppt/_rels/presentation.xml.rels")
        targets = _targets(doc, "ppt", rels, r"ppt/slides/slide\d+\.xml")
        ids = doc.xml("ppt/presentation.xml").iterfind("{*}sldIdLst/{*}sldId")
        for slide in ids:
            ident = next((v for k, v in slide.attrib.items() if k.endswith("}id")), None)
            if ident not in targets:
                raise ValueError
            yield targets[ident]
    else:
        numbered = [
            (int(m[1]), name)
            for name in doc.names
            if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name))
        ]
        for _, name in sorted(numbered):
            yield name


class OfficeReader:
    def __init__(self, package, kind):
        self.doc, self.kind = package, kind
        if kind == "docx":
            self.styles = _WordStyles(package)
            self.count = 1
        elif kind == "xlsx":
            self.book = _Workbook(package)
            self.count = len(self.book.sheets)
        elif kind == "pptx":
            self.slides = list(_slides(package))
            self.count = len(self.slides)
        else:
            raise ValueError

    def render(self, zero_index, warn):
        """Consume lines before inspecting metadata. Counts describe scanned structure only."""
        seen = set()

        def notice(message, location=""):
            if message not in seen:
                seen.add(message)
                warn((f"首处 {location}。 " if location else "") + message)

        # Each segment retains its own metadata even when the reader advances.
        self.metadata = meta = {}
        if self.kind == "xlsx":
            meta.update(hidden_sheets=self.book.hidden_sheets,
                        unsupported_sheets=self.book.unsupported_sheets,
                        date_system="1904" if self.book.epoch1904 else "1900",
                        first_cell=None, last_cell=None, formula_count=0,
                        cached_count=0, merged_count=0)
            label, path = self.book.sheets[zero_index]
            return label, self.book.rows(path, notice, meta)
        meta.update(paragraph_count=0, table_count=0, math_count=0, omitted_math_count=0)
        if self.kind == "docx":
            if any(n.startswith(("word/header", "word/footer", "word/footnotes", "word/endnotes",
                                 "word/comments")) for n in self.doc.names):
                notice("仅提取正文，不含页眉页脚、脚注尾注或批注。")
            root = self.doc.xml("word/document.xml")
            return "文档正文", _blocks(root, self.styles, notice, meta)
        if any(n.startswith("ppt/notesSlides/") for n in self.doc.names):
            notice("未提取幻灯片备注。")
        label = f"幻灯片 {zero_index + 1}"
        root = self.doc.xml(self.slides[zero_index])
        meta["hidden"] = not _boolean(root.get("show", "1"))
        if meta["hidden"]:
            notice("已跳过隐藏幻灯片。")
            return label, ()
        return label, _blocks(root, None, notice, meta)
