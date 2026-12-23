"""Interactive Windows desktop for ngrok login, Google pairing and local read permissions."""

from __future__ import annotations

import math
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from itertools import islice
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import pywintypes
import win32api
import chat_packets
import excerpts
from chat_bridge import ChatServer
from chat_view import ChatView
from connection import BASE_DIR, Connection
from external_agent import DOWNLOAD as AGENT_DOWNLOAD
from endpoint import VERSION
from filesystem import Denied
from report_view import ReportView
from selfcheck import run_check
from session_view import SessionView
from vault import BINDING, LOGIN, SetupError, check_token, forget, recall, remember

BG, CARD, INK = "#f3f5fa", "#ffffff", "#182445"
FAINT, MUTED, EDGE = "#eef2fb", "#506081", "#d8dfed"
ACCENT, DARK, LIGHT = "#344db7", "#233994", "#e2eaff"
RED, PALE, AMBER = "#9b342c", "#fae8e5", "#894c10"
KEYS = "https://dashboard.ngrok.com/get-started/your-authtoken"
PLUGINS = "https://gemini.google.com/apps"
CHAT = "https://gemini.google.com/app"
DEV = "https://gemini.google.com/devmode"
GUIDE = "https://support.google.com/gemini/answer/17209137?hl=en"
DOMAINS = "https://ngrok.com/docs/universal-gateway/domains"
EXTENSION_GUIDE = "https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked"


