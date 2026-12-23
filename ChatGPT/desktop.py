"""Windows UI. No browser login data, public URLs or assistant-controlled UI actions."""

from __future__ import annotations

import math
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from itertools import islice
from tkinter import filedialog, messagebox

import pywintypes
import win32api
from connection_history import CONNECTION_LOG, ConnectionHistory
from endpoint import VERSION
from filesystem import Denied
from report_view import ReportView
from selfcheck import run_check
from session_view import SessionView
from tunnel import (
    BASE_DIR,
    Connection,
    TunnelError,
    explain_retry,
    forget,
    recall,
    remember,
    validate_login,
    validate_tunnel_id,
    windows_proxy,
)

BG, CARD, INK = "#f2f5f3", "#ffffff", "#172d2c"
FAINT, MUTED, EDGE = "#eef3f1", "#536662", "#d7e1dc"
GREEN, DARK, LIGHT = "#07634f", "#07503f", "#daf1e8"
RED, PALE, AMBER = "#a02e25", "#fce9e5", "#864f15"
TUNNELS = "https://platform.openai.com/settings/organization/tunnels"
KEYS = "https://platform.openai.com/settings/organization/api-keys"
PLUGINS = "https://chatgpt.com/plugins"
GUIDE = "https://developers.openai.com/api/docs/guides/secure-mcp-tunnels"


def countdown(until):
    left = max(0, math.ceil(until - time.monotonic()))
    mins, seconds = divmod(left, 60)
    return f"{mins:02}:{seconds:02}" if mins < 60 else f"{mins // 60}:{mins % 60:02}:{seconds:02}"


def _work_area(root):
    screen = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    try:
        info = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), 1))
        if tuple(info["Monitor"]) == screen:
            return info["Work"]
    except pywintypes.error:
        pass
    return screen


