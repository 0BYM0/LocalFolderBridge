"""One connection's local consent and live root list. Never persist a draft."""

import time
import tkinter as tk
from collections import Counter
from tkinter import filedialog

from filesystem import Denied
from report_view import ReportView
from session_access import Selection


ACTIONS = {
    "列出目录", "搜索文字", "读取文件", "读取文件 OCR", "查看图片", "无文件诊断",
    "本次读取已释放", "批读文件", "批读 OCR", "批读搜索", "批读未完成", "Chat 只读", "未完成",
    "本机错误", "任务已打开", "任务已关闭", "任务空闲自动关闭", "批次已自动关闭",
    "本机已撤销主目录", "响应已拦截", "响应交给本机传输层", "发送结果未知",
}


class SessionView:
    def __init__(self, ui, *, gemini=False):
        self.ui = ui
        self.gemini = gemini
        self.opened = False
        self.tunnel = ""
        self.end_reason = ""
        self.selection = Selection()
        self.roots = ()
        self.totals = Counter()
        self._consent = None
        self.text_layer = tk.BooleanVar(ui.root)
        self.per_request = tk.BooleanVar(ui.root, value=self.gemini)
        self.draft = ui.frame(ui.page)
        self.live = ui.frame(ui.page)
        self._build_draft()
        self._build_live()
        ui.key.trace_add("write", self._entry_changed)

    def _build_draft(self):
        ui, page, p = self.ui, self.draft, self.ui.px
        top = ui.frame(page)
        top.pack(fill="x")
        self.title = ui.label(top, "本次连接持续只读", 19, bold=True)
        self.title.pack(side="left")
        ui.link(top, "取消并返回连接首页", self.cancel).pack(side="right")
        ui.label(
            page, "含子目录及新增文件，断开即清空。网页可能另行确认。", 13, wrap=560,
        ).pack(anchor="w", pady=p(6))
        bar = ui.frame(page)
        bar.pack(fill="x")
        ui.link(bar, "＋ 选择主目录", self.add).pack(side="left")
        self.notice = ui.label(bar, "", 13, wrap=385)
        self.notice.pack(side="left", padx=p(12))
        ui.link(bar, "清空", self.clear).pack(side="right")

        self.choices = ui.frame(page)
        settings = ui.frame(page)
        defaults = ui.frame(settings)
        defaults.pack(fill="x", pady=p(3))
        self.advanced = ui.link(defaults, "高级设置 ▸", self._toggle_options)
        self.advanced.pack(side="left")
        self.summary = ui.label(defaults, "", 13)
        self.summary.pack(side="left", padx=p(12))
        self.options = ui.frame(settings)

        def check(title, variable):
            button = tk.Checkbutton(
                self.options, text=title, variable=variable, font=ui.font(13),
                bg=page["bg"], activebackground=page["bg"], command=self._update_start,
                bd=0, padx=0, pady=p(2),
            )
            button.pack(anchor="w")
            return button

        self.query_option = check("逐请求只读 · 自动释放临时任务，保留主目录", self.per_request)
        self.pdf_option = check("允许 PDF 文字层，可能读出被遮挡的文字", self.text_layer)
        self.start = ui.button(page, "", self._authorize)
        self.start.pack(side="bottom", fill="x", pady=(p(6), 0))
        ui.label(page, "当前配对下的其他对话也能读取，路径和结果经 ngrok 发给 Google。",
                 13, wrap=560).pack(side="bottom", anchor="w", pady=p(3))
        settings.pack(side="bottom", fill="x")
        self.choices.pack(fill="both", expand=True)
        self._update_start()

    def _toggle_options(self):
        if self.options.winfo_manager():
            self.options.pack_forget()
            self.advanced.configure(text="高级设置 ▸")
        else:
            self.options.pack(fill="x")
            self.advanced.configure(text="收起设置 ▾")

    def _entry_changed(self, *_):
        # Never carry a draft across an edit to the login or tunnel.
        if self._consent is not None:
            # Keep the draft open so prepare() refuses the in-flight connection.
            self._consent = None
        elif self.opened and not self.ui.connection:
            self.cancel()
            self.ui.message("连接信息已变化，请重新选择主目录。")

    def _build_live(self):
        ui, page, p = self.ui, self.live, self.ui.px
        top = ui.frame(page)
        top.pack(fill="x")
        self.heading = ui.label(top, "", 17, bold=True)
        self.heading.pack(side="left")
        self.revoke_all = ui.button(top, "全部撤销", ui.revoke, "danger", 13)
        self.revoke_all.pack(side="right")
        self.policy = ui.label(page, "", 13, wrap=560)
        self.policy.pack(anchor="w", pady=p(6))
        footer = ui.frame(page)
        footer.pack(side="bottom", fill="x", pady=(p(6), 0))
        ui.button(footer, "断开并清空", ui.disconnect, "quiet", 13).pack(side="right")
        self.traffic = ui.label(footer, "", 12)
        self.traffic.pack(side="left")
        if self.gemini:
            self.unlink = ui.link(footer, "解除配对", ui.manage_pair)
            self.unlink.pack(side="right", padx=p(14))
        panel = ui.frame(page)
        panel.pack(side="bottom", fill="x", pady=(p(4), 0))
        log = ui.frame(panel)
        log.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(log)
        scroll.pack(side="right", fill="y")
        self.recent = tk.Listbox(log, font=ui.font(12), bd=0, height=3, exportselection=False,
                                 highlightthickness=0, yscrollcommand=scroll.set)
        self.recent.pack(fill="x")
        scroll.configure(command=self.recent.yview)
        bar = ui.frame(page)
        bar.pack(side="bottom", fill="x")
        self.activity = ui.label(bar, "", 14, bold=True, wrap=455)
        self.activity.pack(side="left")
        self.reports = ReportView(ui, bar, panel, log)
        self.rows = ui.frame(page)
        self.rows.pack(fill="both", expand=True)
        self.counts = []

    def open(self):
        ui = self.ui
        if self.opened or ui.connection or ui.checking or ui.quitting:
            return
        self.opened = True
        ui.setup.pack_forget()
        ui.offline.configure(state="disabled")
        if self.gemini:
            ui.chrome_button.configure(state="disabled")
        else:
            self.tunnel = ui.tid.get().strip()
            suffix = self.tunnel[-8:] if self.tunnel.startswith("tunnel_") else "待填写"
            self.title.configure(text=f"本次连接持续只读  ·  隧道 …{suffix}")
        self.draft.pack(fill="both", expand=True, padx=ui.px(25), pady=ui.px(10))
        self._draw_choices()

    def cancel(self):
        ui = self.ui
        if ui.connection:
            return
        self.reset()
        ui.setup.pack(fill="both", expand=True, padx=ui.px(25), pady=ui.px(22))
        ui.offline.configure(state="normal")
        ui.message("已取消，未共享。本次清单已清空。")
        ui.session_btn.focus_set()

    def reset(self):
        self.reports.reset()
        self.opened = False
        self.tunnel = ""
        self.end_reason = ""
        self.title.configure(text="本次连接持续只读")
        self.draft.pack_forget()
        self.live.pack_forget()
        self.clear()
        self._draw_roots(())
        self.policy.configure(text="")
        self.activity.configure(text="")
        self.traffic.configure(text="")
        if self.gemini:
            self.ui.chrome_button.configure(state="normal")

    def add(self):
        if self.ui.connection or not self.opened:
            return
        path = filedialog.askdirectory(
            parent=self.ui.root, title="选择本次持续只读的主目录", mustexist=True,
        )
        if not path or self.ui.connection or not self.opened:
            return
        try:
            self.selection.add(path)
        except Denied as error:
            message = ("目录重复或已覆盖。若要扩大范围，请先移除原项。"
                       if error.code == "overlapping_root" else str(error))
            self.notice.configure(text=message, fg="#9b342c")
            return
        self._draw_choices()

    def remove(self, index):
        self.selection.remove(index)
        self._draw_choices()

    def clear(self):
        if self.options.winfo_manager():
            self._toggle_options()
        self.selection.clear()
        self.text_layer.set(False)
        self.per_request.set(self.gemini)
        self._draw_choices()

    def _path(self, row, path):
        field = tk.Entry(row, font=self.ui.font(13), width=1, bd=0, takefocus=True,
                         readonlybackground=row["bg"], exportselection=False)
        field.insert(0, path)
        field.configure(state="readonly")
        field.pack(side="left", expand=True, fill="x")
        field.xview_moveto(1)

    def _draw_choices(self):
        for child in self.choices.winfo_children():
            child.destroy()
        self._consent = None
        self.notice.configure(text=f"{len(self.selection.roots)} / 8 项  ·  待连接，未共享", fg=self.title["fg"])
        for index, root in enumerate(self.selection.roots):
            row = self.ui.frame(self.choices)
            row.pack(fill="x")
            self._path(row, root.path)
            remove = self.ui.link(row, "移除", lambda i=index: self.remove(i))
            remove.configure(pady=0, font=self.ui.font(12))
            remove.pack(side="right")
        self._update_start()

    def _update_start(self):
        n = len(self.selection.roots)
        summary = "PDF 文字层已开启" if self.text_layer.get() else "PDF 仅画面"
        mode = "逐请求只读" if self.per_request.get() else "任务模式"
        summary = f"{mode}  ·  {summary}"
        self.summary.configure(text=summary)
        self.start.configure(text=f"连接并授权当前配对只读 {n} 个主目录" if n else "请先选择主目录",
                             state="normal" if n else "disabled")

    def _snapshot(self):
        return self.selection.roots, self.text_layer.get(), self.per_request.get()

    def _authorize(self):
        if not self.opened or not self.draft.winfo_manager() or not self.selection.roots:
            return
        # Consent is good only for this button press and this exact selection.
        self._consent = self._snapshot()
        try:
            self.ui.connect()
        finally:
            self._consent = None

    def prepare(self, gate):
        if not self.opened:
            return
        consent, self._consent = self._consent, None
        roots = self.selection.roots
        if not roots or consent != self._snapshot():
            raise Denied("unverified", "请确认本次目录并点击连接授权。")
        if not self.gemini and self.ui.tid.get().strip() != self.tunnel:
            raise Denied("unverified", "隧道已变化，请重新核实专用入口并选择本次范围。")
        gate.prepare_session(roots, visual_only=not self.text_layer.get(), verified=True,
                             per_request=self.per_request.get())
        self.tunnel = ""
        scope = ("原生配对 · 在普通 Chat 用 @ 选择 Local Folders" if self.gemini
                 else "整条专用入口 · 在 ChatGPT 用 @ 选择本地文件夹")
        pdf = "允许 PDF 文字层" if self.text_layer.get() else "PDF 仅画面"
        if gate.per_request:
            scope = "逐请求只读 · 自动释放 · 用 @ 选择 Local Folders"
        self.policy.configure(text=f"{scope}  ·  {pdf}")
        self.draft.pack_forget()
        self.clear()
        ui = self.ui
        ui.setup.pack(fill="both", expand=True, padx=ui.px(25), pady=ui.px(22))

    def _draw_roots(self, roots):
        self.recent.delete(0, "end")
        self.totals.clear()
        self.roots = roots
        self.counts.clear()
        for child in self.rows.winfo_children():
            child.destroy()
        ui = self.ui
        for root in roots:
            row = ui.frame(self.rows)
            row.pack(fill="x")
            self._path(row, root.path)
            count = ui.label(row, "", 13)
            count.pack(side="left", padx=ui.px(9))
            self.counts.append(count)
            ui.link(row, "复制英文提问", lambda r=root: self.copy(r, english=True)).pack(
                side="left", padx=ui.px(8))
            ui.link(row, "复制中文提问", lambda r=root: self.copy(r)).pack(side="left", padx=(0, ui.px(12)))
            ui.link(row, "撤销此项", lambda r=root: self.revoke(r)).pack(side="right")

    def refresh(self):
        ui, conn = self.ui, self.ui.connection
        if not conn or not conn.connected.is_set() or conn.stop_event.is_set():
            self.reports.reset()
            self.traffic.configure(text="")
            if self.live.winfo_manager():
                self._draw_roots(())
                self.heading.configure(text="连接已停止 · 未共享")
                self.activity.configure(text="")
            return
        if ui.live.winfo_manager():
            ui.live.pack_forget()
        if not self.live.winfo_manager():
            ui.setup.pack_forget()
            self.live.pack(fill="both", expand=True, padx=ui.px(25), pady=ui.px(12))
        if self.gemini:
            self.unlink.configure(state="normal" if ui.pair_state == "paired" else "disabled")
        gate = conn.server.gate
        grants = gate.grants()
        roots = gate.session_roots()
        server = conn.server
        if gate.per_request is True and roots:
            # Sample the connection counters together. Release the counter lock
            # before querying grants (local_status acquires them in reverse).
            with server._counter_lock:
                requests, lists = server.requests, server.lists
                attempts, calls = server.attempts, server.calls
            traffic = f"MCP 请求 {requests}  ·  调用尝试 {attempts}  ·  工具执行 {calls}\n"
            if not calls:
                traffic += f"清单请求 {lists}  ·  未读取文件"
            else:
                counts = gate.query_access()
                traffic += f"临时授权 {counts['issued']}  ·  授权前拒绝 {counts['denied']}"
        else:
            traffic = f"MCP 请求 {server.requests}  ·  工具执行 {server.calls}"
        self.traffic.configure(text=traffic)
        if roots != self.roots:
            self.activity.configure(
                text="本机已撤销或目录已失效" if self.roots else "任务关闭后仍共享主目录，扩大范围请断开重选"
            )
            if gate.per_request and roots:
                self.activity.configure(text="读取后自动释放临时任务，主目录保留至撤销或断开")
            self._draw_roots(roots)
        self.revoke_all.configure(state="normal" if roots else "disabled")
        if not roots:
            self.reports.reset()
            self.heading.configure(text="未共享 · 重新连接后可选目录")
            self.activity.configure(text=self.end_reason or "本次主目录清单已清空")
            self.policy.configure(text="")
            return
        self.reports.refresh()
        mode = "已暂停 · 等待恢复" if gate.session_paused else "持续只读 · 至断开"
        self.heading.configure(text=f"{mode}  ·  {len(roots)} 个主目录  ·  {len(grants)} 个任务")
        for root, count in zip(roots, self.counts):
            count.configure(text=f"{sum(g.parent == root for g in grants)} 个任务")

    def copy(self, root, *, english=False):
        ui, conn = self.ui, self.ui.connection
        if not conn or not conn.connected.is_set() or conn.stop_event.is_set():
            return
        gate = conn.server.gate
        if gate.session_paused or root not in gate.session_roots():
            self.refresh()
            return
        # Both tasks keep the literal Windows path, even in an English prompt.
        if english:
            prompt = (
                "Use only the app selected in this message. Do not use other sources. "
                f'In the folder "{root.path}", summarize the main topics. '
                "Lead with the conclusion and cite relative paths. Identify any gaps in the evidence."
            )
        else:
            prompt = (
                f'请只用本条消息中选定的应用，不使用其他来源。在文件夹 "{root.path}" 中，'
                "概括主要内容，先给出结论并注明依据的相对路径。证据不足时说明缺口。"
            )
        try:
            ui.root.clipboard_clear()
            ui.root.clipboard_append(prompt)
        except tk.TclError:
            self.activity.configure(text="剪贴板暂不可用，请重试。")
        else:
            self.activity.configure(text="已复制，未发送。先在网页用 @ 选择 Local Folders，再粘贴并修改任务。")

    def revoke(self, root):
        conn = self.ui.connection
        if conn and conn.server.gate.revoke_root(root):
            self.refresh()
            if self.roots:
                self.activity.configure(text="已撤销此主目录，其他主目录仍共享。")

    def event(self, kind, detail=""):
        # Never retain paths or arbitrary tool details, including late events.
        if kind in ("90 秒未确认连接", "连接核验已过期", "已撤销所有文件夹授权"):
            self.end_reason = f"{kind} · 本次清单已清空"
            return
        if not self.roots or kind not in ACTIONS:
            return
        if not getattr(kind, "sources", frozenset()).issubset(map(id, self.roots)):
            return
        name = "模型主动关闭任务" if kind == "任务已关闭" else kind
        if kind == "未完成" and detail == "outside_scope":
            name = "超出共享范围 · 未读取"
        elif kind == "未完成" and detail == "stale_reference":
            name = "目录引用失效 · 未读取"
        self.totals[name] += 1
        self.recent.insert(0, f"{time.strftime('%H:%M:%S')}    {name}    ·    第 {self.totals[name]} 次")
        self.recent.delete(50, "end")
        if kind in ("任务已关闭", "任务空闲自动关闭", "批次已自动关闭", "本次读取已释放"):
            label = "模型任务已关闭" if kind == "任务已关闭" else kind
            notice = f"{time.strftime('%H:%M:%S')} · {label} · 主目录仍共享"
            if kind == "本次读取已释放":
                notice += " · 答复请在网页核对"
            self.activity.configure(text=notice)
        elif kind in ("任务已打开", "未完成", "批读未完成", "本机错误", "本机已撤销主目录"):
            self.activity.configure(text=name)
