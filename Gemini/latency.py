"""Bounded, connection-local durations. Never inspect payloads or identifiers."""
import threading
import time
from collections import deque
from contextlib import contextmanager


class HttpTimeline:
    """Per-connection ASGI milestones. Only numbers and fixed enums may enter the ring."""

    METHODS = frozenset(("initialize", "notifications/initialized", "tools/list", "tools/call",
                         "ping", "notifications/cancelled", "resources/list", "prompts/list"))
    TOOLS = frozenset(("check_connection", "read_shared_folder", "list_files", "search_text",
                       "read_file", "read_image", "open_folder", "close_folder", "read_batch"))
    ROUTES = frozenset(("mcp", "metadata", "token", "pair"))

    def __init__(self, clock=time.perf_counter_ns, wall=time.time_ns):
        self._clock, self._wall = clock, wall
        self._origin = clock()
        self._lock = threading.Lock()
        # Periodic public discovery checks must not evict all the actual calls.
        self._events = deque(maxlen=40)
        self._metadata = deque(maxlen=4)
        self._active = self._total = 0

    @staticmethod
    def _label(value, allowed):
        return value if type(value) is str and value in allowed else "other"

    def begin(self, route):
        with self._lock:
            now = self._clock()
            self._total += 1
            self._active += 1
            row = dict(seq=self._total, at_ms=self._wall() // 1_000_000,
                       offset_us=(now - self._origin) // 1000, route=self._label(route, self.ROUTES),
                       method=None, tool=None, enter_us=None, status=None, headers_us=None,
                       sent_us=None, body_us=None, send_us=0, out_bytes=0, elapsed_us=0, done=False)
            span = (now, row)
            ring = self._metadata if row["route"] == "metadata" else self._events
            ring.append(span)
            return span

    @contextmanager
    def io(self, span, *, sending=False):
        """Include blocked or cancelled I/O, without treating it as successful."""
        started = self._clock()
        try:
            yield
        finally:
            elapsed = (self._clock() - started) // 1000
            row = span[1]
            with self._lock:
                if sending:
                    row["send_us"] += elapsed
                else:
                    row["body_us"] = elapsed

    def enter(self, span, method, tool):
        """Only after successful authorization and buffering. Never keep the RPC object."""
        start, row = span
        with self._lock:
            row["enter_us"] = (self._clock() - start) // 1000
            row["method"] = self._label(method, self.METHODS)
            if row["method"] == "tools/call":
                row["tool"] = self._label(tool, self.TOOLS)

    def sent(self, span, status, size, final):
        """Called after ASGI send returns. No inference of remote consumption."""
        start, row = span
        with self._lock:
            elapsed = (self._clock() - start) // 1000
            if status is not None:
                row.update(status=status, headers_us=elapsed)
            if row["route"] == "mcp":
                row["out_bytes"] += size
            if final:
                row["sent_us"] = elapsed

    def end(self, span):
        start, row = span
        with self._lock:
            self._active -= 1
            row.update(elapsed_us=(self._clock() - start) // 1000, done=True)

    def sample(self):
        with self._lock:
            now = self._clock()
            rows = [r.copy() if r["done"] else dict(r, elapsed_us=(now - start) // 1000)
                    for ring in (self._events, self._metadata) for start, r in ring]
            return dict(total=self._total, active=self._active,
                        events=sorted(rows, key=lambda r: r["seq"]))


class Durations:
    """Track both work (sum) and wall time (union) for overlapping intervals."""

    # On the supported Windows/Python 3.12 build, monotonic_ns uses a 15.625 ms
    # tick. The monotonic performance counter also resolves sub-ms file calls.
    def __init__(self, clock=time.perf_counter_ns):
        self._clock = clock
        self._lock = threading.Lock()
        self._active = self._finished = 0
        self._total = self._peak = self._last = 0
        self._busy = self._between = 0
        self._transition = None

    def begin(self):
        with self._lock:
            now = self._clock()
            if not self._active:
                if self._transition is not None:
                    self._between += now - self._transition
                self._transition = now
            self._active += 1
            return now

    def end(self, start):
        with self._lock:
            now = self._clock()
            self._active -= 1
            if not self._active:
                self._busy += now - self._transition
                self._transition = now
            self._finished += 1
            self._last = now - start
            self._total += self._last
            self._peak = max(self._peak, self._last)

    def sample(self):
        with self._lock:
            now = self._clock()
            busy = self._busy + (now - self._transition if self._active else 0)
            idle = None if self._active or not self._finished else (now - self._transition) // 1_000_000
            return dict(active=self._active, finished=self._finished, total_us=self._total // 1000,
                        last_us=self._last // 1000 if self._finished else None, max_us=self._peak // 1000,
                        busy_us=busy // 1000, between_us=self._between // 1000, idle_ms=idle)

    def measure_mcp(self, app):
        """After Gateway authenticates and buffers the request, up to ASGI return."""
        async def measured(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            start = self.begin()
            try:
                return await app(scope, receive, send)
            finally:
                self.end(start)
        return measured
