"""Extract data in memory. Documents are bytes, never paths or shell commands."""

from __future__ import annotations

import atexit
import base64
import codecs
import contextlib
import gc
import io
import json
import logging
import multiprocessing as mp
import re
import threading
import time
import warnings
import zipfile

from filesystem import Denied

MAX_XML = 28 << 20
MAX_DOC_CHARS = 1_200_000
MAX_IMAGE = 1440
MAX_WORKER_JOBS = 32
WORKER_IDLE_SECONDS = 60.0
SLOTS = threading.BoundedSemaphore(2)
_POOL_LOCK = threading.Lock()
_POOL = []
# Serialize process creation with disposal of detached idle workers. Never
# hold this lock while parsing a document or running an authorization check.
_LIFECYCLE_LOCK = threading.Lock()
_POOL_GENERATION = 0
_IDLE_TIMER = None


def decode(data):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        codecs_list = ["utf-32"]
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codecs_list = ["utf-16"]
    else:
        codecs_list = ["utf-8-sig", "gb18030"]
    for codec in codecs_list:
        try:
            text = data.decode(codec)
        except UnicodeError:
            continue
        if "\0" in text or re.search(r"[\x01-\x08\x0e-\x1a\x1c-\x1f]", text[:16384]):
            break
        return text.replace("\r\n", "\n").replace("\r", "\n"), codec
    raise Denied(
        "encoding", "看起来是二进制或不支持的编码。支持 UTF-8、带 BOM 的 UTF-16/32 和 GB18030。"
    )


def _image(raw):
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 24_000_000
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "GIF", "BMP", "WEBP"]) as im:
        w, h = im.size
        if max(w, h) > 32768 or w * h > Image.MAX_IMAGE_PIXELS:
            return {"error": "oversize"}
        im.thumbnail((MAX_IMAGE, MAX_IMAGE), Image.Resampling.LANCZOS)
        im = ImageOps.exif_transpose(im).convert("RGBA")
        canvas = Image.new("RGB", im.size, "white")
        canvas.paste(im, (0, 0), im.getchannel("A"))
        stream = io.BytesIO()
        canvas.save(stream, "JPEG", quality=85)
        return {
            "image": base64.b64encode(stream.getvalue()).decode("ascii"),
            "original": [w, h],
            "preview": list(canvas.size),
            "mime": "image/jpeg",
        }


class Package:
    """Read only specific zipped XML entries. Never unpack paths or follow relationships."""

    def __init__(self, archive):
        self.z = archive
        items = archive.infolist()
        if len(items) > 4000 or any(i.flag_bits & 1 for i in items):
            raise ValueError
        self.names = {i.filename for i in items}
        if len(self.names) != len(items):
            raise ValueError
        self.remaining = MAX_XML

    def xml(self, name):
        from defusedxml.ElementTree import fromstring

        info = self.z.getinfo(name)
        if info.file_size > self.remaining or info.file_size > (18 << 20):
            raise OverflowError
        self.remaining -= info.file_size
        return fromstring(self.z.read(info), forbid_dtd=True)


MAX_OFFSET = 33_554_432


def _slice(lines, start, budget):
    # Skip to an absolute character offset without buffering the preceding document.
    parts, seen, first_line = [], 0, 1
    for i, line in enumerate(lines):
        chunk = ("\n" if i else "") + line
        a, b = max(0, start - seen), max(0, start + budget - seen)
        first_line += chunk.count("\n", 0, a)
        if a < len(chunk):
            parts.append(chunk[a:b])
        seen += len(chunk)
        if seen > start + budget:
            return "".join(parts), first_line, True
    if start > seen:
        raise IndexError
    return "".join(parts), first_line, False


