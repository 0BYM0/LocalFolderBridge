"""Use a private test event. Do not touch a real app window or the desktop."""
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import win32event
from instance import first_instance, watch_activation


def test_duplicate_exits_signals_once_and_never_opens_its_own_ui():
    name = "Local\\Window-test-" + uuid.uuid4().hex
    events, jobs = [], []
    root = SimpleNamespace(deiconify=lambda: events.append("show"),
                           lift=lambda: events.append("raise"),
                           after=lambda ms, fn: jobs.append(fn))
    with first_instance(name) as channel:
        assert channel is not None
        watch_activation(root, channel, lambda: False)
        assert not events and len(jobs) == 1
        with first_instance(name) as duplicate:
            assert duplicate is None
        jobs.pop()()
        assert events == ["show", "raise"]
        jobs.pop()()
        assert events == ["show", "raise"]
        assert win32event.WaitForSingleObject(channel, 0) == win32event.WAIT_TIMEOUT
        jobs.clear()
        with first_instance(name) as duplicate:
            assert duplicate is None
        watch_activation(root, channel, lambda: True)
        assert not jobs and len(events) == 2
    with first_instance(name) as fresh:
        assert fresh is not None
        assert win32event.WaitForSingleObject(fresh, 0) == win32event.WAIT_TIMEOUT


def test_second_process_does_not_stay_running():
    name = "Local\\Window-test-" + uuid.uuid4().hex
    code = ("from instance import first_instance\n"
            "import sys\n"
            "with first_instance(sys.argv[1]) as h:\n"
            "    assert h is None\n")
    with first_instance(name) as channel:
        subprocess.run([sys.executable, "-B", "-c", code, name], check=True, timeout=8,
                       creationflags=subprocess.CREATE_NO_WINDOW,
                       cwd=Path(__file__).resolve().parents[1])
        assert win32event.WaitForSingleObject(channel, 500) == win32event.WAIT_OBJECT_0
        assert win32event.WaitForSingleObject(channel, 0) == win32event.WAIT_TIMEOUT
