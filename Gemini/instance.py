"""One interactive window per Windows session. No files, sockets, or user data in IPC."""

import contextlib

import win32api
import win32event


@contextlib.contextmanager
def first_instance(name):
    # An auto-reset event carries a single "show my window" bit. It accepts no
    # command, path or other payload. Keep the existing single-instance mutex.
    signal = win32event.CreateEvent(None, False, False, name + ".ShowWindow")
    try:
        mutex = win32event.CreateMutex(None, False, name)
        try:
            if win32api.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                win32event.SetEvent(signal)
                yield None
            else:
                yield signal
        finally:
            mutex.Close()
    finally:
        signal.Close()


def watch_activation(root, signal, quitting):
    """Handle a second launch on the original Tk thread. Do not change its connection or grants."""
    if quitting():
        return
    if win32event.WaitForSingleObject(signal, 0) == win32event.WAIT_OBJECT_0:
        root.deiconify()
        root.lift()
    root.after(350, lambda: watch_activation(root, signal, quitting))
