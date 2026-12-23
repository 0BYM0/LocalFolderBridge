import gc
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))


@pytest.fixture
def files():
    from filesystem import SECRET

    # tempfile can generate names such as "例子 文件-1234_env". This fixture
    # needs an ordinary directory. Protected paths have their own tests.
    for _ in range(8):
        with tempfile.TemporaryDirectory(dir=HERE, prefix="例子 文件-") as d:
            if SECRET.search(Path(d).name):
                continue
            yield Path(d)
            return
    pytest.fail("Could not create an ordinary test directory")


@pytest.fixture
def grant(files):
    from library import Library
    from permissions import Permissions

    gate = Permissions(wait=0)
    gate.preauthorize(str(files))
    key = gate.request(str(files), "caller")["folder_id"]
    return Library(gate), gate.get(key, "caller")


@pytest.fixture(scope="session")
def _tk_root():
    """Load Tcl once, as in the desktop application."""
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    try:
        yield root
    finally:
        root.destroy()
        gc.collect()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    """Collect after pytest releases funcargs, before the next worker can run GC."""
    uses_tk = "tk_session" in getattr(item, "fixturenames", ())
    try:
        return (yield)
    finally:
        if uses_tk:
            gc.collect()


@pytest.fixture(scope="module")
def tk_session(_tk_root):
    return _tk_root


@pytest.fixture
def tk_window(tk_session, files, monkeypatch):
    import tkinter as tk
    import desktop

    monkeypatch.setattr(desktop, "CONNECTION_LOG", files / "connections.log")
    window = tk.Toplevel(tk_session)
    window.withdraw()
    try:
        yield window
    finally:
        for job in window.tk.splitlist(window.tk.call("after", "info")):
            window.after_cancel(job)
        window.destroy()
