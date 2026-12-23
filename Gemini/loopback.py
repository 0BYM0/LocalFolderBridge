"""Exclusive IPv4 loopback socket. Subclasses supply mutually independent ASGI apps."""
import socket
import threading
import time

import uvicorn


class Loopback:
    def __init__(self, port=0):
        self.port = port
        self.thread = self.server = self.socket = self.app = None

    def make_app(self):
        raise NotImplementedError

    def start(self):
        if self.socket is not None:
            raise RuntimeError("服务已启动。")
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.socket.bind(("127.0.0.1", self.port))
            self.port = self.socket.getsockname()[1]
            self.address = f"http://127.0.0.1:{self.port}"
            self.app = self.make_app()
            cfg = uvicorn.Config(
                self.app, log_config=None, log_level="critical", access_log=False,
                proxy_headers=False, server_header=False, ws="none", loop="asyncio",
                timeout_graceful_shutdown=2, timeout_keep_alive=65, limit_concurrency=30,
            )
            self.server = uvicorn.Server(cfg)
            self.thread = threading.Thread(
                target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True
            )
            self.thread.start()
            until = time.monotonic() + 9
            while not self.server.started:
                if not self.thread.is_alive() or time.monotonic() > until:
                    raise RuntimeError("本机服务无法启动。请检查安全软件。")
                time.sleep(0.025)
            return self
        except Exception:
            self.stop()
            raise

    def stop(self):
        if self.app:
            self.app.shutdown()
        self.gate.stop()
        if self.server:
            self.server.should_exit = True
        if self.thread and self.thread.is_alive():
            self.thread.join(3)
        if self.socket:
            self.socket.close()
