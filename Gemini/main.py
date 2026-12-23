"""Local Folders, Windows x64. Only interactive startup and an offline test are accepted."""

import contextlib
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()


def main():
    if sys.argv[1:] == ["--self-test"]:
        try:
            from selfcheck import run_check

            run_check(print if sys.stdout else lambda line: None)
            return 0
        except Exception:  # noqa: BLE001 - executable self-test boundary
            if sys.stderr:
                import traceback

                traceback.print_exc()
            return 1
    if sys.argv[1:]:
        return 2
    import ctypes

    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    from instance import first_instance, watch_activation

    with first_instance(r"Local\LocalFolderBridge.Public.Paired.v1") as signal:
        if signal is None:
            return 0
        import tkinter as tk
        from desktop import Desktop

        root = tk.Tk()
        root.withdraw()
        _app = Desktop(root)
        root.deiconify()
        watch_activation(root, signal, lambda: _app.quitting)
        from local_status import publisher
        from endpoint import VERSION

        with publisher(_app, VERSION):
            root.mainloop()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