def _oversized_lines(api):
    """Estimate body height without allocating a bitmap for each text line."""
    from tesserocr import RIL

    it = api.GetIterator()
    heights = []
    while it and len(heights) < 128:
        box = it.BoundingBox(RIL.TEXTLINE)
        if box:
            heights.append(box[3] - box[1])
        if not it.Next(RIL.TEXTLINE):
            break
    # A large heading alone should not cause small body text to be reduced.
    return sorted(heights)[len(heights) // 4] if len(heights) >= 3 else 0


def _render_pdf(raw, index, *, preview, notices=None):
    import pypdfium2 as pdfium
    from pathlib import Path

    with pdfium.PdfDocument(raw) as pdf:
        p = pdf[index]
        w, h = p.get_size()
        if not 0 < min(w, h) <= max(w, h) < 1e6:
            raise ValueError
        edge = MAX_IMAGE if preview else 3000
        scale = min(edge / max(w, h), 4)
        bitmap = p.render(scale=scale)
        try:
            im = bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()
            p.close()
        if preview:
            stream = io.BytesIO()
            im.save(stream, "JPEG", quality=89)
            return {"image": base64.b64encode(stream.getvalue()).decode("ascii"),
                    "preview": list(im.size), "mime": "image/jpeg", "pages": len(pdf), "page": index+1}
        from PIL import Image
        from tesserocr import PyTessBaseAPI, PSM
        from pdf_layout import deskew_angle, ocr_layout

        # All input is rendered locally. Never use document paths as engine arguments.
        label = f"第 {index + 1} 页"
        if notices is None:
            notices = []
        # Only called in a separate, serial document worker. Windows Tesseract
        # can misinterpret a non-ASCII absolute path in its narrow file API.
        # Resolve from this module, never from the caller or a shared document.
        with (
            contextlib.chdir(Path(__file__).resolve().parent),
            PyTessBaseAPI(path="./tessdata", lang="chi_sim+eng", psm=PSM.AUTO) as api,
        ):
            api.SetImage(im)
            text = api.GetUTF8Text()
            if not text.strip() and (angle := deskew_angle(im)):
                corrected = im.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="white")
                api.SetImage(corrected)
                text = api.GetUTF8Text()
                if text.strip():
                    im = corrected
                    notices.append(f"{label} OCR 在画面副本上纠偏 {angle}°，请用 read_image 核对原页。")
                else:
                    api.SetImage(im)
            if not text.strip():
                api.SetPageSegMode(PSM.SPARSE_TEXT)
                text = api.GetUTF8Text()
            # Snapshot geometry before a new SetImage invalidates the iterator.
            review = []
            arranged = ocr_layout(api, text, im.width, label, review)
            # Oversampling large glyphs can turn units into punctuation. Retry
            # once, within the same worker budget, retaining the original on ties.
            if text.strip() and api.MeanTextConf() < 90:
                height = _oversized_lines(api)
                if height > 72:
                    confidence = api.MeanTextConf()
                    size = tuple(max(1, round(n * 36 / height)) for n in im.size)
                    api.SetImage(im.resize(size, Image.Resampling.LANCZOS))
                    retry = api.GetUTF8Text()
                    if len(retry.strip()) >= len(text.strip()) * .8 and api.MeanTextConf() > confidence:
                        review = []
                        arranged = ocr_layout(api, retry, size[0], label, review)
            notices.extend(review)
            return arranged


