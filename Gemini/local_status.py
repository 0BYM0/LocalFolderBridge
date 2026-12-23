"""One-way, session-local observation. Never dispatch work or call a Tk method here."""
import contextlib
import json
import os
import threading
import time

import pywintypes
import win32api
import win32event
import win32file
import win32pipe
import win32security
import win32ts

PRODUCT = "Gemini"
LIMIT = 32768
HISTORY = 12


def activity(data, status, error, batch):
    # Whitelist scalar values at the delivery boundary. Do not parse localized summaries.
    result = dict(batch=bool(batch), delivery={"已交给本机传输层": "sent_to_transport",
                  "传输状态未知": "unknown"}.get(status, "not_sent"))
    if error:
        result["kind"] = "limit" if error == "output_limit" else "failed"
    elif data.get("ranges"):
        result["kind"] = "read"
        if result["delivery"] == "sent_to_transport":
            parts = data["ranges"]
            if len(parts) == 2 and parts[0]["page"] == parts[1]["page"]:
                result.update(gap_start=parts[0]["offset"] + parts[0]["end"] - parts[0]["start"],
                              gap_end=parts[1]["offset"])
            result.update(chars=sum(p["end"]-p["start"] for p in parts),
                          first_unit=parts[0]["page"], last_unit=parts[-1]["page"],
                          first_offset=parts[0]["offset"],
                          last_end=parts[-1]["offset"]+parts[-1]["end"]-parts[-1]["start"],
                          ocr=any(p["source"] == "ocr" for p in parts))
    elif "checked_files" in data:
        result["kind"] = "search"
        if result["delivery"] == "sent_to_transport":
            result.update(checked=data["checked_files"], skipped=data["skipped_files"],
                          partial=data["partial_files"], matches=data["match_count"], more=bool(data["more"]))
            if data.get("evidence_chars"):
                result["evidence_chars"] = data["evidence_chars"]
            if data.get("full_hit_chars"):
                result["full_hit_chars"] = data["full_hit_chars"]
            if data.get("context_parts"):
                result.update(context_parts=data["context_parts"], context_chars=data["context_chars"])
            if "narrowed" in data:
                result["narrowed"] = bool(data["narrowed"])
                if data.get("context_kind") in ("fields", "folded"):
                    result["context_kind"] = data["context_kind"]
                if "omitted_lines" in data:
                    result["omitted_lines"] = data["omitted_lines"]
                if "missing_fields" in data:
                    result.update(missing_fields=data["missing_fields"], repeated_fields=data["repeated_fields"])
    elif "count" in data:
        result["kind"] = "list"
        if result["delivery"] == "sent_to_transport":
            result.update(entries=data["count"], more=bool(data["more"]))
    else:
        result["kind"] = "preview"
        if result["delivery"] == "sent_to_transport" and "page" in data:
            result["page"] = data["page"]
    return result


