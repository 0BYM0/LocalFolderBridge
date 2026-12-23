"""FolderBridge desktop entry point. Build with PyInstaller on Windows x64."""

import contextlib
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()


def startup_tunnel(args):
    """A non-secret ID can be prefilled. Never accept a credential or start sharing."""
    if not args:
        return ""
    if len(args) != 2 or args[0] != "--tunnel-id":
        raise ValueError("Unsupported argument")
    from tunnel import TunnelError, validate_tunnel_id

    try:
        validate_tunnel_id(args[1])
    except TunnelError:
        raise ValueError("Invalid tunnel ID") from None
    return args[1]


def main():
    if sys.argv[1:] == ["--self-test"]:
        try:
            from selfcheck import run_check

            run_check(print if sys.stdout else (lambda line: None))
            return 0
        except Exception:  # noqa: BLE001 - self-test process boundary, return nonzero for any failure
            if sys.stderr:
                import traceback

                traceback.print_exc()
            return 1
    try:
        prefill = startup_tunnel(sys.argv[1:])
    except ValueError:
        return 2
    import ctypes

    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    from instance import first_instance, watch_activation

    with first_instance(r"Local\LocalFolderBridge.Public.Tunnel.v1") as signal:
        if signal is None:
            return 0
        import tkinter as tk
        from desktop import Desktop

        root = tk.Tk()
        root.withdraw()
        _app = Desktop(root, prefill=prefill)
        root.deiconify()
        watch_activation(root, signal, lambda: _app.quitting)
        from local_status import publisher
        from endpoint import VERSION

        with publisher(_app, VERSION):
            root.mainloop()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