def _pages(kind, raw, page, count_limit, offset, ocr, preview):
    with contextlib.ExitStack() as stack:
        if kind == "pdf":
            from pypdf import PdfReader
            pdf = PdfReader(io.BytesIO(raw), strict=False)
            if pdf.is_encrypted:
                return {"error": "encrypted"}
            count = len(pdf.pages)
        else:
            from office_reader import OfficeReader
            doc = OfficeReader(Package(stack.enter_context(zipfile.ZipFile(io.BytesIO(raw)))), kind)
            count = doc.count
            if count == 0:
                # A whole document with no readable units is skippable during
                # search. A bad page cursor on a readable file remains an error.
                if kind == "xlsx":
                    reasons = []
                    if doc.book.hidden_sheets:
                        reasons.append(f"隐藏 {doc.book.hidden_sheets} 张")
                    if doc.book.unsupported_sheets:
                        reasons.append(f"不支持或无法定位 {doc.book.unsupported_sheets} 张")
                    detail = "，".join(reasons) or "工作簿未列出工作表"
                    message = f"无可读工作表（{detail}）。请核对原件。"
                else:
                    message = "未找到可读幻灯片，请核对原件。"
                return {"error": "unreadable", "message": message}
        if page > count or page < 1:
            return {"error": "page", "pages": count}
        if preview:
            return _render_pdf(raw, page - 1, preview=True)
        segments, available = [], MAX_DOC_CHARS
        for idx in range(page - 1, min(count, page - 1 + count_limit)):
            notices = []
            source = "text"
            if kind == "pdf":
                label = f"第 {idx + 1} 页"
                if ocr:
                    try:
                        text = _render_pdf(raw, idx, preview=False, notices=notices)
                    except Exception:
                        return {"error": "ocr_failed"}
                    source = "ocr"
                else:
                    from pdf_layout import native_text
                    current = pdf.pages[idx]
                    text = native_text(current, label, notices)
                    try:
                        has_image = bool(len(current.images))
                    except Exception:
                        has_image = True
                    if not text.strip() or has_image:
                        reason = "未提取到文字" if not text.strip() else "含图片，文字层可能不完整"
                        notices.append(f"{label}{reason}。未做 OCR，可按页使用 ocr=true 或 read_image 核对。")
                lines = (text,)
            else:
                label, lines = doc.render(idx, notices.append)
            try:
                value, first_line, cut = _slice(lines, offset, min(available, MAX_OFFSET - offset))
            except IndexError:
                return {"error": "offset"}
            segments.append({"page": idx+1, "label": label[:200], "text": value, "truncated": cut,
                             "first_line": first_line, "start": offset, "warnings": notices, "source": source})
            if kind != "pdf" and hasattr(doc, "metadata"):
                segments[-1]["office"] = doc.metadata
            available -= len(value)
            offset = 0
            if cut or available <= 0:
                break
        last = segments[-1]
        return {"segments": segments, "pages": count, "partial": last["truncated"] or last["page"] < count}


def _limit_job():
    import uuid

    import win32api
    import win32job

    job = win32job.CreateJobObject(None, "Local\\FolderBridgeDoc-" + uuid.uuid4().hex)
    category = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, category)
    limits["ProcessMemoryLimit"] = 480 << 20
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    win32job.SetInformationJobObject(job, category, limits)
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    return job


def _worker(channel, kind, raw, page, count_limit, offset, ocr, preview):
    logging.disable(logging.CRITICAL)
    try:
        _job = _limit_job()  # Retain the handle until this worker exits.
        data = _image(raw) if kind == "image" else _pages(kind, raw, page, count_limit, offset, ocr, preview)
        channel.send_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))
    except (MemoryError, OverflowError):
        channel.send_bytes(b'{"error":"oversize"}')
    except Exception:  # noqa: BLE001 - normalize third-party parser failures at the process boundary
        channel.send_bytes(b'{"error":"unreadable"}')
    finally:
        channel.close()


def _pool_worker(req_rx, res_tx):
    """Isolated, memory-capped document worker. Processes bytes only, never paths."""
    logging.disable(logging.CRITICAL)
    try:
        _job = _limit_job()  # Retain the handle for the entire worker lifetime.
        while True:
            try:
                header_bytes = req_rx.recv_bytes(4096)
            except (EOFError, OSError):
                break
            if not header_bytes:
                break
            req = json.loads(header_bytes.decode("utf-8"))
            raw = req_rx.recv_bytes(64 << 20)
            try:
                data = (
                    _image(raw)
                    if req["kind"] == "image"
                    else _pages(
                        req["kind"],
                        raw,
                        req["page"],
                        req["count_limit"],
                        req["offset"],
                        req["ocr"],
                        req["preview"],
                    )
                )
                payload = json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")
            except (MemoryError, OverflowError):
                res_tx.send_bytes(b'{"error":"oversize"}')
                break
            except Exception:  # noqa: BLE001 - normalize third-party parser failures at the process boundary
                res_tx.send_bytes(b'{"error":"unreadable"}')
                break
            finally:
                raw = None
            try:
                res_tx.send_bytes(payload)
            except (EOFError, OSError):
                # The parent may have cancelled while the parser finished.
                break
            payload = None
            data = None
            gc.collect()
    finally:
        with contextlib.suppress(OSError):
            req_rx.close()
        with contextlib.suppress(OSError):
            res_tx.close()