def sample(ui, version):
    """Take a bounded point-in-time copy. In particular do not call gate._expire()."""
    header = dict(protocol=1, product=PRODUCT, version=version, sampled_ms=time.time_ns()//1000000)
    conn = ui.connection
    direct = getattr(ui, "chrome", None) if conn is None else None
    if conn is None and direct is None:
        return dict(header, state="disconnected", roots=0, tasks=0, recent=[])
    if direct is None and conn.stop_event.is_set():
        return dict(header, state="stopping")
    server = (conn or direct).server
    gate = server.gate
    if not gate.lock.acquire(timeout=0.05):
        return dict(header, state="unknown")
    try:
        if (conn is not ui.connection or (direct is not None and direct is not ui.chrome)
                or gate._stopped or (conn is not None and conn.stop_event.is_set())):
            return dict(header, state="stopping")
        if direct is None and not conn.connected.is_set():
            return dict(header, state="connecting")
        now = gate.clock()
        deadline = getattr(gate, "_link_deadline", None)
        if ((deadline is not None and now >= deadline)
                or (gate._health_limit is not None and now >= gate._health_limit)
                or any(now >= (g.deadline if hasattr(g, "deadline") else g.until) for g in gate._grants)):
            # The ordinary owner thread is responsible for clearing expired state.
            return dict(header, state="unknown")
        paused = (gate.session_paused or getattr(gate, "_paused", False)
                  or (gate._health_limit is not None and now >= gate._health_limit-60))
        result = dict(header, state="paused" if paused else "connected",
                      mode="direct" if direct is not None else "continuous" if gate.continuous else "individual",
                      roots=len(gate._roots if gate.continuous else gate._grants),
                      tasks=sum(bool(getattr(g,"task",False)) for g in gate._grants),
                      approval_pending=gate._pending is not None, preauthorized=gate._pre is not None,
                      last_end=gate.last_end, recent=[])
        if gate.per_request:
            result.update(per_request=True, released=gate.released, query_access=gate.query_access())
        if direct is None:
            with server._counter_lock:
                result.update(connection=server.observation_id, requests=server.requests,
                              lists=server.lists, attempts=server.attempts, executions=server.calls,
                              operations=server.operations.copy())
            result["timing"] = dict(requests=server.request_times.sample(), tools=server.tool_times.sample())
            result["http"] = server.http.sample()
        if not paused:
            for owner, row in gate._rows or ():
                if len(result["recent"]) == HISTORY:
                    break
                if owner is not None:
                    result["recent"].append(dict(row["metrics"]))
        return result
    finally:
        gate.lock.release()


def pipe_name(product=PRODUCT):
    session = win32ts.ProcessIdToSessionId(os.getpid())
    return rf"\\.\pipe\LocalFolderBridge.Public.{product}.v1.{session}"


def _attributes():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
        sid, = [sid for sid, flags in groups if flags & 0xc0000000 == 0xc0000000]
    finally:
        token.Close()
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, 0x120089, sid)  # FILE_GENERIC_READ
    attrs = pywintypes.SECURITY_ATTRIBUTES()
    attrs.bInheritHandle = False
    attrs.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, acl, False)
    return attrs


def _pipe(name):
    return win32pipe.CreateNamedPipe(
        name, win32pipe.PIPE_ACCESS_OUTBOUND | win32pipe.FILE_FLAG_FIRST_PIPE_INSTANCE |
        win32file.FILE_FLAG_OVERLAPPED, win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
        1, LIMIT, 0, 250, _attributes())


def serve(name, snapshot, stop, ready):
    # A single outbound message. Never wait indefinitely for a reader to drain it.
    try:
        handle = _pipe(name)
    except (pywintypes.error, OSError, ValueError):
        return  # A collision or forbidden DACL must never enable a fallback.
    with contextlib.closing(handle):
        event = win32event.CreateEvent(None, True, False, None)
        with contextlib.closing(event):
            while not stop.is_set():
                op = pywintypes.OVERLAPPED()
                op.hEvent = event
                try:
                    win32event.ResetEvent(event)
                    try:
                        rc = win32pipe.ConnectNamedPipe(handle, op)
                    except pywintypes.error as exc:
                        if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                            raise
                        rc = 535
                    ready.set()
                    if rc == 997:
                        while win32event.WaitForSingleObject(event, 200) == 258:
                            if stop.is_set():
                                win32file.CancelIo(handle)
                                break
                        win32file.GetOverlappedResult(handle, op, True)
                    if stop.is_set():
                        return
                    message = json.dumps(snapshot(), separators=(",",":"), allow_nan=False).encode("ascii")+b"\n"
                    if len(message) > LIMIT:
                        continue
                    win32event.ResetEvent(event)
                    rc, n = win32file.WriteFile(handle, message, op)
                    if rc == 997:
                        if win32event.WaitForSingleObject(event, 300) == 258:
                            win32file.CancelIo(handle)
                        win32file.GetOverlappedResult(handle, op, True)
                    stop.wait(0.25)
                except (pywintypes.error, OSError, ValueError, TypeError, AttributeError, KeyError):
                    stop.wait(0.02)
                finally:
                    with contextlib.suppress(pywintypes.error, OSError):
                        win32pipe.DisconnectNamedPipe(handle)


@contextlib.contextmanager
def publisher(ui, version, *, name=None):
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(target=serve, args=(name or pipe_name(), lambda: sample(ui, version), stop, ready),
                              name="local-status", daemon=True)
    thread.start()
    try:
        yield ready
    finally:
        stop.set()
        thread.join(0.8)
