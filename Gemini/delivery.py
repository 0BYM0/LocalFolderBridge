"""Finalize scope-bound, text-free desktop reports at the ASGI response boundary."""
from __future__ import annotations

from collections import deque
from contextvars import ContextVar
import hashlib
import itertools
import json
import ntpath
import time

from reading_progress import record_read
from local_status import activity
from evidence_progress import observe_call


_pending = ContextVar("response_reports", default=None)
_numbers = itertools.count(1)


def task_number():
    return next(_numbers)


def staging():
    return _pending.get() is not None


def _relative_to_share(grant, path):
    """Translate a result's subfolder-relative name to desktop coordinates only."""
    if not path or not grant.parent or grant.root is grant.parent:
        return path
    base = ntpath.relpath(grant.root.path, grant.parent.path)
    return ntpath.normpath(ntpath.join(base, path))


def match_location(path, page, line):
    ext = ntpath.splitext(path)[1].lower()
    unit = {".pdf": "页", ".xlsx": "张工作表", ".pptx": "张幻灯片"}.get(ext)
    prefix = f"第 {page} {unit} · " if unit else ""
    if unit or ext == ".docx":
        prefix += "提取文字"
    return f"{prefix}第 {line} 行"


def seal(text, error, *, text_only=False, image=None):
    """Record the intended block format and hashes, without retaining a preview."""
    current = _pending.get()
    if current is not None:
        current["digest"] = None if error else hashlib.sha256(text.encode()).digest()
        current["text_only"] = text_only
        current["preview"] = None if image is None else hashlib.sha256(image.encode()).digest()


def stage(grant, action, data, *, error="", batch=False, progress=None):
    current = _pending.get()
    if current is None:
        return
    # No query, document text, snippets, preview, task secret or client input in reports.
    info = {k: data[k] for k in ("path", "page", "pages", "type", "version", "warnings",
            "requested_units", "empty_file", "records", "ranges", "pdf_scope", "extraction_capped")
            if k in data}
    if error and data.get("detail"):
        info["failure"] = data["detail"][:240]
    if "entries" in data:
        info["count"] = len(data["entries"])
        info["more"] = data["next_offset"] is not None or data["scan_capped"]
        info["filtered"] = data.get("filtered") or data.get("inaccessible_subfolders")
    if "results" in data:
        if getattr(grant, "locator", "") and not error:
            # At most three of the ordinary examples already in this response.
            # Do not persist the term, extracted text, handles, or the version.
            info["locations"] = list(itertools.islice(
                ((hit["path"], m["page"], m["line"]) for hit in data["results"] for m in hit["matches"]),
                3))
        if len(data["results"]) == 1 and "short_file" in data["results"][0]:
            hit = data["results"][0]
            info.update(evidence_chars=hit["short_file"]["end"], evidence_path=hit["path"])
        for hit in data["results"]:
            parts = hit.get("context", {}).get("items")
            if parts:
                info.update(context_parts=len(parts), context_chars=sum(len(p["text"]) for p in parts),
                            context_path=hit["path"], context_lines=[p["line"] for p in parts])
        for k in ("matched_files", "match_count", "sample_count", "checked_files",
                  "skipped_files", "partial_files", "scan_reasons", "scope_complete"):
            info[k] = data[k]
        info["more"] = bool(data["next"])
        info["skips"] = [(f["path"], f["reason"], f.get("detail") or data["skip_advice"][f["reason"]])
                         for f in data["skipped"]]
        info["review"] = [(f["path"], f["review_pages"], f["warnings"]) for f in data["review"]]
    if progress is not None and not error:
        # Optional local comparisons must not interrupt, replace or retry a read.
        try:
            details = {}
            info["_progress"] = observe_call(grant.locator, *progress, data, details)
            info.update(details)
        except Exception:  # noqa: BLE001 - no diagnostic exception text belongs in a report
            info["_progress"] = None
    current["items"].append((grant, action, info, error, batch))


