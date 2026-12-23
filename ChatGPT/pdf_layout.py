"""Conservative layout inference. Only the native-text path sees PDF operators."""
from __future__ import annotations

import math
import re
from statistics import median
from typing import NamedTuple


MAX_FRAGMENTS = 4096
MEASUREMENT = re.compile(r"[-+−±]?\s*\d+(?:[.,]\d+)?(?:[Ee][-+]?\d+)?(?:\s*[%a-zA-Z/]+)?")
FORMULA = re.compile(r"[=∑√∫∏∞≤≥≠^²³⁰⁴-⁹₀-₉]")


class Fragment(NamedTuple):
    x: float
    y: float  # increases downward
    size: float
    text: str


def _arrange(text, pieces, width, label, notices):
    """Require a regular, separated grid and the same non-space text as the engine."""
    if len(pieces) < 2:
        return text
    unit = median(piece.size for piece in pieces)
    rows = []
    for piece in sorted(pieces, key=lambda p: p.y):
        if not rows or piece.y - rows[-1][0].y > .45 * unit:
            rows.append([])
        rows[-1].append(piece)
    for row in rows:
        row.sort(key=lambda p: p.x)

    if not any(b.x - a.x >= 3 * unit for row in rows for a, b in zip(row, row[1:])):
        return text
    uncertain = f"{label}多列位置或表头不确定，保留提取顺序。请用 read_image 核对读序和列名。"
    anchors = [p.x for p in rows[0]]
    aligned = (len(rows) >= 2 and 2 <= len(anchors) <= 12
               and all(b - a >= 3 * unit for a, b in zip(anchors, anchors[1:]))
               and all(len(row) == len(anchors)
                       and all(abs(p.x - x) <= unit for p, x in zip(row, anchors))
                       for row in rows))
    if not aligned or "".join(text.split()) != "".join("".join(p.text.split()) for p in pieces):
        notices.append(uncertain)
        return text

    cells = [[p.text for p in row] for row in rows]
    # Do not infer column labels from previous pages. Two-column tables have
    # priority over prose to keep the row label attached to its measurement.
    values = all(MEASUREMENT.fullmatch(c) for row in cells[1:] for c in row[1:])
    if values and all(not MEASUREMENT.fullmatch(c) for c in cells[0]):
        notices.append(f"{label}按位置推断表格，每行用制表符分列。请用 read_image 核对表头和数值。")
        return "\n".join("\t".join(row) for row in cells)
    if (len(anchors) == 2 and len(rows) >= 3 and anchors[1] - anchors[0] >= width * .32
            and all(not MEASUREMENT.fullmatch(c) for row in cells for c in row)):
        notices.append(f"{label}按位置推断双栏，先左后右。请用 read_image 核对读序。")
        return "\n".join(c for column in zip(*cells) for c in column)
    notices.append(uncertain)
    return text


def native_text(page, label, notices):
    from pypdf import mult

    pieces = []
    unsupported = bool(page.rotation)

    def visit(value, cm, tm, font, size):
        nonlocal unsupported
        value = value.strip()
        if not value or unsupported:
            return
        a, b, c, d, x, y = mult(tm, cm)
        em = size * d
        if (len(pieces) >= MAX_FRAGMENTS or "\n" in value or "\r" in value
                or a <= 0 or em <= 0 or b or c or not all(map(math.isfinite, (x, y, em)))):
            unsupported = True
            return
        pieces.append(Fragment(x, -y, em, value))

    text = page.extract_text(visitor_text=visit) or ""
    if not text.strip():
        return text
    if "\ufffd" in text or "\x00" in text:
        notices.append(f"{label}文字层含无法解码的字符，请用 ocr=true 或 read_image 核对。")
    # A small raised/lowered fragment may be a separate exponent, not a new row.
    script = any(min(a.size, b.size) <= .8 * max(a.size, b.size)
                 and 0 < abs(a.y - b.y) < max(a.size, b.size)
                 for a, b in zip(pieces, pieces[1:]))
    if script or FORMULA.search(text):
        notices.append(f"{label}疑似公式或上下标，保留文字层顺序。请用 read_image 核对符号和指数。")
        return text
    if unsupported:
        notices.append(f"{label}无法可靠定位文字块，保留文字层顺序。请用 read_image 核对版面。")
        return text
    return _arrange(text, pieces, float(page.cropbox.width), label, notices)


def deskew_angle(image):
    """Look for concentrated horizontal ink bands on a small copy."""
    from PIL import Image

    sample = image.convert("L")
    sample.thumbnail((600, 600))
    ink = sample.point([255] * 160 + [0] * 96)

    def score(angle):
        rotated = ink.rotate(angle, expand=True)
        bands = rotated.resize((1, rotated.height), Image.Resampling.BOX)
        return sum((n * rotated.width) ** 2 for n in bands.tobytes())

    scores = {angle: score(angle) for angle in range(-10, 11)}
    best = max(scores, key=scores.get)
    return best if scores[best] > 1.2 * scores[0] else 0


def _ocr_fragments(api, text):
    """Join nearby words using their original separators. Stop at wide gutters."""
    from tesserocr import RIL

    it = api.GetIterator()
    pieces = []
    pos = right = 0
    for _ in range(MAX_FRAGMENTS):
        if not it:
            break
        box = it.BoundingBox(RIL.WORD)
        word = it.GetUTF8Text(RIL.WORD)
        if not box or not word:
            return []
        start = text.find(word, pos)
        if start < 0 or text[pos:start].strip():
            return []
        x, top, end, bottom = box
        height = max(1, bottom - top)
        sep = text[pos:start]
        if (pieces and "\n" not in sep and x >= pieces[-1].x
                and x - right <= 1.6 * max(height, pieces[-1].size)):
            prev = pieces[-1]
            pieces[-1] = prev._replace(text=prev.text + sep + word)
        else:
            pieces.append(Fragment(x, (top + bottom) / 2, height, word))
        right = end
        pos = start + len(word)
        if not it.Next(RIL.WORD):
            break
    return pieces if not text[pos:].strip() else []


def ocr_layout(api, text, width, label, notices):
    if not text.strip():
        notices.append(f"{label} OCR 未识别出文字，请用 read_image 检查原页。")
        return text
    try:
        pieces = _ocr_fragments(api, text)
    except RuntimeError:  # Tesseract can return an empty iterator on sparse pages.
        pieces = []
    if pieces:
        text = _arrange(text, pieces, width, label, notices)
    else:
        notices.append(f"{label} OCR 字词未能逐一定位，请用 read_image 核对读序。")
    measurements = []
    signs = []
    for n, line in enumerate(text.split("\n"), 1):
        if re.search(r"\d", line):
            measurements.append(n)
        # A faint sign can disappear entirely between a value and its error.
        if (re.search(r"[+±−土士]|(?:^|\s)-\s*\d", line)
                or ("\t" not in line and len(re.findall(r"\d+[.,]\d+", line)) >= 2)):
            signs.append(n)

    def locations(numbers):
        return "、".join(f"第 {n} 行" for n in numbers[:6]) + ("等" if len(numbers) > 6 else "")

    risks = []
    if signs:
        risks.append(f"{locations(signs)}的 ±、加减号可能混淆或缺失")
    if measurements:
        risks.append(f"{locations(measurements)}的数字、小数点和单位需核对")
    detail = "，".join(risks) or "文字可能有误"
    notices.append(f"{label} OCR {detail}。行号按本页识别文本计，请用 read_image 核对原页及公式。")
    return text