def open_link(url):
    """Only called by a click on a fixed, bundled link. No automation or profile access."""
    if url not in (KEYS, PLUGINS, CHAT, DEV, GUIDE, DOMAINS, EXTENSION_GUIDE, AGENT_DOWNLOAD):
        return
    for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(folder):
            exe = Path(os.environ[folder]) / "Google/Chrome/Application/chrome.exe"
            if exe.is_file():
                try:
                    subprocess.Popen([str(exe), url], close_fds=True)
                    return
                except OSError:
                    continue
    webbrowser.open(url)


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
    def __init__(self, root, *, load_config=True):
        self.pair_state = None
        self.grant_mode = None
        self.excerpt_window = None
        self.chrome = None
        self.switching = False
        self.pin = tk.StringVar()
        self.loaded_saved = False
        self.root = root
        self.events = queue.Queue()
        self.connection = None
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
        self.key = tk.StringVar()
        work = _work_area(root)
        width, height = work[2] - work[0], work[3] - work[1]
        self.scale = max(
            0.78,
            min(
                root.winfo_fpixels("1i") / 96,
                (height - 78) / 710,
                (width - 40) / 724,
                2.5,
            ),
        )
        self.icon = str(BASE_DIR / "assets" / "folder.ico")
        p = self.px
        if os.path.isfile(self.icon):
            root.iconbitmap(self.icon)
        root.title(f"LocalFolderBridge  ·  Paired {VERSION}  ·  Preview")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.shutdown)
        root.minsize(p(672), p(678))
        root.geometry(_geometry(work, p(712), p(700)))
        header = self.frame(root, BG)
        header.pack(fill="x", padx=p(30), pady=(p(23), p(19)))
        self.draw_logo(header)
        titles = self.frame(header, BG)
        titles.pack(side="left", padx=p(14))
        self.label(titles, "LocalFolderBridge", 24, bold=True).pack(anchor="w")
        self.label(titles, "Paired  ·  适用于 Gemini 网页版", 12, MUTED).pack(anchor="w")
        self.status = self.label(header, "  未连接  ", 13, MUTED, bg="#e5eaf3", bold=True)
        self.status.pack(side="right", ipadx=p(5), ipady=p(6))
        footer = self.frame(root, BG)
        footer.pack(side="bottom", fill="x", padx=p(30), pady=(p(10), p(16)))
        self.offline = self.link(footer, "离线自检", self.offline_check)
        self.offline.pack(side="left")
        self.link(footer, "使用说明", self.show_guide).pack(side="left", padx=p(20))
        self.excerpt_button = self.link(footer, "本机摘录", self.show_excerpts)
        self.excerpt_button.pack(side="left")
        self.chrome_button = self.link(footer, "侧栏直连", self.show_chrome)
        self.chrome_button.pack(side="left", padx=p(20))
        self.label(footer, f"Paired 测试版   /   v{VERSION}", 12, MUTED).pack(side="right")
        self.page = self.frame(root, CARD, border=True)
        self.page.pack(fill="both", expand=True, padx=p(28))
        self.setup = self.frame(self.page, CARD)
        self.live = self.frame(self.page, CARD)
        self.setup.pack(fill="both", expand=True, padx=p(25), pady=p(22))
        self.session = SessionView(self, gemini=True)
        self.setup_view()
        self.live_view()
        if load_config:
            try:
                key = recall()
                if key:
                    self.loaded_saved = True
                    self.key.set(key)
                    self.save.set(True)
                    self.message("已读取保存的 ngrok 令牌。已配对时，点「本次连接持续只读」选择目录。", ACCENT)
            except (OSError, ValueError, TypeError, pywintypes.error, SetupError):
                self.message("无法解密已保存的令牌，请清除并重新填写。", AMBER)
        root.after_idle(self.session_btn.focus_set if self.loaded_saved else self.key_entry.focus_set)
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
            "primary": (ACCENT, DARK, "white"),
            "quiet": (FAINT, "#dee6fa", INK),
            "danger": (PALE, "#f9d9d3", RED),
            "link": (parent["bg"], parent["bg"], ACCENT),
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
            disabledforeground="#8793ab",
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

        poly([3, 7, 19, 7, 24, 12, 46, 12, 46, 40, 3, 40], "#99b1f5")
        poly([3, 17, 46, 17, 46, 40, 3, 40], ACCENT)
        poly([25, 19, 28, 26, 35, 29, 28, 32, 25, 39, 22, 32, 15, 29, 22, 26], "white")

    def divider(self, parent):
        tk.Frame(parent, height=1, bg=EDGE).pack(fill="x", pady=self.px(15))

    def input(self, parent, title, url, action, var, password=False):
        p = self.px
        top = self.frame(parent)
        top.pack(fill="x", pady=(p(13), p(5)))
        self.label(top, title, 14, bold=True).pack(side="left")
        self.link(top, action + " ↗", lambda: open_link(url)).pack(side="right")
        border = self.frame(parent, "#fafbff", True)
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
            insertbackground=ACCENT,
            exportselection=False,
        )
        e.pack(fill="x", ipady=p(7), padx=p(10))
        e.bind("<FocusIn>", lambda event: border.configure(highlightbackground=ACCENT))
        e.bind("<FocusOut>", lambda event: border.configure(highlightbackground=EDGE))
        if password:
            for ev in ("<<Copy>>", "<<Cut>>"):
                e.bind(ev, lambda event: "break")
        return e

    def setup_view(self):
        page, p = self.setup, self.px
        header = self.frame(page)
        header.pack(fill="x")
        self.label(header, "原生应用  ·  ngrok", 20, bold=True).pack(side="left")
        self.button(header, "侧栏直连  →", self.show_chrome, "quiet", 13).pack(side="right")
        self.label(
            page,
            "首次使用先下载 ngrok，把 ngrok.exe 放在本程序旁。填好令牌后，点「逐次确认」配对。",
            14,
            MUTED,
            wrap=560,
        ).pack(anchor="w", pady=(p(9), p(7)))
        self.link(header, "下载 ngrok ↗", lambda: open_link(AGENT_DOWNLOAD)).pack(
            side="right", padx=p(12)
        )
        self.key_entry = self.input(page, "ngrok Authtoken", KEYS, "获取 Authtoken", self.key, True)
        self.label(
            page, "只粘贴令牌本身。不要填入命令、OpenAI 密钥或 Google 密码。", 13, MUTED, wrap=565
        ).pack(anchor="w", pady=(p(7), 0))
        prefs = self.frame(page)
        prefs.pack(fill="x", pady=(p(9), p(10)))
        self.checkbox = tk.Checkbutton(
            prefs,
            text="用 Windows 加密并记住令牌",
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
        self.forget_button = self.link(prefs, "清除令牌和配对", self.erase)
        self.forget_button.pack(side="right")
        modes = self.frame(page)
        modes.pack(fill="x")
        self.session_btn = self.button(modes, "本次连接持续只读…", self.session.open)
        self.session_btn.pack(side="left", fill="x", expand=True)
        self.start_btn = self.button(modes, "连接 ngrok  ·  逐次确认", self.connect, "quiet")
        self.start_btn.pack(side="right", padx=(p(8), 0))
        for widget in (self.key_entry, self.session_btn):
            widget.bind("<Return>", self.open_session)
            widget.bind("<KP_Enter>", self.open_session)
        self.msg = self.label(page, "", 13, MUTED, wrap=550)
        self.msg.pack(anchor="w", pady=(p(8), p(8)))
        self.message("不需要 Gemini API Key。只想提取文字时，直接点左下方「本机摘录」。")
        intro = self.frame(page, FAINT)
        intro.pack(fill="x", side="bottom")
        self.label(intro, "在普通 Chat 中使用原生 Local Folders", 14, bold=True).pack(
            anchor="w", padx=p(15), pady=(p(10), p(3))
        )
        self.label(
            intro,
            "点左侧主按钮，选择本次共享的主目录并确认连接。普通 Chat 中用 @ 选择 Local Folders，路径和结果经 ngrok 发给 Google。",
            13,
            MUTED,
            wrap=522,
        ).pack(anchor="w", padx=p(15), pady=(0, p(11)))

    def live_view(self):
        page, p = self.live, self.px
        row = self.frame(page)
        row.pack(fill="x")
        self.pair_title = self.label(row, "连接到 Gemini", 18, bold=True)
        self.pair_title.pack(side="left")
        self.gemini_link = self.link(
            row, "连接设置 ↗",
            lambda: open_link(CHAT if self.pair_state == "paired" else PLUGINS),
        )
        self.gemini_link.pack(side="right")
        self.link(row, "复制 MCP 地址", self.copy_url).pack(side="right", padx=p(13))
        self.url_label = self.label(page, "", 13, ACCENT, wrap=560)
        self.url_label.pack(anchor="w", pady=(p(5), p(6)))
        self.pair_info = self.label(page, "", 13, MUTED, wrap=562)
        self.pair_info.pack(anchor="w")
        row = self.frame(page)
        row.pack(fill="x", pady=(p(9), 0))
        self.pin_box = self.frame(row)
        self.pin_box.pack(side="left")
        self.label(self.pin_box, "网页配对码", 13, INK, bold=True).pack(side="left")
        self.code_entry = tk.Entry(
            self.pin_box,
            width=11,
            font=self.font(17, True),
            relief="flat",
            bd=0,
            bg=FAINT,
            fg=INK,
            show="●",
            insertbackground=ACCENT,
            textvariable=self.pin,
            exportselection=False,
            justify="center",
        )
        self.code_entry.pack(side="left", ipady=p(6), padx=p(9))
        self.code_entry.bind("<Return>", lambda event: self.approve())
        for ev in ("<<Copy>>", "<<Cut>>"):
            self.code_entry.bind(ev, lambda event: "break")
        self.btn_pair = self.button(self.pin_box, "确认配对", self.approve, size=13)
        self.btn_pair.pack(side="left")
        self.control = self.link(row, "开放配对", self.manage_pair)
        self.control.pack(side="right")
        self.pair_timer = self.label(row, "", 12, MUTED)
        self.pair_timer.pack(side="right", padx=p(8))
        self.divider(page)
        row = self.frame(page)
        row.pack(fill="x")
        self.share_heading = self.label(row, "当前未共享文件夹", 17, bold=True)
        self.share_heading.pack(side="left")
        self.manage_btn = self.link(row, "管理授权", self.manage)
        self.manage_btn.pack(side="left", padx=p(12))
        self.timer = self.label(row, "", 14, ACCENT, bold=True)
        self.timer.pack(side="right")
        self.location = self.label(page, "", 13, MUTED, wrap=550)
        self.location.pack(anchor="w", pady=(p(5), p(9)))
        row = self.frame(page)
        row.pack(fill="x")
        self.choose_btn = self.button(row, "预先授权一次", self.choose)
        self.choose_btn.pack(side="left")
        self.chat_btn = self.button(row, "Chat 只读共享", lambda: self.choose(chat=True), "quiet")
        self.chat_btn.pack(side="left", padx=(p(8), 0))
        self.copy_btn = self.button(row, "复制英文模板", self.copy, "quiet")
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

    def badge(self, text, color=MUTED, bg="#e5eaf3"):
        self.status.configure(text="  " + text + "  ", fg=color, bg=bg)

    def erase(self):
        if (BINDING.exists() or LOGIN.exists()) and not messagebox.askokcancel(
            "清除连接",
            "清除这台电脑上的 ngrok 令牌和 Gemini 配对信息？下次需要重新连接。ngrok 账号内的令牌仍然有效。",
            parent=self.root,
            default="cancel",
        ):
            return
        try:
            forget()
            forget(BINDING)
            self.loaded_saved = False
            self.key.set("")
            self.save.set(False)
            self.message("已清除本机令牌和配对。可在 ngrok 控制台撤销令牌。", ACCENT)
        except OSError:
            self.message("未能完全清除。请检查 Windows 用户的文件权限。", RED)

    def open_session(self, event):
        # Route through the button so a disabled or hidden setup cannot start a connection.
        if self.setup.winfo_manager():
            self.session_btn.invoke()
        return "break"

    def lock_setup(self, locked):
        self.session_btn.configure(state="disabled" if locked else "normal")
        for item in (self.key_entry, self.checkbox, self.forget_button, self.offline):
            item.configure(state="disabled" if locked else "normal")
        self.start_btn.configure(
            text="取消连接" if locked else "连接 ngrok  ·  逐次确认",
            command=self.disconnect if locked else self.connect,
            state="normal",
        )

    def connect(self):
        if self.connection or self.checking or self.chrome or self.switching:
            return
        if self.session.opened and self.session.start.cget("state") == "disabled":
            return
        key = self.key.get().strip()
        try:
            check_token(key)
        except SetupError as err:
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
            self.connection.start(key)
        except (SetupError, OSError, RuntimeError):
            self.connection.stop()
            self.on_ended("启动失败，本次清单已清空。请检查连接后重试。")

    def on_connected(self):
        if not self.connection or self.connection.stop_event.is_set() or not self.connection.connected.is_set():
            return
        try:
            if self.save.get():
                remember(self.key.get().strip())
                self.loaded_saved = True
            elif self.loaded_saved:
                forget()
                self.loaded_saved = False
        except (OSError, ValueError, TypeError, pywintypes.error, SetupError):
            messagebox.showwarning(
                "保存失败",
                "连接成功，但无法更新本机保存的配置。断开后请检查是否需要清除。",
                parent=self.root,
            )
        self.pair_state = None
        self.grant_mode = None
        self.pin.set("")
        self.url_label.configure(text=self.connection.url)
        self.key.set("")
        self.badge("已连接", ACCENT, LIGHT)
        self.setup.pack_forget()
        self.live.pack(fill="both", expand=True, padx=self.px(25), pady=self.px(22))
        self.history.delete(0, "end")
        self.disconnect_btn.configure(state="normal", text="断开并停止共享")
        self.hint.configure(text="默认只读 60 分钟。预授权只匹配一次完整路径，5 分钟未使用即取消。")
        self.log(
            "固定地址就绪",
            "匿名访问已拦截" if self.connection.checked else "本机公网回测未完成，需在 Gemini 验证",
        )
        if not self.connection.checked:
            self.hint.configure(
                text="本机未能回访固定网址。请在 Gemini 添加插件，核实 Google 能否访问。", fg=AMBER
            )
        else:
            self.hint.configure(fg=MUTED)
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
        self.pin.set("")
        self.url_label.configure(text="")
        if self.loaded_saved:
            try:
                self.key.set(recall())
            except (OSError, ValueError, TypeError, pywintypes.error, SetupError):
                self.key.set("")
                self.loaded_saved = False
        self.setup.pack(fill="both", expand=True, padx=self.px(25), pady=self.px(22))
        self.lock_setup(False)
        self.badge("未连接")
        self.message(err or "连接已断开，文件夹授权已清空。", RED if err else MUTED)
        if self.switching:
            self.switching = False
            if not self.quitting:
                self.show_chrome()

    def log(self, action, detail=""):
        if self.session.opened:
            self.session.event(action, detail)
            return
        # Paths belong only to revocable gate records, never the fallback event list.
        if action not in {"未完成", "批读未完成", "本机错误", "自动重试", "隧道已恢复",
                          "隧道就绪", "固定地址就绪", "已复制隧道 ID", "已复制 MCP 地址"}:
            detail = ""
        text = f"{time.strftime('%H:%M:%S')}    {action}    {detail}"
        self.history.insert(0, text[:160])
        self.history.delete(50, "end")

    def choose(self, *, chat=False):
        if self.session.opened:
            return
        conn = self.connection
        if not conn or not conn.connected.is_set() or self.pair_state != "paired":
            return
        path = filedialog.askdirectory(
            title="选择允许 Gemini 只读的文件夹", mustexist=True, parent=self.root
        )
        if not path or self.connection is not conn:
            return
        keep = self._keep_choice(conn.server.gate)
        if keep is None:
            return
        effect = "保留其他已授权目录" if keep else "撤销已有授权"
        if chat:
            title = "Chat 只读共享  ·  15 分钟"
            message = (
                f"将{effect}，立即只读共享以下目录及子目录 15 分钟。\n\n{os.path.normpath(path)}\n\n"
                "已配对的 Gemini 账号中，知道此完整路径的其他对话也能访问。"
                "路径和读取结果经 ngrok 发送给 Google。可随时撤销。"
            )
        else:
            title = "预先授权一次"
            message = (
                f"即将{effect}，允许已配对的 Gemini 首次请求以下完整路径时直接访问。\n\n{os.path.normpath(path)}\n\n"
                "5 分钟内有效，匹配后可只读此目录及子目录 60 分钟。返回的内容将经过 ngrok 并发送给 Google。"
            )
        if not messagebox.askokcancel(title, message, parent=self.root, default="cancel"):
            return
        if self.connection is not conn or not conn.connected.is_set() or self.pair_state != "paired":
            return
        try:
            if chat:
                conn.server.gate.share_chat(path, keep_existing=keep)
            else:
                conn.server.gate.minutes = 60
                conn.server.gate.preauthorize(path, keep_existing=keep)
            self.refresh()
        except Denied as err:
            messagebox.showerror("无法授权", str(err), parent=self.root)

    def copy_url(self):
        if self.connection and self.connection.connected.is_set():
            self.root.clipboard_clear()
            self.root.clipboard_append(self.connection.url)
            self.log("已复制 MCP 地址", "粘贴到 Gemini 的 MCP Server URL，勿粘贴 Authtoken")

    def approve(self):
        c = self.connection
        if not c or not c.connected.is_set():
            return
        digits = self.pin.get()
        self.pin.set("")
        if c.pair.approve(digits):
            self.refresh()
            self.hint.configure(text="配对数字已确认。保持浏览器页面打开，等待自动跳转。", fg=ACCENT)
        else:
            self.hint.configure(
                text="数字不匹配或已过期。请从 Gemini 重新打开配对页面，只输入网页显示的 8 位数字。",
                fg=RED,
            )

    def manage_pair(self):
        c = self.connection
        if not c or not c.connected.is_set():
            return
        stage = c.pair.status()[0]
        if self.session.opened and stage != "paired":
            return
        if stage == "paired":
            if not messagebox.askokcancel(
                "解除配对",
                "将立即撤销所有文件夹授权，并使当前插件的访问凭据失效。重新使用时需要在 Gemini 重新关联。",
                parent=self.root,
                default="cancel",
            ):
                return
            try:
                c.pair.unlink()
            except OSError:
                messagebox.showerror(
                    "清除失败", "已停止本次访问。请在断开后清除保存的配对信息。", parent=self.root
                )
            self.dismiss()
        elif stage in ("approved", "waiting"):
            if not messagebox.askokcancel(
                "重新配对",
                "当前配对页面将失效。请回到 Gemini 重新发起连接，使用新的 8 位数字。不会清除 ngrok 令牌。",
                parent=self.root,
                default="cancel",
            ):
                return
            c.pair.reopen(cancel_pending=True)
            self.pin.set("")
        else:
            c.pair.reopen()
        self.refresh()

    def pairing_view(self):
        c = self.connection
        state, seconds = c.pair.status()
        if state == "stopped":
            return
        label = {"waiting": "最早到期的码", "open": "开放配对",
                 "approved": "网页确认", "exchanging": "关联"}.get(state, "")
        timer = f"{label} {seconds // 60:02}:{seconds % 60:02}" if label and seconds else ""
        if state == "paired":
            warnings = []
            if not c.checked:
                warnings.append("公网回测未确认")
            if getattr(c, "heartbeat_unconfirmed", False):
                warnings.append("尚未收到心跳")
            timer = " · ".join(warnings)
        self.pair_timer.configure(text=timer, fg=AMBER if state == "paired" else MUTED)
        mode = "off" if state == "open" and not seconds else state
        if mode == self.pair_state:
            return
        self.pair_state = mode
        paired = mode == "paired"
        if paired or mode in ("approved", "exchanging"):
            self.pin_box.pack_forget()
            self.pin.set("")
        else:
            self.pin_box.pack(side="left")
        self.control.configure(
            text="解除配对" if paired else "重新配对" if mode in ("approved", "waiting") else "开放配对",
            state="disabled" if mode == "exchanging" else "normal",
        )
        self.choose_btn.configure(state="normal" if paired else "disabled")
        self.chat_btn.configure(state="normal" if paired else "disabled")
        self.btn_pair.configure(state="normal" if mode == "waiting" else "disabled")
        self.code_entry.configure(state="normal" if mode == "waiting" else "disabled")
        self.pair_title.configure(text="Gemini 已配对" if paired else "连接到 Gemini")
        self.gemini_link.configure(text="打开 Gemini 主页 ↗" if paired else "连接设置 ↗")
        self.badge(
            {"paired": "已配对", "approved": "等待网页确认", "exchanging": "正在关联"}.get(
                mode, "等待配对"
            ),
            ACCENT,
            LIGHT,
        )
        info = {
            "paired": "普通 Chat 可用 Neon High，输入 @ 选择 Local Folders，再给出路径和任务。另有 Neon 的 Task、开发者模式中的 Auto 和 Hydrogen。",
            "approved": "已在本机确认。网页将自动返回 Google。如果提示自动检查中断，才需要点击页面上的继续按钮。",
            "exchanging": "电脑已生成一次性授权码。正在等待 Google 完成关联，请保留网页和本窗口。",
            "waiting": "仅输入你刚刚从 Gemini 打开的配对页上的 8 位数字。请不要使用他人发来的数字，也不要在这里粘贴 ngrok 令牌。",
            "open": "在 Gemini 点 Create custom app，粘贴上方 MCP 地址并继续。打开配对网页后，在下方输入 8 位数字。无需填写 Client ID 或 Secret。",
            "off": "配对时段已关闭。点击「开放配对」后，在 Gemini 重新发起连接。",
        }[mode]
        self.pair_info.configure(text=info)
        if mode == "exchanging":
            self.hint.configure(
                text="网页端完成关联后，这里将显示「已配对」。此时尚未共享文件。", fg=MUTED
            )
        elif mode in ("open", "off", "waiting"):
            if mode == "waiting":
                self.code_entry.focus_set()
            if c.checked or mode != "open":
                self.hint.configure(text="只有显示「已配对」后，才可以授权文件夹。", fg=MUTED)

    def copy(self):
        if not self.connection or self.pair_state != "paired":
            return
        active, ticket, pre, _ = self.connection.server.gate.state()
        if ticket:
            return
        if active and active.chat and not pre:
            phrase = (
                f'I have shared "{active.root.path}" for Chat. Use read_shared_folder to list its files, '
            )
            hint = "已复制含路径的提问。在当前 Chat 用 @ 选择 Local Folders，再粘贴发送。"
        elif active and not pre:
            phrase = "Using the folder already open in this chat, list its files, "
            hint = "追问已复制。请粘贴到刚才的同一对话，无需再次打开目录。"
        else:
            path = pre.path if pre else "[FOLDER_PATH]"
            phrase = f'Please open the folder "{path}". List its files, '
            hint = (
                "已复制含路径的提问。先在网页用 @ 选择 Local Folders，再粘贴并发送。"
                if pre else "已复制模板。粘贴后把 [FOLDER_PATH] 换成完整路径，中文路径原样保留。"
            )
        phrase += "read the relevant documents, summarize them and cite their relative paths."
        self.root.clipboard_clear()
        self.root.clipboard_append(phrase)
        self.hint.configure(text=hint, fg=MUTED)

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
            timer.configure(text=countdown(until if item is pre else item.deadline))

    def revoke(self):
        if self.connection:
            self.connection.server.gate.revoke()
            self.dismiss()
            self.refresh()
            self.hint.configure(text="已停止后续访问。已发送到聊天的内容不会从对话中删除。")

    def refresh(self):
        if self.session.opened:
            if self.connection and self.connection.connected.is_set():
                self.pairing_view()
            self.session.refresh()
            return
        if self.chrome:
            self.chrome.refresh()
            return
        if not self.connection or not self.connection.connected.is_set():
            self._close_manager()
            self.reports.reset()
            return
        self.pairing_view()
        s = self.connection.server
        active, ticket, pre, until = s.gate.state()
        grants = s.gate.grants()
        self._refresh_manager(grants, pre, until)
        self.reports.refresh()
        mode = "pending" if ticket else "pre" if pre else "active" if active else "idle"
        current = (mode, ticket.request_id if ticket else None, pre, until, grants)
        if self.pair_state != "paired":
            self.grant_mode = None
        elif current != self.grant_mode:
            self.grant_mode = current
            tip = {
                "pending": "请在本机确认窗口核对完整路径和时长。未发起的请求请选择拒绝。",
                "active": (
                    "点「复制英文提问」带入路径。配对账号中知道完整路径的对话均可读，请及时撤销。"
                    if active and active.chat else
                    "本次任务结束时由模型关闭。若无后续，空闲 2 分钟自动关闭，最长 15 分钟。"
                    if active and active.task else
                    "在原对话中继续追问即可。到期或撤销后停止读取，已发送的内容仍在对话里。"
                ),
                "pre": "点「复制英文提问」带入路径。5 分钟内在网页确认，匹配后只读 1 小时。",
                "idle": "Chat 共享立即生效 15 分钟。预授权需在 5 分钟内匹配路径，匹配后只读 1 小时。",
            }
            self.hint.configure(text=tip[mode], fg=MUTED)
        if ticket and ticket.request_id != self.request_id:
            self.prompt(ticket)
        if not ticket and self.dialog:
            self.dismiss()
        if self.dialog and ticket:
            self.request_time.configure(text="剩余 " + countdown(ticket.until))
        self.count.configure(
            text=f"MCP 请求 {s.requests}  ·  清单 {s.lists}  ·  调用尝试 {s.attempts}  ·  执行 {s.calls}"
        )
        self.revoke_btn.configure(state="normal" if (active or ticket or pre) else "disabled")
        self.copy_btn.configure(
            state="normal" if self.pair_state == "paired" and not ticket else "disabled",
            text="复制英文追问" if active and not active.chat and not pre else "复制英文提问" if pre or active else "复制英文模板",
        )
        if active or pre:
            path = pre.path if pre else active.root.path
            self.location.configure(text=path if len(path) < 66 else path[:12] + "…" + path[-50:])
            if pre:
                title = f"已共享 {len(grants)} 个 · 等待匹配" if grants else "等待匹配此路径"
            elif len(grants) > 1:
                title = f"正在只读共享 {len(grants)} 个目录"
            else:
                title = "Chat 正在只读共享" if active.chat else "正在只读共享"
            self.share_heading.configure(text=title, fg=ACCENT)
            prefix = "下列目录剩余 " if len(grants) > 1 or (pre and active) else "剩余 "
            self.timer.configure(text=prefix + countdown(until if pre else active.deadline))
        else:
            self.location.configure(text="在聊天里发完整路径，收到请求后在本机确认。也可以先选好目录再提问。")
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
        batch = getattr(ticket, "batch", ())
        display = "\n".join(f"{i}. {path}" for i, path in enumerate(batch, 1)) if batch else ticket.path
        self.minutes.set(60 if batch else 0)
        self.keep_existing.set(False)
        w, pane = self.window("Gemini 文件夹请求  ·  " + ticket.tag, 610, 477, True)
        self.dialog = w
        p = self.px
        row = self.frame(pane)
        row.pack(fill="x")
        self.label(row, f"允许一次读取 {len(batch)} 个目录？" if batch else "允许 Gemini 读取这个文件夹？", 19, bold=True).pack(side="left")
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
        if len(display) > 85:
            bar.pack(side="right", fill="y")
        field.pack(fill="x", expand=True)
        field.insert("1.0", display)
        field.configure(state="disabled")
        self.label(
            pane,
            "请逐一核对以上全部目录。只读本批文件和搜索结果，经 ngrok 发送给 Google。结束自动关闭，最长 90 秒。" if batch else
            "允许后，Gemini 可读取该目录及子目录。文件名和内容经 ngrok 发送给 Google。默认替换已有授权。本次任务在完成时关闭，空闲 2 分钟自动回收，最长 15 分钟。",
            14,
            INK,
            wrap=508,
        ).pack(anchor="w", pady=(p(13), p(8)))
        duration = self.frame(pane)
        if not batch:
            duration.pack(fill="x")
        self.label(duration, "只读时长", 13, MUTED).pack(side="left")
        for mins, txt in ((0, "本次任务"), (15, "15 分钟"), (60, "1 小时"), (240, "4 小时")):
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
        if not batch and self.connection.server.gate.grants():
            self.keep_box.pack(anchor="w", pady=p(8))
        buttons = self.frame(pane)
        buttons.pack(side="bottom", fill="x")

        def deny(*_):
            self.decide(ticket.request_id, False)

        self.button(buttons, "拒绝", deny, "quiet").pack(side="left")
        confirm = self.button(buttons, "仅允许本次批读" if batch else "允许只读访问", lambda: self.decide(ticket.request_id, True))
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
                minutes = self.minutes.get()
                if minutes:
                    self.connection.server.gate.minutes = minutes
                self.connection.server.gate.decide(
                    request_id, allow, keep_existing=self.keep_existing.get(), task=minutes == 0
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

    def show_chrome(self):
        if self.chrome or self.quitting or self.switching or self.checking or self.session.opened:
            return
        if self.connection:
            conn = self.connection
            if not conn.connected.is_set() or any(conn.server.gate.state()[:3]):
                messagebox.showinfo(
                    "暂时无法切换", "请先结束当前连接操作或撤销原生授权，再切换到 Chrome 直连。",
                    parent=self.root,
                )
                return
            if not messagebox.askokcancel(
                "切换到 侧栏直连",
                "切换将断开当前 ngrok 连接，保留原配对。需要使用原生应用时，关闭直连并重新连接即可。",
                parent=self.root, default="cancel",
            ):
                return
            if self.connection is conn and not any(conn.server.gate.state()[:3]):
                self.switching = True
                self.disconnect()
            return
        server = ChatServer()
        try:
            server.start()
            self.chrome = ChatView(self, server)
        except (OSError, RuntimeError):
            server.stop()
            self.message("本机直连端口不可用。请勿在侧栏输入路径，可先用「本机摘录」。", RED)
            return
        self.setup.pack_forget()
        self.session_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.offline.configure(state="disabled")
        self.chrome_button.configure(state="disabled")
        self.chrome.show()

    def show_excerpts(self):
        if self.excerpt_window is None:
            self.excerpt_window = ExcerptWindow(self)
        else:
            self.excerpt_window.window.deiconify()
            self.excerpt_window.window.lift()

    def show_guide(self):
        _window, pane = self.window("使用说明  ·  Local Folders", 624, 581)
        self.label(pane, "在 Gemini 中使用本地文件夹", 21, bold=True).pack(anchor="w")
        p = self.px
        for title, detail, link, url in (
            (
                "原生应用  ·  连接与配对",
                "先将官方下载的 ngrok.exe 放在本程序旁。填 Authtoken，点「逐次确认」。在 Gemini 添加 MCP 地址后，在电脑核对配对码。",
                "打开 Gemini",
                PLUGINS,
            ),
            (
                "原生应用  ·  普通 Chat",
                "已配对后，可在连接前选择本次持续只读。普通 Chat 选 Neon High，输入 @ 选 Local Folders，给出目录路径和任务。网页可能另行确认。",
                "开始对话",
                CHAT,
            ),
            (
                "可选直连  ·  首次加载扩展",
                "在 Chrome 打开 chrome://extensions，启用开发者模式，加载程序同级的 chrome 文件夹。刷新 Gemini，选好模型和思考强度。",
                "加载说明",
                EXTENSION_GUIDE,
            ),
            (
                "可选直连  ·  启动直连",
                "点「侧栏直连」。在 Chrome 点扩展图标，填目录并申请。在这台电脑核对提示码和路径，允许后从侧栏预览，首条由你发送。",
                "开始对话",
                CHAT,
            ),
        ):
            row = self.frame(pane)
            row.pack(fill="x", pady=(p(17), p(5)))
            self.label(row, title, 15, bold=True).pack(side="left")
            self.link(row, link + " ↗", lambda url=url: open_link(url)).pack(side="right")
            self.label(pane, detail, 14, MUTED, wrap=538).pack(anchor="w")
        self.label(
            pane,
            "原生应用经 ngrok 提交路径和内容。直连填入网页的资料也会交给 Google。未装扩展可用「本机摘录」。",
            13,
            AMBER,
            wrap=528,
        ).pack(side="bottom", anchor="w", pady=p(5))

    def offline_check(self):
        if self.session.opened:
            return
        if self.checking or self.connection or self.chrome:
            return
        self.checking = True
        self.session_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.offline.configure(state="disabled")
        w, pane = self.window("离线自检", 548, 448)
        self.check_window = w
        w.protocol("WM_DELETE_WINDOW", lambda: None)
        self.check_title = self.label(pane, "正在验证本机服务…", 20, bold=True)
        self.check_title.pack(anchor="w")
        self.label(
            pane, "使用临时样例，模拟 Gemini 配对和读文件。不会连接真实账号。", 13, MUTED, wrap=456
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
                detail = str(exc) if isinstance(exc, (RuntimeError, SetupError)) else type(exc).__name__
                self.events.put((0, "_checked", detail))

        threading.Thread(target=check, daemon=True).start()

    def event(self, group, kind, text=""):
        if group and (group != self.group or not self.connection):
            return
        if kind == "_progress":
            self.label(self.check_rows, "✓   " + text, 14, ACCENT).pack(anchor="w", pady=self.px(4))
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
                self.check_title.configure(text="本机自检通过", fg=ACCENT)
                self.message("本机自检通过。连接账号后，仍需在网页安装插件。", ACCENT)
        elif kind == "_phase":
            self.message(text + "…")
        elif kind == "_connected":
            self.on_connected()
        elif kind == "_ended":
            self.on_ended(text)
        else:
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
        if self.chrome:
            self.chrome.close()
        if self.excerpt_window is not None:
            self.excerpt_window.close()
        self.disconnect()
        self.root.withdraw()
        if not self.connection and not self.checking:
            self.root.destroy()


def _local_task(results, job, args, stopped):
    # The background thread owns no Tk objects and never writes the clipboard.
    try:
        outcome = job(*args, stopped)
    except Denied as err:
        outcome = str(err)
    except Exception:  # Keep OS and parser internals out of the preview and logs.
        outcome = "无法读取，请确认文件可用，或改选更小的文件夹。"
    if not stopped.is_set():
        results.put(outcome)


class ExcerptWindow:
    """Nonmodal and independent of pairing. Selection changes discard old text."""

    def __init__(self, ui):
        self.ui = ui
        self.stopped = threading.Event()
        self.results = queue.SimpleQueue()
        self.busy = False
        self.catalog = self.timer = self.previewed = self.reading = self.packet = None
        self.window, pane = ui.window("本机摘录  ·  Local Folders", 720, 650)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda event: self.close())
        p = ui.px
        row = ui.frame(pane)
        row.pack(fill="x")
        ui.label(row, "本机摘录", 21, bold=True).pack(side="left")
        self.pick = ui.button(row, "选择文件夹", self.choose, "quiet", 13)
        self.pick.pack(side="right")
        ui.label(
            pane, "选文件直接摘录，或先生成清单让模型选择。这里只在本机预览，不会自动授权或发送。",
            13, MUTED, wrap=638,
        ).pack(anchor="w", pady=(p(4), p(12)))
        self.folder = ui.label(
            pane, "先选文件夹，再点击要摘录的文件。可多选，再点一次取消。", 14, bold=True, wrap=636,
        )
        self.folder.pack(anchor="w")
        self.summary = ui.label(pane, "支持文本、代码、CSV、PDF 文字层、DOCX、XLSX 和 PPTX。", 12, MUTED)
        self.summary.pack(anchor="w", pady=(p(3), p(6)))
        source = ui.frame(pane, FAINT, True)
        source.pack(fill="x")
        yscroll = tk.Scrollbar(source)
        xscroll = tk.Scrollbar(source, orient="horizontal")
        self.listing = tk.Listbox(
            source, font=ui.font(14), height=6, width=1, selectmode=tk.MULTIPLE,
            exportselection=False, relief="flat", bd=0, highlightthickness=0, bg=FAINT,
            fg=INK, selectbackground=ACCENT, selectforeground=CARD,
            xscrollcommand=xscroll.set, yscrollcommand=yscroll.set,
        )
        yscroll.configure(command=self.listing.yview)
        xscroll.configure(command=self.listing.xview)
        yscroll.pack(side="right", fill="y")
        xscroll.pack(side="bottom", fill="x")
        self.listing.pack(fill="x", padx=p(7), pady=p(5))
        self.listing.bind("<<ListboxSelect>>", self.changed)
        row = ui.frame(pane)
        row.pack(fill="x", pady=(p(10), p(8)))
        self.preview_button = ui.button(row, "预览选中内容", self.preview, "quiet", 13)
        self.preview_button.pack(side="left")
        self.index_button = ui.button(row, "生成文件清单", self.make_index, "quiet", 13)
        self.index_button.pack(side="left", padx=p(8))
        self.reply_button = ui.button(row, "按模型回复提取", self.use_reply, "quiet", 13)
        self.reply_button.pack(side="left")
        self.note = ui.label(pane, "", 13, MUTED, wrap=638)
        self.note.pack(anchor="w", pady=(0, p(6)))
        actions = ui.frame(pane)
        actions.pack(side="bottom", fill="x", pady=(p(10), 0))
        self.copy_button = ui.button(actions, "复制预览文字", self.copy, size=13)
        self.copy_button.pack(side="right")
        ui.label(
            actions, "复制会覆盖剪贴板，系统可能保留或同步历史。请先核对正文，\n再到目标聊天粘贴、补充问题并自行发送。",
            12, MUTED, wrap=472,
        ).pack(side="left")
        preview = ui.frame(pane, CARD, True)
        preview.pack(fill="both", expand=True)
        bar = tk.Scrollbar(preview)
        self.body = tk.Text(
            preview, height=2, width=1, font=ui.font(14), bg=CARD, fg=INK,
            wrap="char", borderwidth=0, highlightthickness=0, padx=p(10), pady=p(8),
            undo=False, exportselection=False, yscrollcommand=bar.set, state="disabled",
        )
        bar.configure(command=self.body.yview)
        bar.pack(side="right", fill="y")
        self.body.pack(fill="both", expand=True)
        self.changed()

    def show_text(self, text=""):
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        if text:
            self.body.insert("1.0", text)
        self.body.configure(state="disabled")
        self.body.yview_moveto(0)

    def selected(self):
        if self.catalog is None:
            return ()
        return tuple(self.catalog.paths[i] for i in self.listing.curselection())

    def changed(self, event=None):
        self.previewed = self.packet = None
        self.reply_button.configure(state="disabled")
        self.index_button.configure(
            state="normal" if self.catalog and self.catalog.paths and not self.busy else "disabled"
        )
        self.show_text()
        self.copy_button.configure(state="disabled")
        count = len(self.selected())
        valid = 1 <= count <= excerpts.MAX_SELECTION
        self.preview_button.configure(state="normal" if valid and not self.busy else "disabled")
        self.note.configure(
            text=(f"已选 {count} 份，可生成清单。直接摘录最多 {excerpts.MAX_SELECTION} 份。"
                  if count else "未勾选时，清单包含列表中全部文件名。可先勾选缩小范围。"),
            fg=MUTED,
        )

    def present_packet(self, packet):
        self.packet = packet
        self.previewed = self.selected()
        self.show_text(packet.text)
        self.copy_button.configure(state="normal")
        self.reply_button.configure(text="继续预览余段" if packet.remaining else "按模型回复提取",
                                    state="normal" if packet.token or packet.remaining else "disabled")
        if packet.remaining:
            self.note.configure(text="仍有未读内容，可手动继续预览。不会自动发送。", fg=ACCENT)
            return
        self.note.configure(
            text="核对并复制到普通 Chat，补上问题。收到如「选1,2」的回复后点「按模型回复提取」。"
                 if not packet.step else "核对下方内容并发回同一对话，模型需要更多资料时可继续粘贴选择。",
            fg=ACCENT,
        )

    def make_index(self):
        if self.catalog and self.catalog.paths and not self.busy:
            # A manual selection narrows the scope, even in index mode.
            chosen = self.selected()
            scope = self.catalog.subset(chosen) if chosen else self.catalog
            self.present_packet(chat_packets.index(scope))

    def use_reply(self):
        current = self.packet
        if not self.busy and current and current.remaining:
            self.start(chat_packets.resume, current)
            return
        if self.busy or not current or not current.token:
            return
        reply = simpledialog.askstring(
            "按模型回复提取", "粘贴本轮完整选择行，如「选1,2」。请核对内容，仅在本机预览。", parent=self.window
        )
        if not reply or current is not self.packet or self.stopped.is_set():
            return
        try:
            reply = chat_packets.manual_line(current, reply)
        except Denied as exc:
            self.note.configure(text=str(exc), fg=RED)
            return
        self.start(chat_packets.follow, current.catalog, current, reply)

    def choose(self):
        if self.busy:
            return
        path = filedialog.askdirectory(
            title="选择本机摘录目录（不授权给 Gemini）", mustexist=True, parent=self.window,
        )
        if not path or self.stopped.is_set():
            return
        self.catalog = None
        self.listing.delete(0, "end")
        self.folder.configure(text="正在列出可选文件…")
        self.summary.configure(text="仅检查文件名、大小和属性。", fg=MUTED)
        self.start(excerpts.discover, path)

    def preview(self):
        if not self.busy and self.catalog and self.selected():
            self.start(excerpts.compose, self.catalog, self.selected())

    def start(self, job, *args):
        self.reading = self.selected()
        self.busy = True
        self.changed()
        self.listing.configure(state="disabled")
        self.pick.configure(state="disabled")
        self.note.configure(text="正在本机处理，关闭此窗口可取消。", fg=ACCENT)
        threading.Thread(
            target=_local_task, args=(self.results, job, args, self.stopped), daemon=True
        ).start()
        self.timer = self.window.after(70, self.poll)

    def poll(self):
        if self.stopped.is_set() or not self.busy:
            return
        if self.timer:
            self.window.after_cancel(self.timer)
            self.timer = None
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            self.timer = self.window.after(70, self.poll)
            return
        self.busy = False
        self.listing.configure(state="normal")
        self.pick.configure(state="normal")
        self.changed()
        if isinstance(result, str):
            if self.catalog is None:
                self.folder.configure(text="未打开目录，请选择本机普通文件夹。")
                self.summary.configure(text="没有提取文字。")
            if len(result) > 100:
                result = result[:20] + "…" + result[-74:]
            self.note.configure(text=result, fg=RED)
        elif isinstance(result, excerpts.Catalog):
            self.catalog = result
            if result.paths:
                self.listing.insert("end", *result.paths)
            path = result.root.path
            self.folder.configure(text=path if len(path) < 69 else path[:14] + "…" + path[-48:])
            status = f"可选 {len(result.paths)} 个文件，含子目录。"
            status += "列表不完整，请改选子目录或较小的文件。" if result.limited else "已过滤不支持的类型和受保护路径。"
            self.summary.configure(text=status, fg=AMBER if result.limited else MUTED)
            self.index_button.configure(state="normal" if result.paths else "disabled")
            if not result.paths:
                self.note.configure(text="没有可摘录的文件，请改选其他文件夹。", fg=AMBER)
        elif self.reading != self.selected():
            self.note.configure(text="选择已变化，请重新预览。", fg=AMBER)
        elif isinstance(result, chat_packets.Packet):
            self.present_packet(result)
        else:
            self.previewed = self.reading
            self.show_text(result.text)
            self.copy_button.configure(state="normal")
            status = f"{len(self.previewed)} 个文件 · {len(result.text):,} 字符。"
            status += "含节选，请核对标记。" if result.cut else "请核对下方即将复制的文字。"
            self.note.configure(text=status, fg=AMBER if result.cut else ACCENT)

    def copy(self):
        if self.busy or self.previewed is None or self.previewed != self.selected():
            return
        try:
            self.ui.root.clipboard_clear()
            self.ui.root.clipboard_append(self.body.get("1.0", "end-1c"))
        except tk.TclError:
            self.note.configure(text="剪贴板暂不可用，请稍后再复制。", fg=RED)
            return
        tip = "已复制。请粘贴到聊天中并写下你的问题。"
        if self.packet and self.packet.step:
            tip = "已复制。请发回刚才的同一对话。"
        self.note.configure(text=tip, fg=ACCENT)

    def close(self):
        self.stopped.set()
        if self.timer:
            self.window.after_cancel(self.timer)
        self.window.destroy()
        self.ui.excerpt_window = None