def _describe(grant, data):
    if "ranges" in data:
        row = record_read(grant, data)
        detail = row["detail"]
        if "pdf_scope" in data:
            detail += "\nPDF 仅画面" if data["pdf_scope"] == "rendered_only" else "\nPDF 允许文字层"
        return row["summary"], row["risk"], detail, int(not (row["review"] or row["first_gap"])) + 1
    if "checked_files" in data:
        summary = (f"本批检查 {data['checked_files']} 份 · 命中 {data['matched_files']} 份 "
                   f"{data['match_count']} 处 · 示例 {data['sample_count']}")
        if data["more"]:
            summary += " · 还有下一批"
        risk = []
        if data["skipped_files"]:
            risk.append(f"跳过 {data['skipped_files']} 份")
        if data["partial_files"]:
            risk.append(f"待核 {data['partial_files']} 份")
        risk.extend(data["scan_reasons"])
        if not data["scope_complete"]:
            risk.append("仅限本批可核实范围")
        lines = [summary] + risk
        locations = data.get("locations")
        if locations:
            lines.append("以下位置相对主目录，按本次检索时的版本标注。")
            for path, page, line in locations:
                name = _relative_to_share(grant, path)
                lines.append(f"命中位置　{name} · {match_location(path, page, line)}")
            if data["match_count"] > len(locations):
                lines.append(f"仅列前 {len(locations)} 处返回示例，其他命中未列出。")
        if data.get("evidence_chars"):
            summary += f" · 附短文 {data['evidence_chars']} 字符"
            name = _relative_to_share(grant, data["evidence_path"])
            lines.append(f"附同版本短文 {name} · {data['evidence_chars']} 字符")
        elif data.get("full_hit_chars"):
            extra = f"片段已含全文 {data['full_hit_chars']} 字符"
            summary += " · " + extra
            lines.append(extra + "，仅指这一个命中文件的当前版本。")
        if data.get("context_parts"):
            extra = f"补充 {data['context_parts']} 段 · {data['context_chars']} 字符"
            summary += " · " + extra
            where = "、".join(map(str, data["context_lines"]))
            name = _relative_to_share(grant, data["context_path"])
            lines.append(f"{extra} · {name} 第 {where} 行 · 不计入全文覆盖")
        if data["more"]:
            lines.append("保持检索条件，按 next 继续。")
        for path, reason, advice in data["skips"]:
            lines.append(f"{path} · {reason} · {advice}")
        for path, pages, warnings in data["review"]:
            page = "、".join(map(str, pages[:16]))
            lines.append(f"{path} · {page} · {' '.join(warnings) or '本批未查完'}")
        return summary, " · ".join(risk), "\n".join(lines)[:32768], 1 if risk else 2
    if "count" in data:
        summary = f"本批列出 {data['count']} 项"
        risk = "还有后续或范围受限" if data["more"] or data["filtered"] else ""
        return summary, risk, summary + " " + risk, 1 if risk else 2
    summary = f"第 {data['page']} 页预览" if "pages" in data else "首帧预览"
    return summary, "", summary + " · 不计入正文覆盖，网页是否显示未知。", 2


