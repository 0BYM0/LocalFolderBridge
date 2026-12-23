"""Small, source-addressable context for one already decoded search hit.

No file access or cross-file joins. Offsets, as in read_file, refer to the
newline-normalized source. Only literal matches affect search and pagination.
"""
from __future__ import annotations

import re


MAX_CONTEXT_SOURCE = 128 * 1024
FIELD_CHARS = 96
_ID = r"[A-Za-z0-9][A-Za-z0-9_-]{4,22}[A-Za-z0-9]"
_LABEL = r"(?:[A-Za-z][A-Za-z _-]{0,23}[:：=][ \t]*|[A-Za-z_-]{1,20}[ \t]+|[\u3400-\u9fff]{1,16}[：:＝= \t]*)"
_FIELD = re.compile(rf"(?P<label>{_LABEL})(?P<key>{_ID})[。.]?[ \t]*")
_QUANTITY = re.compile(rf"{_LABEL}[0-9]{{1,9}}(?:\.[0-9]{{1,4}})?[ \t]*[a-zA-Z\u3400-\u9fff]{{0,8}}")
_PRIVATE = re.compile(r"secret|token|passw|passwd|passcode|auth|credential|api.?key|pin\b|"
                      r"密码|密钥|口令|令牌|验证码|私钥", re.I)


def _identifier(line):
    match = _FIELD.fullmatch(line)
    if not match or _PRIVATE.search(line):
        return None
    key = match["key"]
    if any(c.isdigit() for c in key) and any(c.isalpha() for c in key):
        return key
    return None


def record_header(text, match, query):
    """Only an exact reference in a compact labelled header qualifies."""
    if match["line"] != 1 or match["offset"] >= 64 or "\n" in query or "\r" in query:
        return False
    header = text[:65].split("\n", 1)[0]
    key = len(header) <= 64 and _identifier(header)
    return bool(key and key.casefold() in query.casefold())


def _template(first, second):
    """Recognize a constant or exactly one fixed-width, incrementing counter."""
    if not first.strip() or len(first) > 96 or len(second) != len(first):
        return None
    if first == second:
        return lambda _: first
    # An arbitrary increasing value (e.g. temperature) is not a counter.
    # Require a zero-padded ordinal tied to the actual line position.
    for match in re.finditer(r"(?<![0-9.=])0{1,7}2(?![0-9]|\.[0-9])", first):
        prefix, suffix = first[:match.start()], first[match.end():]
        if prefix.rstrip().endswith(("=", ":", "：")):
            continue
        number, width = int(match[0]), len(match[0])
        if second == f"{prefix}{number+1:0{width}d}{suffix}":
            def expected(i):
                return f"{prefix}{number+i:0{width}d}{suffix}" if number+i < 10**width else None

            return expected
    return None


def _part(text, start, end):
    return dict(line=text.count("\n", 0, start)+1, offset=start, end=end, text=text[start:end])


def folded_context(text, excerpt):
    """Return one exceptional field row and a shorter, contiguous primary excerpt.

    Account for *all* remaining rows, including those after the exception.
    Do not guess that similar measurements, jumps or other changes are noise.
    """
    if len(text) > MAX_CONTEXT_SOURCE or not 5 <= text.count("\n") <= 4096:
        return None
    header, *rows = text.removesuffix("\n").split("\n")
    template = _template(rows[0], rows[1])
    if not template:
        return None
    offset = len(header) + 1
    extra = None
    for i, row in enumerate(rows):
        if row != template(i):
            if extra or offset < len(excerpt) or not 1 <= len(row) <= 64 or _PRIVATE.search(row):
                return None
            fields = re.split(r"[,，;；][ \t]*", row)
            if not _identifier(fields[-1]) or len(fields) > 2:
                return None
            if len(fields) == 2 and not _QUANTITY.fullmatch(fields[0]):
                return None
            extra = _part(text, offset, offset + len(row))
        offset += len(row) + 1
    # The default budget never grows. Keep the header and a sample of
    # the repeated text. Don't concatenate non-adjacent source passages.
    if extra:
        primary = header + "\n" + rows[0]
        if len(primary) + len(extra["text"]) <= len(excerpt):
            # Describe the rows actually compared, not their business meaning.
            # The sample (line 2) is present in the primary excerpt.
            coverage = dict(lines=1 + len(rows), sample_line=2, omitted_lines=len(rows) - 2,
                            variation="identical" if rows[0] == rows[1] else "line_position_digits")
            return primary, dict(kind="folded", items=[extra], line_coverage=coverage)
    return None


def field_context(text, match, terms, case_sensitive):
    """Unique literal fields only. Ambiguous or absent terms retain their counts."""
    counts, parts, targets = [], [], []
    primary_start = max(0, match["offset"] - 65)
    primary_end = primary_start + len(match["excerpt"])
    for term in terms:
        pattern = re.compile(re.escape(term), 0 if case_sensitive else re.IGNORECASE)
        first = None
        count = 0
        for occurrence in pattern.finditer(text):
            count += 1
            if count == 1:
                first = occurrence
        counts.append(count)
        if count != 1:
            continue
        targets.append((first.start(), first.end()))
    primary_clipped = False
    for begin, finish in sorted(targets):
        start = max(text.rfind("\n", 0, begin) + 1, begin - 12)
        nl = text.find("\n", finish)
        line_end = len(text) if nl < 0 else nl
        end = min(line_end, start + FIELD_CHARS)
        # A label and a prefix of its value do not establish line coverage.
        if primary_start <= begin and end <= primary_end:
            primary_clipped |= line_end > primary_end
            continue
        # Keep adjacent labels together if another bounded window would
        # still be clipped and the existing item already marks that edge.
        if any(p["offset"] <= begin and
               (end <= p["end"] or (end < line_end and p.get("clipped_end")
                                     and finish + 16 <= p["end"])) for p in parts):
            continue
        part = _part(text, start, end)
        if start and text[start-1] != "\n":
            part["clipped_start"] = True
        if end < len(text) and text[end] != "\n":
            part["clipped_end"] = True
        parts.append(part)
    result = dict(kind="fields", counts=counts, items=parts)
    if primary_clipped:
        result["primary_clipped_end"] = True
    return result


def requested_context(text, match, terms, case_sensitive, *, allow_fold):
    """Never replace a specifically requested field with a different or shorter one."""
    ctx = field_context(text, match, terms, case_sensitive)
    excerpt = match["excerpt"]
    if allow_fold and ctx["counts"] and not any(ctx["counts"]):
        # Missing literal labels are not permission to return a different field.
        # A bounded location lets the caller choose a version-pinned read.
        folded = folded_context(text, excerpt)
        if folded:
            row, = folded[1]["items"]
            ctx["candidate_range"] = dict(line=row["line"], offset=row["offset"],
                                          max_chars=row["end"] - row["offset"])
        return excerpt, ctx
    # Zero matches leave nothing to hide. A repeated label may occur in a
    # withheld line and still requires the original excerpt.
    if allow_fold and len(ctx["items"]) == 1 and max(ctx["counts"], default=0) == 1:
        folded = folded_context(text, excerpt)
        if folded and folded[1]["items"] == ctx["items"]:
            # A selected field may occur only within the rows we would suppress.
            flags = 0 if case_sensitive else re.IGNORECASE
            visible = (folded[0], ctx["items"][0]["text"])
            if all(not count or any(re.search(re.escape(t), part, flags) for part in visible)
                   for t, count in zip(terms, ctx["counts"], strict=True)):
                ctx["line_coverage"] = folded[1]["line_coverage"]
                excerpt = folded[0]
    return excerpt, ctx