def _geometry(work, width, height):
    # Avoid a cascaded initial position placing the disconnect button offscreen.
    left, top, right, bottom = work
    x = left + max(0, (right - left - width) // 2)
    y = top + max(0, (bottom - top - height - 40) // 2)
    return f"{width}x{height}+{x}+{y}"


class Desktop:
    def __init__(self, root, *, load_config=True, prefill=""):
        if prefill:
            validate_tunnel_id(prefill)
        self.prefill = prefill
        self.loaded_saved = False
        self.root = root
        self.events = queue.Queue()
        self.connection = None
        self.grant_mode = None
        self.retry_reason = ""
        self.access_paused = self.reauthorize = False
        self.journal = ConnectionHistory(CONNECTION_LOG)
        self.dialog = self.check_window = None
        self.checking = self.quitting = False
        self.request_id = ""
        self.group = 0
        self.save = tk.BooleanVar(value=False)
        self.minutes = tk.IntVar(value=60)
        self.keep_existing = tk.BooleanVar(value=False)
        self.manager = None
        self.progress_window = None
        self.manage_rows = []
        self.tid, self.key = tk.StringVar(), tk.StringVar()
        work = _work_area(root)
        width, height = work[2] - work[0], work[3] - work[1]
        self.scale = max(
            0.78,
            min(
                root.winfo_fpixels("1i") / 96,
                (height - 78) / 690,
                (width - 40) / 724,
                2.5,
            ),
        )
        self.icon = str(BASE_DIR / "assets" / "folder.ico")
        p = self.px
        if os.path.isfile(self.icon):
            root.iconbitmap(self.icon)
        root.title(f"LocalFolderBridge  ·  Tunnel {VERSION}  ·  Preview")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.shutdown)
        root.minsize(p(672), p(652))
        root.geometry(_geometry(work, p(712), p(680)))
        header = self.frame(root, BG)
        header.pack(fill="x", padx=p(30), pady=(p(23), p(19)))
        self.draw_logo(header)
        titles = self.frame(header, BG)
        titles.pack(side="left", padx=p(14))
        self.label(titles, "LocalFolderBridge", 24, bold=True).pack(anchor="w")
        self.label(titles, "Tunnel  ·  适用于 ChatGPT 网页版", 12, MUTED).pack(anchor="w")
        self.status = self.label(header, "  未连接  ", 13, MUTED, bg="#e4eae7", bold=True)
        self.status.pack(side="right", ipadx=p(5), ipady=p(6))
        footer = self.frame(root, BG)
        footer.pack(side="bottom", fill="x", padx=p(30), pady=(p(10), p(16)))
        self.offline = self.link(footer, "离线自检", self.offline_check)
        self.offline.pack(side="left")
        self.link(footer, "使用说明", self.show_guide).pack(side="left", padx=p(20))
        self.link(footer, "连接记录", self.show_history).pack(side="left")
        self.label(footer, f"Tunnel   /   v{VERSION}", 12, MUTED).pack(side="right")
        self.page = self.frame(root, CARD, border=True)
        self.page.pack(fill="both", expand=True, padx=p(28))
        self.setup = self.frame(self.page, CARD)
        self.live = self.frame(self.page, CARD)
        self.setup.pack(fill="both", expand=True, padx=p(25), pady=p(22))
        self.session = SessionView(self)
        self.setup_view()
        self.live_view()
        if prefill:
            self.tid.set(prefill)
            self.message(
                "已识别 Windows 系统代理并预填隧道 ID。请在第二栏粘贴运行密钥。"
                if windows_proxy()
                else "已预填隧道 ID。核对后，请在上方粘贴运行密钥。",
                GREEN,
            )
            root.after_idle(self.key_entry.focus_set)
        elif load_config:
            try:
                tid, key = recall()
                if tid and key:
                    self.loaded_saved = True
                    self.tid.set(tid)
                    self.key.set(key)
                    self.save.set(True)
                    self.message("已读取保存的连接。点「本次连接持续只读」选择本次目录。", GREEN)
                    root.after_idle(self.session_btn.focus_set)
            except (OSError, ValueError, TypeError, pywintypes.error, TunnelError):
                self.message("无法解密已保存的连接，请清除并重新填写。", AMBER)
        root.after(130, self.tick)

    def px(self, value):
        return round(value * self.scale)

    def font(self, size=14, bold=False):
        return ("Microsoft YaHei UI", -max(10, self.px(size)), "bold" if bold else "normal")

    def frame(self, parent, bg=CARD, border=False):
        return tk.Frame(parent, bg=bg, highlightbackground=EDGE, highlightthickness=int(border), bd=0)

    def label(self, parent, text="", size=14, color=INK, *, bg=None, bold=False, wrap=None):
        return tk.Label(
            parent,
            text=text,
            font=self.font(size, bold),
            fg=color,
            bg=bg or parent["bg"],
            anchor="w",
            justify="left",
            padx=0,
            pady=0,
            bd=0,
            wraplength=self.px(wrap or 0),
        )

    def button(self, parent, text, command, style="primary", size=14):
        bg, hover, fg = {
            "primary": (GREEN, DARK, "white"),
            "quiet": (FAINT, "#dfeae5", INK),
            "danger": (PALE, "#f9d9d3", RED),
            "link": (parent["bg"], parent["bg"], GREEN),
        }[style]
        b = tk.Button(
            parent,
            text=text,
            command=command,
            font=self.font(size, style != "link"),
            bg=bg,
            fg=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            activebackground=hover,
            activeforeground=fg,
            disabledforeground="#899993",
            highlightthickness=0,
            padx=self.px(0 if style == "link" else 16),
            pady=self.px(1 if style == "link" else 9),
        )
        b.bind("<Enter>", lambda e: b.configure(bg=hover) if b["state"] == "normal" else None)
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        # Give keyboard focus a non-colour cue without increasing row height.
        b.bind("<FocusIn>", lambda _: b.configure(underline=0))
        b.bind("<FocusOut>", lambda _: b.configure(underline=-1))
        return b

    def link(self, parent, text, command):
        return self.button(parent, text, command, "link", 13)

    def draw_logo(self, parent):
        p = self.px
        image = tk.Canvas(parent, width=p(49), height=p(49), bg=BG, highlightthickness=0)
        image.pack(side="left")

        def poly(coords, color):
            image.create_polygon(*(p(x) for x in coords), fill=color)

        poly([3, 7, 19, 7, 24, 12, 46, 12, 46, 40, 3, 40], "#6abf9c")
        poly([3, 17, 46, 17, 46, 40, 3, 40], GREEN)
        image.create_line(
            *(p(x) for x in [17, 28, 22, 32, 32, 23]),
            fill="white",
            width=p(3),
            joinstyle="round",
            capstyle="round",
        )

    def divider(self, parent):
        tk.Frame(parent, height=1, bg=EDGE).pack(fill="x", pady=self.px(15))

    def input(self, parent, title, url, action, var, password=False):
        p = self.px
        top = self.frame(parent)
        top.pack(fill="x", pady=(p(13), p(5)))
        self.label(top, title, 14, bold=True).pack(side="left")
        self.link(top, action + " ↗", lambda: webbrowser.open(url)).pack(side="right")
        border = self.frame(parent, "#fbfcfb", True)
        border.pack(fill="x")
        e = tk.Entry(
            border,
            font=self.font(15),
            relief="flat",
            bd=0,
            fg=INK,
            bg=border["bg"],
            textvariable=var,
            show="●" if password else "",
            insertbackground=GREEN,
            exportselection=False,
        )
        e.pack(fill="x", ipady=p(7), padx=p(10))
        e.bind("<FocusIn>", lambda event: border.configure(highlightbackground=GREEN))
        e.bind("<FocusOut>", lambda event: border.configure(highlightbackground=EDGE))
        if password:
            for ev in ("<<Copy>>", "<<Cut>>"):
                e.bind(ev, lambda event: "break")
        return e

    def setup_view(self):
        page, p = self.setup, self.px
        self.label(page, "连接 OpenAI 私有隧道", 20, bold=True).pack(anchor="w")
        self.label(
            page,
            "请核对下方 ID 与 ChatGPT 中选择的隧道一致。本次启动没有读取已保存的密钥。"
            if self.prefill
            else "先在平台创建专用隧道，关联你的 ChatGPT 工作区。请勿复用其他插件正在使用的隧道。",
            13,
            MUTED,
            wrap=555,
        ).pack(anchor="w", pady=(p(6), p(2)))
        self.id_entry = self.input(page, "隧道 ID    ·    tunnel_ 开头", TUNNELS, "管理隧道", self.tid)
        self.key_entry = self.input(
            page, "运行密钥    ·    sk- 开头", KEYS, "创建运行密钥", self.key, True
        )
        self.label(
            page,
            "仅需 Tunnels 的 Read 和 Use 权限。密钥只填在这里，切勿发送到聊天中。",
            12,
            MUTED,
            wrap=555,
        ).pack(anchor="w", pady=(p(6), 0))
        prefs = self.frame(page)
        prefs.pack(fill="x", pady=(p(9), p(10)))
        self.checkbox = tk.Checkbutton(
            prefs,
            text="使用 Windows 加密并记住连接",
            variable=self.save,
            font=self.font(13),
            fg=INK,
            bg=CARD,
            activebackground=CARD,
            selectcolor=CARD,
            bd=0,
            padx=0,
            pady=0,
        )
        self.checkbox.pack(side="left")
        self.forget_button = self.link(prefs, "清除已保存的连接", self.erase)
        self.forget_button.pack(side="right")
        modes = self.frame(page)
        modes.pack(fill="x")
        self.session_btn = self.button(modes, "本次连接持续只读…", self.session.open)
        self.session_btn.pack(side="left", fill="x", expand=True)
        self.start_btn = self.button(modes, "连接并等待 ChatGPT  ·  逐次确认", self.connect, "quiet")
        self.start_btn.pack(side="right", padx=(p(8), 0))
        for widget in (self.key_entry, self.session_btn):
            widget.bind("<Return>", self.open_session)
            widget.bind("<KP_Enter>", self.open_session)
        self.msg = self.label(page, "", 13, MUTED, wrap=550)
        self.msg.pack(anchor="w", pady=(p(8), p(8)))
        self.message("暂时没有密钥，也可以先点左下角的「离线自检」。")
        intro = self.frame(page, FAINT)
        intro.pack(fill="x", side="bottom")
        self.label(intro, "选择本次共享范围", 14, bold=True).pack(
            anchor="w", padx=p(15), pady=(p(10), p(3))
        )
        self.label(
            intro,
            "仅在个人专用隧道使用持续只读。先选主目录，连接后可读取其普通子目录。临时访问可选右侧逐次确认。返回内容会进入 ChatGPT 对话。",
            13,
            MUTED,
            wrap=522,
        ).pack(anchor="w", padx=p(15), pady=(0, p(11)))

    def live_view(self):
        page, p = self.live, self.px
        row = self.frame(page)
        row.pack(fill="x")
        self.label(row, "在 ChatGPT 中使用", 19, bold=True).pack(side="left")
        self.link(row, "打开插件页 ↗", lambda: webbrowser.open(PLUGINS)).pack(side="right")
        self.label(
            page,
            "首次使用时，添加自定义 MCP 服务器，选择 Tunnel 和同一个隧道 ID，认证选 No authentication，创建并安装到个人账号。",
            13,
            MUTED,
            wrap=565,
        ).pack(anchor="w", pady=(p(7), p(8)))
        self.label(
            page,
            "在新对话中输入 @ 选中插件，再发「请打开 D:\\论文，概括目录里的研究主题」。",
            13,
            INK,
            wrap=555,
        ).pack(anchor="w")
        self.link(row, "复制隧道 ID", self.copy_tunnel_id).pack(side="right", padx=p(13))
        self.divider(page)
        row = self.frame(page)
        row.pack(fill="x")
        self.share_heading = self.label(row, "当前未共享文件夹", 17, bold=True)
        self.share_heading.pack(side="left")
        self.manage_btn = self.link(row, "管理授权", self.manage)
        self.manage_btn.pack(side="left", padx=p(12))
        self.timer = self.label(row, "", 14, GREEN, bold=True)
        self.timer.pack(side="right")
        self.location = self.label(page, "", 13, MUTED, wrap=550)
        self.location.pack(anchor="w", pady=(p(5), p(9)))
        row = self.frame(page)
        row.pack(fill="x")
        self.choose_btn = self.button(row, "预先授权一次", self.choose)
        self.choose_btn.pack(side="left")
        self.copy_btn = self.button(row, "复制提问示例", self.copy, "quiet")
        self.copy_btn.pack(side="left", padx=p(8))
        self.revoke_btn = self.button(row, "全部撤销", self.revoke, "danger")
        self.revoke_btn.pack(side="right")
        self.hint = self.label(page, "", 12, MUTED, wrap=550)
        self.hint.pack(anchor="w", pady=(p(8), 0))
        self.divider(page)
        row = self.frame(page)
        row.pack(fill="x")
        self.label(row, "最近操作", 14, bold=True).pack(side="left")
        self.count = self.label(row, "", 12, MUTED)
        self.count.pack(side="right")
        self.disconnect_btn = self.button(page, "断开并停止共享", self.disconnect, "quiet")
        self.disconnect_btn.pack(side="bottom", fill="x", pady=(p(7), 0))
        panel = self.frame(page)
        panel.pack(fill="both", expand=True, pady=(p(4), 0))
        self.history = tk.Listbox(
            panel,
            font=self.font(12),
            fg=MUTED,
            bg=CARD,
            relief="flat",
            bd=0,
            highlightthickness=0,
            exportselection=False,
            height=4,
        )
        self.history.pack(fill="both", expand=True)
        self.reports = ReportView(self, row, panel, self.history)

    def message(self, text, color=MUTED):
        self.msg.configure(text=text, fg=color)

    def badge(self, text, color=MUTED, bg="#e4eae7"):
        self.status.configure(text="  " + text + "  ", fg=color, bg=bg)

    def erase(self):
        try:
            forget()
            self.loaded_saved = False
            self.tid.set("")
            self.key.set("")
            self.save.set(False)
            self.message("已清除此电脑保存的连接。平台上的密钥仍有效。", GREEN)
        except OSError:
            self.message("无法清除保存的连接，请检查当前用户的文件权限。", RED)

    def open_session(self, event):
        # Route through the button so a disabled or hidden setup cannot start a connection.
        if self.setup.winfo_manager():
            self.session_btn.invoke()
        return "break"

    def lock_setup(self, locked):
        self.session_btn.configure(state="disabled" if locked else "normal")
        for item in (self.id_entry, self.key_entry, self.checkbox, self.forget_button, self.offline):
            item.configure(state="disabled" if locked else "normal")
        self.start_btn.configure(
            text="取消连接" if locked else "连接并等待 ChatGPT  ·  逐次确认",
            command=self.disconnect if locked else self.connect,
            state="normal",
        )

    def connect(self):
        if self.connection or self.checking:
            return
        if self.session.opened and self.session.start.cget("state") == "disabled":
            return
        tid, key = self.tid.get().strip(), self.key.get().strip()
        try:
            validate_login(tid, key)
        except TunnelError as err:
            if self.session.opened:
                self.session.cancel()
            self.message(str(err), RED)
            return
        self.group += 1
        group = self.group
        self.connection = Connection(lambda *ev: self.events.put((group, *ev)))
        try:
            self.session.prepare(self.connection.server.gate)
        except Denied as error:
            self.on_ended(str(error))
            return
        self.lock_setup(True)
        self.badge("连接中", AMBER, "#fff1dc")
        self.message("正在检查本机服务和隧道…")
        try:
            self.connection.start(tid, key)
        except (TunnelError, OSError, RuntimeError):
            self.connection.stop()
            self.on_ended("启动失败，本次清单已清空。请检查连接后重试。")

    def on_connected(self):
        if not self.connection or self.connection.stop_event.is_set() or not self.connection.connected.is_set():
            return
        try:
            if self.save.get():
                remember(self.tid.get().strip(), self.key.get().strip())
                self.loaded_saved = True
            elif self.loaded_saved:
                forget()
                self.loaded_saved = False
        except (OSError, ValueError, TypeError, pywintypes.error, TunnelError):
            messagebox.showwarning(
                "保存失败",
                "连接成功，但无法更新本机保存的配置。断开后请检查是否需要清除。",
                parent=self.root,
            )
        self.grant_mode = None
        self.retry_reason = ""
        self.access_paused = self.reauthorize = False
        self.badge("隧道就绪", GREEN, LIGHT)
        self.setup.pack_forget()
        self.live.pack(fill="both", expand=True, padx=self.px(25), pady=self.px(22))
        self.history.delete(0, "end")
        self.disconnect_btn.configure(state="normal", text="断开并停止共享")
        self.hint.configure(text="默认只读 60 分钟。预授权只匹配一次完整路径，5 分钟未使用即取消。")
        self.log("隧道就绪", "等待网页端调用")
        self.refresh()

    def disconnect(self):
        self._close_manager()
        self.reports.reset()
        self.session.reports.reset()
        if self.connection:
            self.connection.stop()
            if self.session.opened:
                self.session.refresh()
                self.history.delete(0, "end")
            self.dismiss()
            self.badge("断开中")
            self.start_btn.configure(state="disabled")
            self.disconnect_btn.configure(state="disabled", text="正在停止…")

    def on_ended(self, err):
        self.reports.reset()
        if self.session.opened:
            self.session.reset()
        self._close_manager()
        self.grant_mode = None
        self.dismiss()
        self.connection = None
        self.history.delete(0, "end")
        self.live.pack_forget()
        self.setup.pack(fill="both", expand=True, padx=self.px(25), pady=self.px(22))
        self.lock_setup(False)
        self.badge("未连接")
        self.message(err or "连接已断开，文件夹授权已清空。", RED if err else MUTED)

    def log(self, action, detail=""):
        if self.session.opened:
            self.session.event(action)
            return
        # Paths belong only to revocable gate records, never the fallback event list.
        if action not in {"未完成", "批读未完成", "本机错误", "自动重试", "隧道已恢复",
                          "隧道就绪", "固定地址就绪", "已复制隧道 ID", "已复制 MCP 地址"}:
            detail = ""
        text = f"{time.strftime('%H:%M:%S')}    {action}    {detail}"
        self.history.insert(0, text[:160])
        self.history.delete(50, "end")

    def choose(self):
        if self.session.opened:
            return
        conn = self.connection
        if not conn or not conn.connected.is_set():
            return
        path = filedialog.askdirectory(
            title="选择允许 ChatGPT 只读的文件夹", mustexist=True, parent=self.root
        )
        if not path or self.connection is not conn:
            return
        keep = self._keep_choice(conn.server.gate)
        if keep is None:
            return
        effect = "保留其他已授权目录" if keep else "撤销已有授权"
        if not messagebox.askokcancel(
            "预先授权一次",
            f"即将{effect}，允许专用隧道中首个匹配以下完整路径的请求直接访问。\n\n{os.path.normpath(path)}\n\n"
            "请确保只有你能使用这条隧道。5 分钟内有效，匹配后可读取此目录及子目录 60 分钟。返回的内容将进入 ChatGPT。",
            parent=self.root,
            default="cancel",
        ):
            return
        if self.connection is not conn or not conn.connected.is_set():
            return
        try:
            conn.server.gate.minutes = 60
            conn.server.gate.preauthorize(path, keep_existing=keep)
            self.refresh()
            self.hint.configure(text="预授权已生效。点击「复制提问示例」把完整路径带入聊天。")
        except Denied as err:
            messagebox.showerror("无法预授权", str(err), parent=self.root)

    def copy_tunnel_id(self):
        if self.connection and self.connection.connected.is_set():
            self.root.clipboard_clear()
            self.root.clipboard_append(self.tid.get().strip())
            self.log("已复制隧道 ID", "请在网页插件的 Tunnel 一栏使用")

    def copy(self):
        if not self.connection:
            return
        active, _, pre, _ = self.connection.server.gate.state()
        if not active and not pre:
            return
        phrase = f"请用本地文件夹插件打开「{pre.path}」，" if pre else "请在刚才已授权的文件夹中，"
        phrase += "先列出目录，再按需阅读相关文件，概括主要内容并引用相对路径。"
        self.root.clipboard_clear()
        self.root.clipboard_append(phrase)
        self.hint.configure(text="提问示例已复制。在网页聊天中输入 @ 选中插件，再粘贴并发送。")

    def _keep_choice(self, gate):
        if not gate.grants():
            return False
        return messagebox.askyesnocancel(
            "同时保留已授权的目录？",
            "选择「是」会保留其他目录的授权和原有效期。\n"
            "选择「否」会在下一步确认后替换全部授权。选择「取消」则不更改。\n\n"
            "同时共享最多 8 个目录，不可互为上下级。同一来源再次授权同一目录会换发标识。",
            parent=self.root,
            default="cancel",
        )

    def _close_progress(self):
        if self.progress_window is not None:
            self.progress_window.destroy()
        self.progress_window = self.progress_text = self.progress_grant = None
        self.progress_snapshot = None

    def _show_progress(self, grant):
        self._close_progress()
        self.progress_grant = grant
        popup, pane = self.window("阅读记录", 680, 460)
        self.progress_window = popup
        popup.protocol("WM_DELETE_WINDOW", self._close_progress)
        popup.bind("<Escape>", lambda _: self._close_progress())
        self.label(pane, "本次授权 · 最近 100 个文件", 17, bold=True).pack(anchor="w")
        self.label(
            pane, "只统计已交给本机传输层的范围，无法确认网页是否收到。授权结束时自动清空。",
            12, MUTED, wrap=600,
        ).pack(anchor="w", pady=self.px(8))
        field = tk.Entry(pane, font=self.font(13), relief="flat", readonlybackground=FAINT, fg=INK)
        field.insert(0, grant.root.path)
        field.configure(state="readonly")
        field.pack(fill="x", ipady=self.px(5), pady=(0, self.px(8)))
        bar = tk.Scrollbar(pane)
        bar.pack(side="right", fill="y")
        self.progress_text = tk.Text(
            pane, font=self.font(14), wrap="char", relief="flat", bd=0,
            fg=INK, bg=CARD, yscrollcommand=bar.set, state="disabled",
        )
        self.progress_text.pack(fill="both", expand=True)
        bar.configure(command=self.progress_text.yview)
        self._refresh_progress()

    def _refresh_progress(self):
        if self.progress_window is None:
            return
        gate, grant = self.connection.server.gate, self.progress_grant
        try:
            with gate.lock:
                gate.check(grant)
                rows = tuple(
                    (path, item["summary"])
                    for path, item in islice(reversed(grant.progress.items()), 100)
                    if isinstance(path, str) and isinstance(item, dict)
                    and isinstance(item.get("summary"), str)
                )
        except Denied:
            self._close_progress()
            return
        if rows == self.progress_snapshot:
            return
        self.progress_snapshot = rows
        body = "\n\n".join(f"{path}\n{summary}" for path, summary in rows)
        self.progress_text.configure(state="normal")
        self.progress_text.delete("1.0", "end")
        self.progress_text.insert("1.0", body or "暂无阅读记录。")
        self.progress_text.configure(state="disabled")

    def _close_manager(self):
        self._close_progress()
        if self.manager is not None:
            self.manager.destroy()
            self.manager = None
            self.manage_rows = []

    def manage(self):
        conn = self.connection
        if not conn or not conn.connected.is_set():
            return
        if self.manager is not None:
            self.manager.lift()
            return
        self.manager, pane = self.window("管理本机只读授权", 694, 195)
        self.manager.protocol("WM_DELETE_WINDOW", self._close_manager)
        self.manager.bind("<Escape>", lambda _: self._close_manager())
        self.label(pane, "共享范围与剩余时间", 17, bold=True).pack(anchor="w")
        self.label(
            pane, "路径可选中和横向滚动。单独撤销也会取消同一目录的申请或预授权。",
            12, MUTED, wrap=625,
        ).pack(anchor="w", pady=(self.px(5), self.px(9)))
        self.manage_body = self.frame(pane)
        self.manage_body.pack(fill="both", expand=True)
        self.refresh()

    def _refresh_manager(self, grants, pre, until):
        self.manage_btn.configure(state="normal" if grants or pre else "disabled")
        if self.manager is None:
            return
        if not grants and not pre:
            self._close_manager()
            return
        items = (*grants, pre) if pre else grants
        self._refresh_progress()
        if len(items) != len(self.manage_rows) or any(
            a is not b[0] for a, b in zip(items, self.manage_rows)
        ):
            for widget in self.manage_body.winfo_children():
                widget.destroy()
            self.manage_rows = []
            p = self.px
            conn = self.connection

            def remove(item):
                if self.connection is not conn:
                    return
                if item is pre:
                    conn.server.gate.cancel_preauthorization(item)
                else:
                    conn.server.gate.revoke_one(item.key)
                self.refresh()

            for item in items:
                row = self.frame(self.manage_body)
                row.pack(fill="x", pady=p(3))
                path = item.path if item is pre else item.root.path
                kind = "预授权" if item is pre else "Chat" if getattr(item, "chat", False) else "只读"
                name = self.label(row, kind, 13, bold=True)
                name.configure(width=7)
                name.pack(side="left")
                btn = self.button(
                    row, "取消" if item is pre else "撤销",
                    lambda g=item: remove(g), "danger", 12,
                )
                btn.pack(side="right")
                history = None
                if item is not pre:
                    history = self.link(row, "阅读记录", lambda g=item: self._show_progress(g))
                    history.pack(side="right", padx=p(9))
                timer = self.label(row, "", 13, MUTED)
                timer.configure(width=11)
                timer.pack(side="right")
                field = tk.Entry(row, font=self.font(13), relief="flat", readonlybackground=FAINT, fg=INK)
                field.insert(0, path)
                field.configure(state="readonly")
                field.pack(side="left", fill="x", expand=True, ipady=p(5))
                self.manage_rows.append((item, btn, timer, history))
            self.manager.geometry(f"{p(694)}x{p(145 + 48 * len(items))}")
        for item, _, timer, _ in self.manage_rows:
            timer.configure(text=countdown(until if item is pre else item.until))

    def revoke(self):
        if self.connection:
            self.connection.server.gate.revoke()
            self.dismiss()
            self.refresh()
            self.hint.configure(text="已停止后续访问。已发送到聊天的内容不会从对话中删除。")

    def refresh(self):
        if self.session.opened:
            self.session.refresh()
            return
        if not self.connection or not self.connection.connected.is_set():
            self._close_manager()
            self.reports.reset()
            return
        s = self.connection.server
        active, ticket, pre, until = s.gate.state()
        grants = s.gate.grants()
        self._refresh_manager(grants, pre, until)
        self.reports.refresh()
        mode = "pending" if ticket else "pre" if pre else "active" if active else "idle"
        current = (
            mode, ticket.request_id if ticket else None, pre, until, grants,
            self.retry_reason, self.access_paused,
        )
        if current != self.grant_mode:
            self.grant_mode = current
            if mode != "idle":
                self.reauthorize = False
            tip = {
                "pending": "请核对请求窗口的完整路径和时长。未发起的请求请选择拒绝。",
                "active": "可在原对话中继续追问。到期或撤销后停止读取，已发送的内容仍在对话里。",
                "pre": "5 分钟内用同一路径提问。首次匹配后只读 1 小时。",
                "idle": "默认只读 1 小时。预授权只匹配一次完整路径，5 分钟内有效。",
            }
            if self.access_paused:
                self.hint.configure(text="90 秒未确认连接，授权已清空。恢复后请重新申请目录。", fg=AMBER)
            elif self.retry_reason:
                self.hint.configure(
                    text=f"{explain_retry(self.retry_reason)}，正在自动重试。90 秒未确认连接将清空授权。",
                    fg=AMBER,
                )
            elif self.reauthorize:
                self.hint.configure(text="连接已恢复。旧授权已清空，请在原对话重新申请目录。", fg=GREEN)
            else:
                self.hint.configure(text=tip[mode], fg=MUTED)
        if ticket and ticket.request_id != self.request_id:
            self.prompt(ticket)
        if not ticket and self.dialog:
            self.dismiss()
        if self.dialog and ticket:
            self.request_time.configure(text="剩余 " + countdown(ticket.until))
        self.count.configure(text=f"收到 {s.calls} 次工具请求  ·  仅本机显示")
        self.choose_btn.configure(state="disabled" if self.retry_reason or self.access_paused else "normal")
        self.revoke_btn.configure(state="normal" if (active or ticket or pre) else "disabled")
        self.copy_btn.configure(
            state="normal" if (active or pre) and not ticket and not self.retry_reason else "disabled"
        )
        if active or pre:
            path = pre.path if pre else active.root.path
            self.location.configure(text=path if len(path) < 66 else path[:12] + "…" + path[-50:])
            if pre:
                title = f"已共享 {len(grants)} 个 · 等待匹配" if grants else "等待匹配此路径"
            elif len(grants) > 1:
                title = f"正在只读共享 {len(grants)} 个目录"
            else:
                title = "正在只读共享"
            self.share_heading.configure(text=title, fg=GREEN)
            prefix = "下列目录剩余 " if len(grants) > 1 or (pre and active) else "剩余 "
            self.timer.configure(text=prefix + countdown(until if pre else active.until))
        else:
            self.location.configure(
                text="请保持程序打开，等右上角显示「隧道就绪」。"
                if self.retry_reason or self.access_paused
                else "在聊天里给出完整路径，收到请求后在此电脑上确认。"
            )
            self.share_heading.configure(text="当前未共享文件夹", fg=INK)
            self.timer.configure(text="")

    def window(self, title, width, height, alert=False):
        p = self.px
        w = tk.Toplevel(self.root, bg=CARD)
        w.title(title)
        if os.path.isfile(self.icon):
            w.iconbitmap(self.icon)
        work = _work_area(self.root)
        if (self.root.winfo_ismapped() and
                work[0] <= self.root.winfo_rootx() < work[2] and
                work[1] <= self.root.winfo_rooty() < work[3]):
            w.geometry(_geometry(work, p(width), p(height)))
        else:
            w.geometry(f"{p(width)}x{p(height)}")
        w.minsize(p(width), p(height))
        if alert:
            self.root.deiconify()
            w.attributes("-topmost", True)
            self.root.after(1800, lambda: w.attributes("-topmost", False) if w.winfo_exists() else None)
        else:
            w.transient(self.root)
        content = self.frame(w)
        content.pack(fill="both", expand=True, padx=p(25), pady=p(22))
        return w, content

    def prompt(self, ticket):
        self.dismiss()
        self.request_id = ticket.request_id
        self.minutes.set(60)
        self.keep_existing.set(False)
        w, pane = self.window("LocalFolderBridge  ·  核对请求  ·  " + ticket.tag, 590, 443, True)
        self.dialog = w
        p = self.px
        row = self.frame(pane)
        row.pack(fill="x")
        self.label(row, "允许 ChatGPT 读取这个文件夹？", 19, bold=True).pack(side="left")
        self.request_time = self.label(row, "", 13, AMBER)
        self.request_time.pack(side="right")
        self.label(pane, "请核对你刚才发送的完整路径。提示码  " + ticket.tag, 14, MUTED, wrap=505).pack(
            anchor="w", pady=p(10)
        )
        box = self.frame(pane, FAINT, True)
        box.pack(fill="x")
        bar = tk.Scrollbar(box)
        field = tk.Text(
            box,
            font=self.font(15, True),
            fg=INK,
            bg=FAINT,
            wrap="char",
            relief="flat",
            bd=0,
            width=1,
            padx=p(10),
            pady=p(8),
            height=4,
            yscrollcommand=bar.set,
        )
        bar.configure(command=field.yview)
        if len(ticket.path) > 85:
            bar.pack(side="right", fill="y")
        field.pack(fill="x", expand=True)
        field.insert("1.0", ticket.path)
        field.configure(state="disabled")
        self.label(
            pane,
            "允许后，模型可自行列出和读取该目录及其子目录，返回的内容会发送给 ChatGPT。默认替换全部已有授权。请拒绝陌生请求。",
            14,
            INK,
            wrap=508,
        ).pack(anchor="w", pady=(p(13), p(8)))
        duration = self.frame(pane)
        duration.pack(fill="x")
        self.label(duration, "只读时长", 13, MUTED).pack(side="left")
        for mins, txt in ((15, "15 分钟"), (60, "1 小时"), (240, "4 小时")):
            tk.Radiobutton(
                duration,
                text=txt,
                variable=self.minutes,
                value=mins,
                font=self.font(13),
                fg=INK,
                bg=CARD,
                activebackground=CARD,
                bd=0,
                selectcolor=CARD,
            ).pack(side="left", padx=p(6))
        self.keep_box = tk.Checkbutton(
            pane, text="保留其他已授权目录（最多 8 个，不能互为上下级）",
            variable=self.keep_existing, font=self.font(13), fg=INK,
            bg=CARD, activebackground=CARD, selectcolor=CARD, bd=0,
        )
        if self.connection.server.gate.grants():
            self.keep_box.pack(anchor="w", pady=p(8))
        buttons = self.frame(pane)
        buttons.pack(side="bottom", fill="x")

        def deny(*_):
            self.decide(ticket.request_id, False)

        self.button(buttons, "拒绝", deny, "quiet").pack(side="left")
        confirm = self.button(buttons, "允许只读访问", lambda: self.decide(ticket.request_id, True))
        confirm.pack(side="right")
        confirm.configure(state="disabled")
        self.root.after(700, lambda: confirm.configure(state="normal") if w.winfo_exists() else None)
        w.protocol("WM_DELETE_WINDOW", deny)
        w.bind("<Escape>", deny)
        w.lift()
        w.bell()

    def decide(self, request_id, allow):
        if self.connection and self.request_id == request_id:
            try:
                self.connection.server.gate.minutes = self.minutes.get()
                self.connection.server.gate.decide(
                    request_id, allow, keep_existing=self.keep_existing.get()
                )
            except Denied as err:
                messagebox.showerror("无法打开该路径", str(err), parent=self.root)
            self.dismiss()
            self.refresh()

    def dismiss(self):
        if self.dialog:
            self.dialog.destroy()
        self.dialog = None
        self.request_id = ""

    def show_history(self):
        _, pane = self.window("LocalFolderBridge  ·  连接记录", 656, 450)
        p = self.px
        self.label(pane, "最近的连接记录", 19, bold=True).pack(anchor="w")
        self.label(
            pane, "仅保留本机最近 100 条状态变化。最新在上，不含密钥、目录或文件内容。",
            13, MUTED, wrap=565,
        ).pack(anchor="w", pady=(p(6), p(12)))
        body = self.frame(pane)
        body.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(body)
        scroll.pack(side="right", fill="y")
        items = tk.Text(
            body, font=self.font(13), bg=FAINT, fg=INK, wrap="char", padx=p(10),
            pady=p(8), relief="flat", height=1, width=1, spacing3=p(5), yscrollcommand=scroll.set,
        )
        scroll.configure(command=items.yview)
        items.pack(fill="both", expand=True)
        row = self.frame(pane)
        row.pack(fill="x", pady=(p(10), 0))
        note = self.label(row, "", 12, AMBER)
        note.pack(side="left")

        def update():
            items.configure(state="normal")
            items.delete("1.0", "end")
            items.insert("1.0", "\n".join(self.journal.lines()) or "尚无记录。")
            items.configure(state="disabled")
            note.configure(text="部分记录无法保存，目前仅在本窗口可见。" if self.journal.unavailable else "")

        self.button(row, "刷新", update, "quiet").pack(side="right")
        update()

    def show_guide(self):
        _window, pane = self.window("LocalFolderBridge  ·  使用说明", 624, 581)
        self.label(pane, "从电脑连到网页聊天", 21, bold=True).pack(anchor="w")
        p = self.px
        for title, detail, link, url in (
            (
                "1   创建个人专用隧道",
                "在 OpenAI Platform 选择正确组织，创建新隧道并关联你的 ChatGPT 工作区。创建需要 Tunnels Read + Manage。",
                "前往平台",
                TUNNELS,
            ),
            (
                "2   连接本机程序",
                "创建有 Tunnels Read + Use 的运行密钥，把它和隧道 ID 填在本机。点击连接，保持窗口运行。",
                "管理密钥",
                KEYS,
            ),
            (
                "3   在网页添加插件",
                "打开插件页，点 + 并添加自定义 MCP 服务器。名称可用「本地文件夹」，连接选 Tunnel，选同一条隧道。仅限个人专用隧道，认证选 No authentication。阅读提示，创建并安装。",
                "添加插件",
                PLUGINS,
            ),
            (
                "4   聊天时指定路径",
                "输入 @ 选中插件，发送目录和任务。逐次确认在电脑授权。若已核实整条隧道为个人专用，也可在连接前选择持续只读。路径和结果会进入 ChatGPT。",
                "官方说明",
                GUIDE,
            ),
        ):
            row = self.frame(pane)
            row.pack(fill="x", pady=(p(17), p(5)))
            self.label(row, title, 15, bold=True).pack(side="left")
            self.link(row, link + " ↗", lambda url=url: webbrowser.open(url)).pack(side="right")
            self.label(pane, detail, 14, MUTED, wrap=538).pack(anchor="w")
        self.label(
            pane,
            "未看到入口时请检查账号和工作区权限。不要公开此插件，或与他人共用隧道。",
            13,
            AMBER,
            wrap=528,
        ).pack(side="bottom", anchor="w", pady=p(5))

    def offline_check(self):
        if self.session.opened:
            return
        if self.checking or self.connection:
            return
        self.checking = True
        self.session_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.offline.configure(state="disabled")
        w, pane = self.window("离线自检", 548, 416)
        self.check_window = w
        w.protocol("WM_DELETE_WINDOW", lambda: None)
        self.check_title = self.label(pane, "正在验证本机服务…", 20, bold=True)
        self.check_title.pack(anchor="w")
        self.label(
            pane, "使用临时样例和官方模拟隧道。无需密钥，不连接真实账号。", 13, MUTED, wrap=456
        ).pack(anchor="w", pady=self.px(10))
        self.check_rows = self.frame(pane)
        self.check_rows.pack(fill="x")
        self.done_button = self.button(pane, "完成", w.destroy, "quiet")
        self.done_button.pack(side="bottom", fill="x")
        self.done_button.configure(state="disabled")

        def check():
            try:
                run_check(lambda line: self.events.put((0, "_progress", line)))
                self.events.put((0, "_checked", ""))
            except Exception as exc:  # noqa: BLE001 - keep worker failures out of the UI event loop
                detail = str(exc) if isinstance(exc, (RuntimeError, TunnelError)) else type(exc).__name__
                self.events.put((0, "_checked", detail))

        threading.Thread(target=check, daemon=True).start()

    def event(self, group, kind, text=""):
        if group and (group != self.group or not self.connection):
            return
        self.journal.record(kind, text)
        if kind == "_progress":
            self.label(self.check_rows, "✓   " + text, 14, GREEN).pack(anchor="w", pady=self.px(4))
        elif kind == "_checked":
            self.checking = False
            self.start_btn.configure(state="normal")
            self.session_btn.configure(state="normal")
            self.offline.configure(state="normal")
            self.done_button.configure(state="normal")
            self.check_window.protocol("WM_DELETE_WINDOW", self.check_window.destroy)
            if text:
                self.check_title.configure(text="自检未通过", fg=RED)
                self.label(self.check_rows, text, 13, RED, wrap=446).pack(anchor="w")
                self.message("自检未通过，请查看自检窗口。", RED)
            else:
                self.check_title.configure(text="本机自检通过", fg=GREEN)
                self.message("本机自检通过。连接账号后，仍需在网页安装插件。", GREEN)
        elif kind == "_phase":
            self.message(text + "…")
        elif kind == "_connected":
            self.on_connected()
        elif kind in ("_recovering", "_access_paused", "_recovered"):
            if self.connection and self.connection.connected.is_set():
                if kind == "_recovering":
                    self.retry_reason = text
                    self.badge("正在恢复", AMBER, "#fff1dc")
                    self.log("自动重试", explain_retry(text))
                elif kind == "_access_paused":
                    self.access_paused = self.reauthorize = True
                    self.badge("正在恢复", AMBER, "#fff1dc")
                    self.log("90 秒未确认连接", "已清空目录授权")
                else:
                    self.retry_reason = ""
                    self.access_paused = False
                    self.badge("隧道就绪", GREEN, LIGHT)
                    self.log("隧道已恢复", "请重新申请目录" if self.reauthorize else "原授权时限不变")
        elif kind == "_ended":
            self.on_ended(text)
        else:
            if kind == "未完成":
                text = {
                    "preauthorization_mismatch": "预授权路径不一致，请点「复制提问示例」",
                    "approval_pending": "已有申请等待本机确认",
                    "reconnecting": "隧道恢复后请重新申请目录",
                }.get(text, text)
            self.log(kind, text)

    def tick(self):
        for _ in range(80):
            try:
                self.event(*self.events.get_nowait())
            except queue.Empty:
                break
        if self.quitting and not self.checking and not self.connection:
            self.root.destroy()
            return
        self.refresh()
        self.root.after(180, self.tick)

    def shutdown(self):
        if self.quitting:
            return
        self.quitting = True
        self.disconnect()
        self.root.withdraw()
        if not self.connection and not self.checking:
            self.root.destroy()