class ReportBook:
    """Lifetime is bounded by root (continuous) or individual authorization."""
    _rows = None
    _epoch = 0
    last_end = None

    def _ended(self, reason):
        self.last_end = {"reason": reason, "at_ms": time.time_ns() // 1000000}

    def reports(self):
        with self.lock:
            self._expire()
            return tuple({k:v for k,v in row.items() if k not in ("metrics", "_progress")}
                         for _, row in self._rows or ())

    def _forget(self, scope):
        if self._rows:
            self._rows = deque(((k,r) for k,r in self._rows if k is not scope), maxlen=100)

    def _reset_reports(self):
        self._epoch += 1
        self._rows = None

    def _finalize(self, pending, state):
        if not pending["items"]:
            return
        with self.lock:
            self._expire()
            if self._stopped or self._epoch != pending["epoch"]:
                return
            if self._rows is None:
                self._rows = deque(maxlen=100)
            for g, action, data, error, batch in pending["items"]:
                alive = any(g is current for current in self._grants)
                if self.continuous:
                    if not any(r is g.parent for r in self._roots) or not (alive or batch or getattr(g, "locator", "")):
                        continue
                    owner = g.parent
                else:
                    if not alive and not batch:
                        continue
                    owner = None if batch else g
                root = g.parent or g.root
                path = _relative_to_share(g, data.get("path", ""))
                status = "未返回" if error else state
                if status == "已交给本机传输层":
                    summary, risk, detail, priority = _describe(g, data)
                else:
                    reason = error or state
                    summary = ("已处理，超出响应预算" if reason == "output_limit" else reason)
                    if data.get("failure"):
                        summary = data["failure"]
                    risk, detail, priority = reason, summary + " · 未计入覆盖，请核对权限或缩小范围重试。", 0
                if batch and not self.continuous:
                    # Per-request batch permissions already ended. No path-bearing detail may survive.
                    path, detail = "", summary
                row = dict(id=next(_numbers), time=time.strftime("%H:%M:%S"), action=action,
                           path=path, summary=summary, detail=detail, risk=risk, priority=priority,
                           status=status, root=root.path if owner is not None else "",
                           task=("请求 " if getattr(g, "locator", "") else "任务 ") + str(g.report_number))
                metrics = activity(data, status, error, batch)
                if status == "已交给本机传输层" and "_progress" in data:
                    progress = data["_progress"]
                    metrics["request_match"] = "unknown"
                    if progress is not None:
                        try:
                            metrics.update(progress.delivered(self._rows, pending["started_ns"], pending["digest"]))
                            row["_progress"] = progress
                        except Exception:  # noqa: BLE001 - never fail delivery on a local-only metric
                            pass
                metrics.update(seq=row["id"], task=g.report_number, at_ms=time.time_ns() // 1000000,
                               review=bool(risk))
                row["metrics"] = metrics
                self._rows.appendleft((owner, row))
            # Temporary grants are detached before serialization. Group all
            # delivered slices of a batch before clearing their transient ranges.
            for g, *_ in pending["items"]:
                if not any(g is current for current in self._grants):
                    g.progress.clear()


def _same_result(pending, payload):
    if not pending.get("digest"):
        return False
    try:
        envelope = json.loads(payload)
        result = envelope["result"]
        blocks = result["content"]
        preview = pending.get("preview")
        if ("error" in envelope or result.get("isError", False) is not False
                or not isinstance(blocks, list) or len(blocks) != (1 if preview is None else 2)
                or blocks[0]["type"] != "text"):
            return False
        text = blocks[0]["text"]
        if hashlib.sha256(text.encode()).digest() != pending["digest"]:
            return False
        if preview is not None:
            part = blocks[1]
            if (part["type"] != "image" or part["mimeType"] != "image/jpeg"
                    or hashlib.sha256(part["data"].encode()).digest() != preview):
                return False
        if pending.get("text_only"):
            return "structuredContent" not in result
        return result["structuredContent"] == json.loads(text)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return False


def observe(gate, app):
    """An SDK replacement, cancellation or failed send is never counted as coverage."""
    async def wrapped(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        request = {"items": [], "epoch": gate._epoch, "started_ns": time.perf_counter_ns()}
        token = _pending.set(request)
        state = "已取消"
        http_ok = False
        partial = False

        async def forward(message):
            nonlocal state, http_ok, partial
            if message["type"] == "http.response.start":
                http_ok = message["status"] == 200
            try:
                await send(message)
            except BaseException:
                state = "传输状态未知"
                raise
            if message["type"] == "http.response.body" and request["items"]:
                # The server is configured for a single stateless JSON body, never SSE.
                if message.get("more_body"):
                    partial = True
                    state = "传输状态未知"
                elif not partial:
                    state = ("已交给本机传输层" if http_ok and _same_result(request, message.get("body", b""))
                             else "未返回")
        try:
            await app(scope, receive, forward)
        finally:
            _pending.reset(token)
            gate._finalize(request, state)
    return wrapped
