"""Local comparison of delivered read/search operations, never a response cache.

Objects live only with the bounded desktop reports. The output values are
counts, flags and fixed labels. No marker, path, query or text is exported.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import secrets
import time


_KEY = secrets.token_bytes(32)
_CODE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9][A-Za-z0-9_-]{4,22}[A-Za-z0-9](?![A-Za-z0-9_-])")


def _mark(value):
    return hashlib.blake2s(repr(value).encode("utf-8"), key=_KEY, digest_size=16).digest()


def _codes(parts):
    """A literal coincidence is a proxy for a possible dependency, not proof of use."""
    tokens = set()
    for text, clipped_left, clipped_right in parts:
        for found in _CODE.finditer(text):
            if (clipped_left and not found.start()) or (clipped_right and found.end() == len(text)):
                continue
            value = found.group()
            if any(c.isalpha() for c in value) and any(c.isdigit() for c in value):
                tokens.add(_mark(value))
                if len(tokens) >= 32:
                    return tokens
    return tokens


def _overlap(current, past):
    """Length of intersections with the union, never double-count old reads."""
    merged = {}
    for unit, begin, end in sorted(past):
        spans = merged.setdefault(unit, [])
        if spans and begin <= spans[-1][1]:
            spans[-1] = spans[-1][0], max(end, spans[-1][1])
        else:
            spans.append((begin, end))
    return sum(max(0, min(right, end) - max(left, begin))
               for unit, left, right in current for begin, end in merged.get(unit, ()))


@dataclass(repr=False)
class Trace:
    reference: bytes
    source: str
    arguments: bytes
    spans: tuple
    codes: set
    primary: bytes | None = None
    result: bytes | None = None
    sent_ns: int = 0

    def delivered(self, rows, started_ns, digest):
        """Called only on successful transfer, while the report lock is held."""
        previous = [p for _, row in rows if (p := row.get("_progress")) is not None
                    and p.reference == self.reference and p.sent_ns < started_ns]
        self.result = _mark(digest)
        self.sent_ns = time.perf_counter_ns()
        last = next((p for p in previous if p.arguments == self.arguments), None)
        metrics = {"request_match": "new" if last is None else
                   "same" if self.result == last.result else "changed"}
        # Coverage categories can overlap and must never be summed.
        for label in ("read", "context", "full_hit"):
            matches = (p for p in previous if p.source == label)
            if self.primary is not None:  # only searches have a primary term
                metrics["from_" + label] = any(self.primary in p.codes for p in matches)
            else:
                metrics[label + "_overlap"] = _overlap(self.spans, (s for p in matches for s in p.spans))
        return metrics


def observe_call(reference, op, args, options, data, info):
    """Args are the validated Python defaults plus supplied inputs, excluding folder_id."""
    request = _mark((op, args, sorted(options.items())))
    ref = _mark(reference)
    if op == "read":
        version = _mark((data["path"], data["version"]))
        spans = tuple(((version, r["page"]), r["offset"], r["offset"] + r["end"] - r["start"])
                      for r in data["ranges"])
        parts = ((data["text"][r["start"]:r["end"]], bool(r["offset"]), not r["unit_end"])
                 for r in data["ranges"])
        return Trace(ref, op, request, spans, _codes(parts))

    info["narrowed"] = data["scope"]["subfolder"] != "." or data["scope"]["pattern"] != "*"
    spans, parts = [], []
    for hit in data["results"]:
        if hit.get("excerpt_is_full") or "short_file" in hit:
            text = (hit["matches"][0]["excerpt"] if hit.get("excerpt_is_full")
                    else hit["short_file"]["text"])
            info["full_hit_chars"] = len(text)
            version = _mark((hit["path"], hit["version"]))
            return Trace(ref, "full_hit", request, (((version, 1), 0, len(text)),),
                         _codes([(text, False, False)]), _mark(args[0]))
        ctx = hit.get("context")
        if not ctx:
            continue
        info["context_kind"] = ctx["kind"]
        if ctx["kind"] == "fields":
            info["missing_fields"] = ctx["counts"].count(0)
            info["repeated_fields"] = sum(n > 1 for n in ctx["counts"])
        if "line_coverage" in ctx:
            info["omitted_lines"] = ctx["line_coverage"]["omitted_lines"]
        version = _mark((hit["path"], hit["version"]))
        for p in ctx["items"]:
            spans.append(((version, 1), p["offset"], p["end"]))
            parts.append((p["text"], p.get("clipped_start"), p.get("clipped_end")))
    return Trace(ref, "context", request, tuple(spans), _codes(parts), _mark(args[0]))