class _WorkerHandle:
    def __init__(self, generation):
        self.generation = generation
        ctx = mp.get_context("spawn")
        req_rx, req_tx = ctx.Pipe(duplex=False)
        res_rx, res_tx = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_pool_worker, args=(req_rx, res_tx), daemon=True)
        try:
            proc.start()
        except Exception:
            for h in (req_rx, req_tx, res_rx, res_tx):
                with contextlib.suppress(OSError):
                    h.close()
            raise
        req_rx.close()
        res_tx.close()
        self.proc = proc
        self.req_tx = req_tx
        self.res_rx = res_rx
        self.jobs = 0
        self.last_used = time.monotonic()

    def reusable(self):
        return self.proc.is_alive() and self.jobs < MAX_WORKER_JOBS

    def healthy(self, now):
        return self.reusable() and now - self.last_used < WORKER_IDLE_SECONDS

    def close(self, *, force=False):
        if not force and self.proc.is_alive():
            with contextlib.suppress(OSError):
                self.req_tx.send_bytes(b"")
        for h in (self.req_tx, self.res_rx):
            with contextlib.suppress(OSError):
                h.close()
        if self.proc.pid is not None:
            self.proc.join(0.05 if force else 0.25)
            if self.proc.is_alive():
                with contextlib.suppress(OSError):
                    self.proc.terminate()
                self.proc.join(1)
            with contextlib.suppress(ValueError):
                self.proc.close()


def _schedule_expiry_locked():
    global _IDLE_TIMER
    # A checkout can only move the next idle deadline later. Re-evaluate
    # membership on wakeup instead of spawning a timer per document.
    if _IDLE_TIMER is None and _POOL:
        deadline = min(item.last_used for item in _POOL) + WORKER_IDLE_SECONDS
        try:
            timer = threading.Timer(max(0, deadline - time.monotonic()), _expire_idle)
            timer.daemon = True
            timer.start()
        except (OSError, RuntimeError):
            # If the system cannot create a thread, disable caching for
            # this return rather than losing an already parsed result.
            return False
        _IDLE_TIMER = timer
    return True


def _expire_idle():
    global _IDLE_TIMER
    with _LIFECYCLE_LOCK:
        with _POOL_LOCK:
            if _IDLE_TIMER is not threading.current_thread():
                return  # A cancelled timer from a previous connection.
            _IDLE_TIMER = None
            now = time.monotonic()
            stale = [item for item in _POOL if not item.healthy(now)]
            for item in stale:
                _POOL.remove(item)
            if not _schedule_expiry_locked():
                stale.extend(_POOL)
                _POOL.clear()
        for item in stale:
            item.close()


def _acquire_worker(generation):
    with _LIFECYCLE_LOCK:
        while True:
            with _POOL_LOCK:
                if generation != _POOL_GENERATION:
                    raise Denied("busy", "解析服务已重置，请重新发起读取。")
                if not _POOL:
                    break
                candidate = _POOL.pop()
            if candidate.healthy(time.monotonic()):
                return candidate
            candidate.close(force=True)
        return _WorkerHandle(generation)


def _release_worker(worker, *, reusable):
    if not reusable or not worker.reusable():
        worker.close(force=True)
        return
    with _POOL_LOCK:
        if worker.generation == _POOL_GENERATION and len(_POOL) < 2:
            worker.last_used = time.monotonic()
            _POOL.append(worker)
            if _schedule_expiry_locked():
                return
            _POOL.pop()
    worker.close()


