"""Bounded local reads. Retain only keyed digests between requests, never bodies."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import re
import secrets
import threading
import time

from documents import MAX_OFFSET, extract
from delivery import staging
from reading_progress import delimited, record_read
from filesystem import MAX_READ, Denied, Tree, pin_batch_file, read_bytes, rel_path
from record_context import MAX_CONTEXT_SOURCE, folded_context, record_header, requested_context


_SALT = secrets.token_bytes(32)
_OCR_FAILURES = {"ocr_failed", "parse_timeout", "busy"}
SHORT_FILE_CHARS = 1024
DEFAULT_READ_CHARS = 7000


def _append_tail(data, value, budget):
    """Keep source coordinates separate from positions in the joined preview."""
    separator = "\n…\n"
    head = data["ranges"][0]
    gap = head["end"]
    room = budget - gap - len(separator)
    at = len(value) - room
    if value[at - 1] != "\n":
        newline = value.find("\n", at, at + room // 2)
        if newline >= 0:
            at = newline + 1
    head["first_line"] = 1
    start = gap + len(separator)
    data["text"] += separator + value[at:]
    data["ranges"].append(dict(head, offset=at, start=start, end=len(data["text"]),
                               first_line=1 + value.count("\n", 0, at), unit_end=True))
    data["returned_chars"] += len(value) - at
    data["omitted"] = {"start": gap, "end": at}
    data["next"].update(max_chars=min(32000, at - gap), stop_offset=at)


def _digest(*keys):
    return hashlib.blake2s(repr(keys).encode(), key=_SALT, digest_size=16)


def _domain(grant):
    # The scope reference is fresh per discovery, bounded to one root and connection.
    return getattr(grant, "locator", "") or getattr(grant, "key", "")


def _version(grant, raw, identity, ocr=False):
    # Preserve the 32-character MCP marker contract. Authorizations are separate.
    h = _digest("extract-v2", _domain(grant), identity)
    h.update(raw)
    return ("O" if ocr else "T") + h.hexdigest()[:31]


def _verify(expected, current, offset):
    if not expected or expected == current:
        return False
    if (expected in ("O"+current[1:], "T"+current[1:])):
        if offset:
            raise Denied("method_changed", "读取方式已变，请从该页开头重新定位，不沿用原偏移。")
        return True
    _change()


def _check_content(grant, kind, raw):
    # An ASCII PDF renamed to .txt may otherwise pass the plain-text decoder.
    if (kind == "text" and (raw.lstrip().startswith(b"%PDF-") or getattr(grant, "visual_only", False))
            and re.search(rb"%PDF-\d\.\d", raw) and (b"%%EOF" in raw or b"endobj" in raw)):
        raise Denied("unsupported", "疑似 PDF 的内容不能作为纯文本读取，请核对文件类型。")


def _change():
    raise Denied("file_changed", "授权、文件对象或内容已变化。请重新核对该文件，从第一页开始读取。")


_ADVICE = {
    "image_not_searched": "图片未搜正文，请用 read_image 查看首帧。",
    "unsupported": "不支持正文检索，请核对格式。裸数据需要布局、字节序与单位说明。",
    "size_limit": "超过本机上限，请提供较小的副本。",
    "encrypted": "加密文件，请在本机提供已解密副本。",
    "encoding": "无法可靠解码，请确认编码后另存为 UTF-8。",
    "unreadable": "文件损坏、格式不符或不可读，请检查原件。",
    "oversize": "解码后超过安全上限，请拆分后复核。",
    "parse_timeout": "解析超时，请缩小范围或拆分。",
    "ocr_failed": "识别未完成，请核对原页图像。",
    "busy": "解析忙，请稍后单独重试。",
}


def _coverage(tree):
    return {"scan_capped": tree.capped, "scan_reasons": sorted(tree.reasons),
            "filtered": tree.filtered, "inaccessible_subfolders": tree.skipped}


class Library:
    def __init__(self, permissions):
        self.gate = permissions
        self.recent = OrderedDict()
        self.lock = threading.RLock()

    def _remember(self, key, value):
        with self.lock:
            self.recent[key] = value
            self.recent.move_to_end(key)
            if len(self.recent) > 512:
                self.recent.popitem(last=False)

    def _previous(self, key):
        with self.lock:
            return self.recent.get(key)

    def _entries(self, grant, tree, start, snapshot, scope, search=False, resume=None):
        """Hash the ordered prefix including item metadata. Verify before emitting a later page."""
        h = _digest(_domain(grant), scope)
        key = h.digest()
        if start and not snapshot and getattr(grant, "locator", ""):
            raise Denied("listing_changed", "请传入本次查询返回的 snapshot。")
        expected = snapshot or (self._previous((key, start)) if start else None)
        if start and not expected:
            raise Denied("listing_changed", "缺少本次查询的有效游标，请从头重新列出或检索。")
        i = 0
        for item in tree:
            # Count every visible file in the cursor, including reported skips.
            if search and item["type"] == "folder":
                continue
            before = h.hexdigest()
            actual = _digest(before, item, resume).hexdigest() if resume else before
            if i == start and expected and expected != actual:
                raise Denied("listing_changed", "目录、授权或查询条件已变化，请从头重新列出或检索。")
            h.update(_digest(item).digest())
            if i >= start:
                yield i, item, before, key
            i += 1
        if i <= start and expected and (resume or i != start or h.hexdigest() != expected):
            raise Denied("listing_changed", "上次的目录位置已失效，请重新核对清单。")

    def listing(self, grant, subfolder="", recursive=False, pattern="*", offset=0, limit=60, snapshot=""):
        tree = Tree(grant.root, subfolder, recursive, pattern, lambda: self.gate.check(grant), with_stamp=True)
        entries, weight, cursor, token = [], 0, None, None
        scope = ("list", tree.initial, recursive, pattern)
        for i, item, before, key in self._entries(grant, tree, offset, snapshot, scope):
            weight += len(item["path"]) + 64
            if len(entries) >= limit or weight > 18000:
                cursor, token = i, before
                self._remember((key, i), before)
                break
            item.pop("stamp")
            if item["type"] == "metadata_only":
                item["skip_reason"] = "unsupported"
            elif item["type"] == "image":
                item["skip_reason"] = "image_not_searched"
            elif item["type"] in MAX_READ and item["bytes"] > MAX_READ[item["type"]]:
                item["skip_reason"] = "size_limit"
            entries.append(item)
        self.gate.check(grant)
        return {"entries": entries, "next_offset": cursor, "snapshot": token, **_coverage(tree),
                "skip_advice": {e["skip_reason"]: _ADVICE[e["skip_reason"]] for e in entries if "skip_reason" in e},
                "note": "仅列允许查看的项目。仅需更多条目且 next_offset 非空时用它和 snapshot 续查。扫描受限时请缩小 subfolder。"}

    def read(self, grant, path, page=1, offset=0, max_chars=DEFAULT_READ_CHARS, page_count=1,
             version="", ocr=False, bookends=False, stop_offset=0, *, expected_stamp="", retain_window=False):
        path = rel_path(path, file=True)
        self.gate.check(grant)
        kind, raw, identity = read_bytes(grant.root, path, expected_stamp=expected_stamp, with_identity=True)
        _check_content(grant, kind, raw)
        if bookends and (kind != "text" or page != 1 or offset or page_count != 1 or max_chars < 128 or ocr):
            raise Denied("invalid_input", "首尾片段仅支持纯文本，从头开始，max_chars 至少 128。其他情况请使用普通读取。")
        # Apply the local policy before choosing a cache key, version or page budget.
        ocr = ocr or (kind == "pdf" and getattr(grant, "visual_only", False))
        key = _digest("read", getattr(grant, "key", ""), path.lower(), ocr).digest()
        if offset and not version and getattr(grant, "locator", ""):
            raise Denied("file_changed", "续读时请保留上次返回的 version。")
        previous = self._previous(key)
        expected = version or (previous if page > 1 or offset else None)
        current = _version(grant, raw, identity, ocr)
        switched = _verify(expected, current, offset)
        if kind == "pdf" and not version and offset and not previous:
            opposite = self._previous(_digest("read", grant.key, path.lower(), not ocr).digest())
            if opposite:
                _verify(opposite, current, offset)
        try:
            doc = extract(kind, raw, page, offset=offset, page_count=min(page_count, 2) if ocr else page_count,
                          ocr=ocr, alive=lambda: self.gate.check(grant))
        except Denied as exc:
            if ocr and exc.code in _OCR_FAILURES:
                raise Denied(exc.code, f"从第 {page} 页起未完成本批 OCR，请核对原页。") from None
            raise
        # A fresh task read of a single-page scan can decode the same bytes locally.
        # Never reinterpret a pinned read, continuation, or a mixed multi-page PDF.
        if (getattr(grant, "task", None) and kind == "pdf" and not ocr and not version
                and page == 1 and not offset and doc["pages"] == 1
                and not doc["segments"][0]["text"].strip()):
            self.gate.check(grant)
            doc = extract(kind, raw, page, page_count=1, ocr=True, alive=lambda: self.gate.check(grant))
            ocr = True
            current = _version(grant, raw, identity, ocr)
            key = _digest("read", grant.key, path.lower(), ocr).digest()
        first = doc["segments"][0]
        if stop_offset:
            if (bookends or kind != "text" or not version or not offset
                    or not offset < stop_offset <= offset + len(first["text"])):
                raise Denied("invalid_input", "补读缺口请原样传入 next，包括版本、起止位置，不再启用首尾模式。")
            max_chars = min(max_chars, stop_offset - offset)
        split = bookends and len(first["text"]) > max_chars
        text, ranges, warnings = "", [], []
        follow = None
        capped = False
        for part in doc["segments"]:
            start = len(text) + int(bool(ranges))
            room = (max_chars // 2 if split else max_chars) - start
            if room <= 0:
                follow = (part["page"], 0)
                break
            value = part["text"]
            end = min(len(value), room)
            if end < len(value):
                newline = value.rfind("\n", room // 2, end)
                if newline >= 0:
                    end = newline + 1
            text += ("\n" if ranges else "") + value[:end]
            ranges.append({"page": part["page"], "start": start, "end": len(text),
                           "offset": part["start"], "source": part["source"], "label": part["label"],
                           "unit_end": end == len(value) and not part["truncated"],
                           "warnings": part["warnings"]})
            if not part["truncated"]:
                ranges[-1]["length"] = part["start"] + len(value)
            if part.get("office"):
                meta = dict(part["office"])
                if part["start"] or not ranges[-1]["unit_end"]:
                    meta.pop("first_cell", None)
                    meta.pop("last_cell", None)
                ranges[-1]["office"] = meta
            warnings.extend(part["warnings"])
            if end < len(value) or part["truncated"]:
                cursor = part["start"] + end
                if cursor >= MAX_OFFSET:
                    warnings.append("本单元达到安全上限，仍有未提取内容，请分拆后复核。")
                    capped = True
                else:
                    follow = (part["page"], cursor)
                break
        last = ranges[-1]["page"]
        if not follow and last < doc["pages"]:
            follow = (last+1, 0)
        nxt = None
        if follow:
            nxt = {"page": follow[0], "offset": follow[1], "version": current, "ocr": ocr}
            # The query tool asks callers to copy next. Carry a chosen large
            # window, but never override the bounded gap after a head/tail read.
            if retain_window and not split and not stop_offset:
                if max_chars > DEFAULT_READ_CHARS:
                    nxt["max_chars"] = max_chars
                if page_count > 1 and kind != "text":
                    nxt["page_count"] = min(page_count, 2) if ocr else page_count
        if stop_offset and nxt:
            if follow[1] >= stop_offset:
                follow = nxt = None
            else:
                nxt.update(max_chars=min(32000, stop_offset - follow[1]), stop_offset=stop_offset)
        if switched:
            warnings.append("读取方式已变，已从本页开头重新定位。")
        if kind == "xlsx":
            warnings.append("工作表按可读顺序编号，公式未重算，格式和缓存值请核对。")
        self.gate.check(grant)
        with self.lock:
            known = self._previous(key)
            self._remember(key, current if known in (None, current) else "require-version")
        data = {"path": path, "type": kind, "page": page, "pages": doc["pages"], "label": first["label"],
                "text": text, "offset": offset, "first_line": first["first_line"],
                "page_chars": None if first["truncated"] else offset+len(first["text"]),
                "next_offset": follow[1] if follow and follow[1] else None,
                "next_page": follow[0] if follow and (not follow[1] or follow[0] != page) else None,
                "extraction_capped": capped, "next": nxt, "ranges": ranges,
                "version": current, "version_checked": bool(version), "warnings": list(dict.fromkeys(warnings))}
        data.update(requested_units=page_count, method_changed=switched, empty_file=not raw,
                    returned_chars=sum(r["end"] - r["start"] for r in ranges))
        if stop_offset:
            data["stop_offset"] = stop_offset
        if split:
            _append_tail(data, first["text"], max_chars)
        if kind == "text" and offset == 0:
            records = delimited(path, first["text"], ranges[0]["end"])
            if records:
                data["records"] = records
        if kind == "pdf":
            data["pdf_scope"] = "rendered_only" if getattr(grant, "visual_only", False) else "text_or_rendered"
        if warnings:
            data["note"] = " ".join(data["warnings"])
        if hasattr(grant, "progress") and not staging():
            with self.gate.lock:
                self.gate.check(grant)
                record_read(grant, data)
        return data

    def image(self, grant, path, page=1, version=""):
        path = rel_path(path, file=True)
        self.gate.check(grant)
        pdf = path.lower().endswith(".pdf")
        if not pdf and page != 1:
            raise Denied("page", "普通图片只提供首帧。")
        kind, raw, identity = read_bytes(grant.root, path, image=not pdf, with_identity=True)
        visual = pdf and getattr(grant, "visual_only", False)
        current = _version(grant, raw, identity, visual)
        if version and version != current and (visual or not pdf or version != _version(grant, raw, identity, True)):
            _change()
        data = extract(kind, raw, page, preview=pdf, alive=lambda: self.gate.check(grant))
        self.gate.check(grant)
        return {"path": path, "version": current, **data}

    def search(self, grant, query, subfolder="", pattern="*", case_sensitive=False,
               start_file=0, limit=12, start_page=1, start_offset=0, snapshot="", version="",
               ocr=False, snippets=True, only_file=False, also=None, include_short_file=False,
               context_terms=(), *, defer_timeout=True):
        if also is None:
            also = ()
        if not isinstance(also, (list, tuple)) or len(also) > 3:
            raise Denied("query", "also 最多包含 3 个额外关键词。")
        terms = (query, *also)
        if any(not isinstance(t, str) or not t.strip() or len(t) > 150 for t in terms):
            raise Denied("query", "请使用 1–150 字的非空关键词。")
        if (not isinstance(context_terms, (list, tuple)) or len(context_terms) > 3 or
                any(not isinstance(t, str) or not t.strip() or len(t) > 64 or "\n" in t or "\r" in t
                    for t in context_terms)):
            raise Denied("query", "context_terms 最多包含 3 个 1–64 字的非空单行字段。")
        if (start_page != 1 or start_offset or only_file or version) and getattr(grant, "locator", "") and not (snapshot and version):
            raise Denied("listing_changed", "请保留完整的搜索续查参数。")
        width = max(map(len, terms))
        expression = re.escape(query)
        if also:
            # Regex alternation breaks ties by branch order. Preserve input indices.
            order = sorted(range(len(terms)), key=lambda i: -len(terms[i]))
            expression = "|".join(f"({re.escape(terms[i])})" for i in order)
        matcher = re.compile(expression, 0 if case_sensitive else re.IGNORECASE)

        def alive():
            self.gate.check(grant)

        tree = Tree(grant.root, subfolder, True, pattern, alive, seconds=15, with_stamp=True)
        ocr = ocr or getattr(grant, "visual_only", False)
        scope = ("search", tree.initial, pattern, terms if also else query, case_sensitive, ocr)
        end = time.monotonic() + 9
        budget = 36 << 20
        results, failures, gaps = [], [], []
        # Retain at most one bounded, decoded candidate for this call. Never reuse
        # between queries, grants or pages. A cursor cannot establish uniqueness.
        fresh = (snippets and getattr(grant, "locator", "")
                 and not (snapshot or version or start_file or start_offset or only_file)
                 and start_page == 1)
        candidate = context_source = None
        full_excerpt_stamp = None
        headers = 0
        checked = skipped = partial = 0
        nxt = None
        resume = (start_page,start_offset,version,only_file) if snapshot and (version or start_page != 1 or start_offset or only_file) else None
        output_cost = 0
        for i, item, before, key in self._entries(grant, tree, start_file, snapshot, scope, True, resume):
            kind = item["type"]
            searchable = kind in MAX_READ and kind != "image"
            if (checked + skipped >= 100 or len(results) >= limit or output_cost >= 24000 or
                    (searchable and budget < item["bytes"] <= MAX_READ[kind]) or
                    time.monotonic() >= end):
                if i == start_file:
                    raise Denied("scan_timeout", "目录遍历已耗尽搜索时间，请限定子目录后再查。")
                nxt = {"start_file": i, "snapshot": before, "start_page": 1, "start_offset": 0,
                       "version": "", "only_file": False, "ocr": ocr}
                self._remember((key, i), before)
                break
            alive()
            path = item["path"]
            page, offset = (start_page, start_offset) if i == start_file else (1, 0)
            begin = page
            using_ocr = ocr and kind == "pdf"
            try:
                if not searchable:
                    reason = "image_not_searched" if kind == "image" else "unsupported"
                    raise Denied(reason, "该类型不参与正文搜索。")
                _, raw, identity = read_bytes(grant.root, path, budget=budget, expected_stamp=item["stamp"], with_identity=True)
                budget -= len(raw)
                _check_content(grant, kind, raw)
                current = _version(grant, raw, identity, using_ocr)
                if version and i == start_file:
                    _verify(version, current, offset)

                def position(p, n, single=only_file):
                    token = _digest(before, item, (p,n,current,single)).hexdigest()
                    return {"start_file": i, "start_page": p, "start_offset": n,
                            "snapshot": token, "version": current, "ocr": ocr, "only_file": single}

                hits, notes, uncertain = [], [], []
                total = 0
                counts = [0] * len(terms)
                other_terms = []
                samples_end = None
                doc = None
                for window in range(2):
                    try:
                        doc = extract(kind, raw, page, offset=offset, page_count=2 if using_ocr else 128,
                                      ocr=using_ocr, seconds=max(.3, min(8, end-time.monotonic())), alive=alive)
                    except Denied as exc:
                        if defer_timeout and window == 0 and i > start_file and exc.code == "parse_timeout":
                            # Earlier files consumed part of this call's budget.
                            # Retry this exact version once as the next batch's
                            # first file. A timeout there remains an explicit skip.
                            nxt = position(page, offset)
                            break
                        if not window or exc.code not in ("busy", "parse_timeout"):
                            raise
                        notes.append("后续解析暂未完成，可按 next 继续。")
                        nxt = position(page, offset)
                        break
                    for part in doc["segments"]:
                        text = part["text"]
                        notes.extend(part["warnings"])
                        if part["warnings"]:
                            uncertain.append(part["page"])
                        # Only commit starts where the longest term can be ruled in or out.
                        # A shorter match may otherwise hide a longer one crossing the cut.
                        safe = max(0, len(text) - width + 1) if part["truncated"] else len(text)
                        last_end = 0
                        for m in matcher.finditer(text):
                            if m.start() >= safe:
                                break
                            if also:
                                index = order[m.lastindex - 1]
                                counts[index] += 1
                            total += 1
                            if not total % 16384:
                                alive()
                            last_end = m.end()
                            # Preserve sequential pagination. A frequent term must not
                            # conceal the first example of another term near the end.
                            if total <= 3 or (also and counts[index] == 1):
                                pos = m.start()
                                hit = {"page": part["page"], "offset": part["start"]+pos,
                                       "line": part["first_line"]+text.count("\n",0,pos)}
                                if also:
                                    hit["term_index"] = index
                                if snippets:
                                    hit["excerpt"] = text[max(0,pos-65):m.end()+100]
                                if total <= 3:
                                    hits.append(hit)
                                    samples_end = position(part["page"], part["start"]+m.end(), True)
                                else:
                                    other_terms.append(hit)
                    last = doc["segments"][-1]
                    if last["truncated"]:
                        # Replay the undecidable suffix only; don't double-count completed hits.
                        step = max(last_end, safe)
                        exhausted = last["start"] + len(last["text"]) >= MAX_OFFSET
                        stalled = not step and last["page"] == page and last["start"] == offset
                        page, offset = last["page"], last["start"]+step
                        if exhausted or stalled:
                            notes.append("达到单元上限，请拆分文档。" if exhausted else "解析窗口不足，请拆分文档。")
                            uncertain.append(page)
                            if page < doc["pages"]:
                                nxt = position(page+1, 0)
                            break
                        if window == 0 and time.monotonic() < end-1:
                            continue
                        nxt = position(page, offset)
                    elif last["page"] < doc["pages"]:
                        nxt = position(last["page"]+1, 0)
                    break
                if doc is None:
                    # No bytes from this document were searched or counted.
                    break
            except Denied as exc:
                if exc.code in ("expired","changed_root","file_changed","method_changed","offset","page","reconnecting"):
                    raise
                skipped += 1
                failures.append({"path": path, "reason": exc.code})
                if exc.code == "unreadable":
                    failures[-1]["detail"] = str(exc)
                if using_ocr and exc.code in _OCR_FAILURES:
                    failures[-1]["start_page"] = begin
                output_cost += 100 + len(path)
                if only_file:
                    break
                continue
            checked += 1
            incomplete = bool(nxt or uncertain)
            if incomplete:
                partial += 1
            if incomplete or notes:
                output_cost += 160 + len(path) + 5*len(uncertain) + sum(map(len, set(notes)))
                gaps.append({"path": path, "pages_checked": [begin,last["page"]], "pages": doc["pages"],
                             "review_pages": uncertain, "warnings": list(dict.fromkeys(notes))})
            if hits:
                if (fresh and kind == "text" and not incomplete and not notes and not window
                        and not last["start"] and not last["truncated"] and not doc.get("partial")
                        and doc["pages"] == len(doc["segments"]) == 1):
                    source = last["text"]
                    if (include_short_file and not results and total == len(hits)
                            and len(source) <= SHORT_FILE_CHARS):
                        candidate = source, item["stamp"]
                    elif (not results and total == 1 and not also and not context_terms
                          and hits[0].get("excerpt") == source):
                        # No additional bytes. Only this exact, already visible
                        # excerpt can establish coverage of this file version.
                        full_excerpt_stamp = item["stamp"]
                    if not also:
                        # Upstream mentions need not be record headers. Count even
                        # ineligible headers so a second record prevents guessing.
                        header = record_header(source, hits[0], query)
                        headers += int(header)
                        if (total == 1 and len(source) <= MAX_CONTEXT_SOURCE and
                                ((context_terms and not results) or
                                 (not context_terms and header and headers == 1
                                  and path.lower().endswith((".txt", ".md", ".log", ".rst"))))):
                            context_source = len(results), source, item["stamp"]
                output_cost += 500 + len(path) + sum(len(m.get("excerpt", "")) for m in hits)
                output_cost += sum(100 + len(m.get("excerpt", "")) for m in other_terms)
                results.append({"path": path, "matches": hits, "match_count": total,
                                **({"other_terms": other_terms} if other_terms else {}),
                                **({"term_counts": counts} if also else {}),
                                "count_complete": not incomplete and begin == 1 and
                                                  not (i == start_file and start_offset),
                                "matches_truncated": total > len(hits),
                                "next_match": samples_end if total > len(hits) else None,
                                "version": current, "source": "ocr" if using_ocr else "text"})
            if nxt or only_file:
                break
        alive()
        complete = not (start_file or start_offset or start_page != 1 or only_file or nxt or
                        skipped or gaps or tree.capped or tree.skipped or tree.filtered)
        if candidate and complete and len(results) == 1:
            text, stamp = candidate
            hit = results[0]
            # Use the very bytes that produced the match and its version. The
            # handle stamp also detects changes while later entries were scanned.
            with pin_batch_file(grant.root, hit["path"], expected_stamp=stamp):
                alive()
                for match in hit["matches"]:
                    match.pop("excerpt", None)
                hit["short_file"] = {"offset": 0, "end": len(text), "text": text}
        elif full_excerpt_stamp is not None and complete and len(results) == 1:
            hit = results[0]
            with pin_batch_file(grant.root, hit["path"], expected_stamp=full_excerpt_stamp):
                alive()
                hit["excerpt_is_full"] = True
        elif context_source and complete:
            index, source, stamp = context_source
            hit = results[index]
            match = hit["matches"][0]
            attachment = None
            if context_terms and len(results) == 1:
                allow_fold = headers == 1 and hit["path"].lower().endswith((".txt", ".md", ".log", ".rst"))
                attachment = requested_context(source, match, context_terms, case_sensitive, allow_fold=allow_fold)
            elif not context_terms and headers == 1 and len(results) <= 2:
                attachment = folded_context(source, match["excerpt"])
            if attachment:
                with pin_batch_file(grant.root, hit["path"], expected_stamp=stamp):
                    alive()
                    match["excerpt"], hit["context"] = attachment
        return {**({"scope": {"subfolder": tree.initial or ".", "pattern": pattern, "recursive": True}}
                   if getattr(grant, "locator", "") else {}),
                "results": results, "checked_files": checked, "skipped_files": skipped,
                "matched_files": len(results), "match_count": sum(r["match_count"] for r in results),
                "sample_count": sum(len(r["matches"]) for r in results),
                "scope_complete": complete, "case_sensitive": case_sensitive,
                "skip_advice": {f["reason"]: _ADVICE.get(f["reason"], "请单独核对文件及权限。")
                                for f in failures},
                "examples_skipped": failures[:4], "skipped": failures, "partial_files": partial,
                "review": gaps, **_coverage(tree), "next": nxt,
                "next_file": nxt["start_file"] if nxt and not nxt["version"] else None,
                "note": ("多词取并集，先左后长，同长按输入顺序。term_index 从 0 起，term_counts 按 query、also 顺序统计。"
                         "other_terms 补充首三处未出现词的首例，已计入命中，未计入顺序示例，next_match 续查可能再次遇到。"
                         if also else "") + "字面非重叠匹配，计数限本批。scope_complete 仅指本次覆盖全部可见匹配范围。续查按名称与文件元数据复核，不是内容快照；目录变化或需严格确认时从头重查。每文件展示前3处，更多用 next_match。"
                        "仅在仍需查证且 next 非空时保留条件并传回其全部字段。请核对 review、skipped 和扫描限制。"
                        "unsupported 表示格式不支持，image_not_searched 表示图片未搜，可用 read_image 查看。"}
