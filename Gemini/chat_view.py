"""Visible, local-only consent screen for one Chrome side panel."""
from __future__ import annotations

import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from filesystem import Denied


class ChatView:
    def __init__(self, ui, server):
        from desktop import ACCENT, CARD, FAINT, INK, MUTED

        self.ui, self.server = ui, server
        self.current = None
        self.closed = False
        self.pane = pane = ui.frame(ui.page)
        p = ui.px
        header = ui.frame(pane)
        header.pack(fill="x")
        ui.label(header, "Neon Chat 直连", 21, bold=True).pack(side="left")
        ui.link(header, "打开扩展文件夹 ↗", self.extension).pack(side="right")
        ui.label(
            pane, "在 Chrome 打开 Gemini 普通 Chat，选好模型和思考强度。"
            "点击「LocalFolderBridge Side Panel」扩展，在侧栏输入完整目录。无需 @ 或 ngrok。",
            14, MUTED, wrap=552,
        ).pack(anchor="w", pady=(p(9), p(14)))
        info = ui.frame(pane, FAINT, True)
        info.pack(fill="x")
        self.heading = ui.label(info, "", 16, ACCENT, bold=True)
        self.heading.pack(anchor="w", padx=p(14), pady=(p(11), p(6)))
        inner = ui.frame(info, FAINT)
        inner.pack(fill="x", padx=p(14), pady=(0, p(10)))
        bar = tk.Scrollbar(inner)
        self.path = tk.Text(
            inner, height=4, width=1, font=ui.font(14), bd=0, wrap="char", bg=FAINT, fg=INK,
            yscrollcommand=bar.set, highlightthickness=0, undo=False, state="disabled",
        )
        bar.configure(command=self.path.yview)
        bar.pack(side="right", fill="y")
        self.path.pack(fill="both", expand=True)
        row = ui.frame(pane)
        row.pack(fill="x", pady=(p(11), p(6)))
        self.timer = ui.label(row, "", 13, MUTED)
        self.timer.pack(side="left")
        ui.label(row, "  只读时长（分钟）", 13, MUTED).pack(side="left", padx=p(6))
        self.duration = ttk.Combobox(row, width=6, font=ui.font(14), values=(15, 30, 60, 120, 240, 480, 1440))
        self.duration.set("60")
        self.duration.pack(side="left")
        self.allow = ui.button(row, "允许只读", None, size=13)
        self.allow.pack(side="right")
        self.cancel = ui.button(row, "撤销授权", self.revoke, "danger", 13)
        self.cancel.pack(side="right", padx=p(9))
        self.note = ui.label(pane, "", 13, MUTED, wrap=558)
        self.note.pack(anchor="w", pady=(0, p(8)))
        actions = ui.frame(pane, CARD)
        actions.pack(side="bottom", fill="x")
        ui.button(actions, "关闭直连并停止共享", self.close, "quiet").pack(fill="x", side="bottom")
        ui.label(
            actions, "只允许你发起且核对码一致的请求。时长可输入 1 至 1440 分钟，含子目录。"
            "填入网页的文件名和内容可能由 Google 处理。撤销不能收回已填入的资料。",
            12, MUTED, wrap=552,
        ).pack(anchor="w", pady=(0, p(12)))

    def show(self):
        self.pane.pack(fill="both", expand=True, padx=self.ui.px(25), pady=self.ui.px(22))
        self.refresh()

    def extension(self):
        home = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        directory = home / "chrome"
        try:
            if not directory.is_dir() or not (directory / "manifest.json").is_file():
                raise OSError
            os.startfile(str(directory))
        except OSError:
            messagebox.showerror(
                "没有找到 Chrome 扩展", "请保留 LocalFolderBridge-Paired.exe 同级的 chrome 目录和完整发行包。",
                parent=self.ui.root,
            )

    def refresh(self):
        from desktop import ACCENT, AMBER, LIGHT, MUTED, countdown

        if self.closed:
            return
        if not self.server.thread.is_alive():
            self.close()
            self.ui.message("直连服务已退出，已停止共享。", AMBER)
            return
        grant, ticket = self.server.desk.tick()
        marker = ("pending", ticket.request_id) if ticket else (
            ("granted", grant.key) if grant else ("idle", "")
        )
        if ticket or grant:
            self.timer.configure(text="剩余 " + countdown((ticket or grant).until))
        else:
            self.timer.configure(text="仅在本机监听")
        if marker == self.current:
            return
        self.current = marker
        self.allow.configure(state="disabled")
        self.duration.configure(state="disabled" if grant else "normal")
        if ticket:
            title, body = "核对目录和侧栏提示码  " + ticket.tag, ticket.path
            self.ui.badge("待确认", AMBER, "#fff1dc")
            self.ui.root.deiconify()
            self.ui.root.lift()
            self.cancel.configure(text="拒绝", command=lambda: self.decide(ticket.request_id, False), state="normal")
            self.allow.configure(command=lambda: self.decide(ticket.request_id, True))
            self.pane.after(700, lambda: self.allow.configure(state="normal")
                            if not self.closed and self.current == marker else None)
            self.note.configure(text="确认已在 Chrome 发起本次请求，核对完整路径和四位提示码。", fg=AMBER)
        elif grant:
            title, body = "正在对本次侧栏会话只读共享", grant.root.path
            self.ui.badge("已授权", ACCENT, LIGHT)
            self.cancel.configure(text="撤销授权", command=self.revoke, state="normal")
            self.note.configure(text="可切换标签或关闭侧栏。到期自动撤销，提前结束请点「撤销授权」。", fg=ACCENT)
        else:
            title = "等待 Chrome 侧栏申请目录"
            body = (
                "首次使用请在 Chrome 的扩展程序页面加载本程序同级的 chrome 文件夹。"
                "安装后刷新 Gemini 页面，点击浏览器工具栏中的扩展图标。"
            )
            self.ui.badge("直连就绪", ACCENT, LIGHT)
            self.cancel.configure(text="撤销授权", command=self.revoke, state="disabled")
            self.note.configure(text="当前未共享文件夹。没装扩展时，可用左下方「本机摘录」。", fg=MUTED)
        self.heading.configure(text=title)
        self.path.configure(state="normal")
        self.path.delete("1.0", "end")
        self.path.insert("1.0", body)
        self.path.configure(state="disabled")
        self.path.yview_moveto(0)

    def decide(self, request_id, allowed):
        if self.closed or self.current != ("pending", request_id):
            return
        try:
            value = self.duration.get().strip()
            minutes = int(value) if value.isdecimal() and len(value) <= 4 else None
            self.server.desk.decide(request_id, allowed, minutes)
        except Denied as exc:
            messagebox.showerror("无法授权", str(exc), parent=self.ui.root)
        self.refresh()

    def revoke(self):
        if not self.closed:
            self.server.gate.revoke()
            self.refresh()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.server.stop()
        self.pane.destroy()
        ui = self.ui
        ui.chrome = None
        if ui.quitting:
            return
        ui.setup.pack(fill="both", expand=True, padx=ui.px(25), pady=ui.px(22))
        ui.chrome_button.configure(state="normal")
        ui.lock_setup(False)
        ui.badge("未连接")
        ui.message("已关闭 Chrome 直连。需要原生应用时，请重新连接 ngrok。")