def shutdown_workers():
    global _POOL_GENERATION, _IDLE_TIMER
    with _LIFECYCLE_LOCK:
        with _POOL_LOCK:
            _POOL_GENERATION += 1
            if _IDLE_TIMER is not None:
                _IDLE_TIMER.cancel()
                _IDLE_TIMER = None
            items = list(_POOL)
            _POOL.clear()
        # Active pipes belong to the borrower. A late return from this
        # generation will close its worker instead of populating the pool.
        for item in items:
            item.close()


atexit.register(shutdown_workers)


ERRORS = {
    "offset": "字符位置超过本页长度。",
    "ocr_failed": "本机 OCR 失败，未识别的页面请改用 read_image 核对。",
    "encrypted": "文档已加密，无法读取。",
    "oversize": "该文档或图片解码后超出安全上限。",
    "unreadable": "无法解析该文档或图片。可能是格式不符、损坏、加密或解析环境受限。",
}


def extract(kind, raw, page=1, *, many=False, seconds=12, alive=lambda: None,
            offset=0, page_count=None, ocr=False, preview=False):
    if (ocr or preview) and kind != "pdf":
        raise Denied("unsupported", "页图和 OCR 仅用于 PDF。")
    if not 0 <= offset <= MAX_OFFSET:
        raise Denied("offset", ERRORS["offset"])
    count_limit = page_count or (50 if many else 1)
    if kind == "text":
        if page != 1:
            raise Denied("page", "纯文本请用 offset 翻页。")
        content, codec = decode(raw)
        if offset > len(content):
            raise Denied("offset", ERRORS["offset"])
        return {
            "segments": [{"page": 1, "text": content[offset:], "label": codec, "truncated": False,
                          "start": offset, "first_line": 1+content.count("\n", 0, offset),
                          "source": "text", "warnings": []}],
            "pages": 1,
            "partial": False,
        }
    with _POOL_LOCK:
        generation = _POOL_GENERATION
    if not SLOTS.acquire(timeout=1):
        raise Denied("busy", "文档解析繁忙，请稍后再试。")
    try:
        header = json.dumps(
            dict(kind=kind, page=page, count_limit=count_limit, offset=offset, ocr=bool(ocr), preview=bool(preview)),
            separators=(",", ":"),
        ).encode("utf-8")
        end = time.monotonic() + seconds
        def check():
            alive()
            if time.monotonic() >= end:
                raise Denied("parse_timeout", "文件解析耗时过长，已结束本次解析。")

        alive()
        worker = None
        reusable = False
        try:
            # A failed first spawn is a per-document failure, just like a
            # failed replacement. Other selected files can still be read.
            worker = _acquire_worker(generation)
            check()
            try:
                worker.req_tx.send_bytes(header)
                worker.req_tx.send_bytes(raw)
            except OSError:
                # Stale idle worker exited before accepting input; retry once with a fresh worker.
                worker.close(force=True)
                worker = None
                check()
                worker = _acquire_worker(generation)
                check()
                worker.req_tx.send_bytes(header)
                worker.req_tx.send_bytes(raw)
            while not worker.res_rx.poll(0.05):
                check()
            check()
            data = json.loads(worker.res_rx.recv_bytes(10 << 20))
            check()
            worker.jobs += 1
            reusable = not data.get("error") or data.get("error") in ("page", "offset")
        except (OSError, EOFError, ValueError, MemoryError):
            raise Denied("unreadable", ERRORS["unreadable"]) from None
        finally:
            if worker is not None:
                _release_worker(worker, reusable=reusable)
        if data.get("error") == "page":
            raise Denied("page", f"页码超出范围，共 {data['pages']} 个可读单元。")
        if data.get("error"):
            raise Denied(data["error"], data.get("message", ERRORS[data["error"]]))
        return data
    finally:
        SLOTS.release()
