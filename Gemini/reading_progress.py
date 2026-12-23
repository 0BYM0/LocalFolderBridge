"""Per-task local coverage. Store intervals and fixed notices only, never bodies."""
import csv
import io


def delimited(path, text, stop):
    """Only describe a validated prefix from the beginning, without assuming a header."""
    if not path.lower().endswith((".csv", ".tsv")) or len(text) > 1_000_000:
        return None
    stream = io.StringIO(text, newline="")
    rows = csv.reader(stream, delimiter="\t" if path.lower().endswith(".tsv") else ",", strict=True)
    count = complete = previous = 0
    width = None
    partial = False
    try:
        for row in rows:
            if width is None:
                width = len(row)
            if width < 2 or len(row) != width or count >= 50000:
                return None
            count += 1
            if stream.tell() <= stop:
                complete += 1
            elif not partial and complete == count - 1:
                partial = stop > previous
            previous = stream.tell()
    except csv.Error:
        return None
    if count:
        return {"complete": complete, "total": count, "partial": partial, "includes_first_row": True}


def _merge(spans, interval):
    result = []
    for a, b in sorted(spans + [interval]):
        if a >= b:
            continue
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(b, result[-1][1]))
        else:
            result.append((a, b))
    return result


def _page_gap(unit):
    spans = unit["spans"]
    prefix = spans[0][1] if spans and spans[0][0] == 0 else 0
    if unit.get("hidden") or (prefix and unit.get("end") == prefix):
        return None
    return prefix


def _describe(row, data):
    kind, total = data["type"], data["pages"]
    current = row["units"]
    best = {}
    for (page, source), unit in current.items():
        span = sum(y-x for x, y in unit["spans"])
        score = (_page_gap(unit) is None, span)
        if page not in best or score > best[page][0]:
            best[page] = (score, unit)
    # Never add two representations of the same page together.
    finished = sum(x[0][0] for x in best.values())
    hidden = sum(bool(u.get("hidden")) for _, u in best.values())
    complete = 0 if row["limited"] else finished - hidden
    covered = sum(score[1] for score, _ in best.values())
    first_gap = None
    for page in range(1, total + 1):
        missing_at = _page_gap(best[page][1]) if page in best else 0
        if missing_at is not None:
            first_gap = (page, missing_at)
            break
    row.update(complete=complete, covered=covered, first_gap=first_gap, missing=None)
    all_text = complete > 0 and complete + hidden == total
    risk = list(row["warnings"])
    more = []
    if kind in ("text", "docx"):
        size = best[1][1].get("length")
        label = "正文" if kind == "docx" else "文字"
        if size is not None and not row["limited"]:
            row["missing"] = max(0, size-covered)
        if data.get("empty_file"):
            summary = "空文件 · 0 字符"
            first_gap = row["first_gap"] = None
        elif size == 0:
            summary = "未提取到文字"
        elif all_text:
            summary = f"{label}已取齐 · {covered:,} 字符"
        else:
            denom = f" / {size:,}" if size is not None else ""
            summary = f"{label}已覆盖 {covered:,}{denom} 字符"
            if row["missing"] and first_gap:
                summary += f" · 缺 {row['missing']:,}"
        if first_gap and size != 0:
            more.append(f"从第 {first_gap[1]+1:,} 字符继续，offset={first_gap[1]}。")
        if data.get("records"):
            info = data["records"]
            summary += f" · 首段完整记录 {info['complete']}/{info['total']}（含首行）"
            if info["partial"]:
                summary += " · 下条未完"
    else:
        label = {"pdf":"页", "xlsx":"可读工作表", "pptx":"幻灯片"}.get(kind, "单元")
        summary = f"{label}文字取齐 {complete}/{total-hidden}" if not row["limited"] else f"{label}记录受限"
        if hidden:
            summary += f" · 跳过 {hidden} 张隐藏页"
        if kind == "xlsx":
            summary += " · 公式未重算"
        if kind == "pdf":
            page = data["ranges"][-1]["page"]
            if page in best and _page_gap(best[page][1]) is not None:
                n = data["ranges"][-1]
                summary = f"第 {page} 页本次 {n['end']-n['start']} 字符 · 全文 {total} 页 · 本页待补"
            if any(k[1] == "ocr" for k in current):
                summary += " · OCR"
        if first_gap:
            more.append(f"最早缺口在第 {first_gap[0]} 单元，offset={first_gap[1]}。")
        start, stop = data["ranges"][-1]["page"] + 1, min(total, data["page"]+data["requested_units"]-1)
        if start <= stop:
            more.append(f"本次第 {start}–{stop} 单元未返回。")
    if row["limited"]:
        risk.insert(0, "记录已达上限，仅有部分范围，请重新核对。")
    if risk:
        summary += " · 需核对"
    for (p, src), unit in sorted(current.items()):
        if len(more) >= 60:
            more.append("详情仅展示前 60 行。")
            break
        ranges = "、".join(f"{a+1:,}–{b:,}" for a,b in unit["spans"])
        note = ranges or ("隐藏，跳过" if unit.get("hidden") else "未取得文字")
        name = {"pdf":"页", "xlsx":"张工作表", "pptx":"张幻灯片"}.get(kind, "单元")
        where = " · ".join(v for v in (unit.get("label"), unit.get("cells")) if v)
        if where:
            where += " · "
        more.append(f"第 {p} {name} · {where}{'画面识别' if src=='ocr' else '文字'} · {note}")
    row.update(summary=summary, detail="\n".join([summary, *risk, *more]),
               review=bool(risk), risk="；".join(risk))


def record_read(grant, data):
    """Must run under gate.lock. The version suffix binds both file and bytes."""
    book = grant.progress
    content = data["version"][1:]
    path = data["path"]
    alias = next((p for p, v in book.items() if v.get("content") == content), path)
    row = book.pop(alias, {})
    book.pop(path, None)
    if row.get("content") != content:
        row = dict(content=content, units={}, warnings=[], limited=False)
    for warning in data.get("warnings", ()):
        if warning not in row["warnings"] and len(row["warnings"]) < 10:
            row["warnings"].append(warning[:240])
    for part in data["ranges"]:
        key = (part["page"], part["source"])
        units = row["units"]
        if key not in units and len(units) >= 512:
            row["limited"] = True
            break
        unit = units.setdefault(key, {"spans":[]})
        a = part["offset"]
        b = a + part["end"] - part["start"]
        spans = _merge(unit["spans"], (a, b))
        if len(spans) > 32:
            row["limited"] = True
        unit["spans"] = spans[:32]
        if data["type"] == "xlsx":
            unit["label"] = part.get("label", "")[:200]
            meta = part.get("office", {})
            if meta.get("first_cell") and meta.get("last_cell"):
                unit["cells"] = f'{meta["first_cell"]} 至 {meta["last_cell"]}'
        if part.get("office", {}).get("hidden"):
            unit["hidden"] = True
        if part["unit_end"]:
            unit["end"] = unit["length"] = b
        elif part.get("length") is not None:
            unit["length"] = part["length"]
    _describe(row, data)
    book[alias] = row
    if len(book) > 100:
        del book[next(iter(book))]
    return row
