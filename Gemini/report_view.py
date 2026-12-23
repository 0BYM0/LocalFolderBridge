"""Display only the current gate's response records. No independent history or timer."""

from tkinter import font, ttk
import tkinter as tk


_COLUMNS = (
    ("time", "时间", 65), ("action", "操作", 95), ("path", "文件 / 目录", 126),
    ("summary", "结果", 154), ("risk", "需留意", 88),
)


def _fit(face, text, width, *, tail=False):
    """Clip to actual font metrics. Preserve the file extension and end of long names."""
    text = text.replace("\n", " ").replace("\r", " ").replace("\t", " ")
    if face.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        value = "…" + text[-mid:] if tail else text[:mid] + "…"
        if face.measure(value) <= width:
            lo = mid
        else:
            hi = mid - 1
    return "…" + text[len(text) - lo:] if tail else text[:lo] + "…"


class ReportView:
    def __init__(self, ui, bar, container, fallback):
        self.ui, self.fallback = ui, fallback
        self.records = ()
        self.popup = None
        self.face = font.Font(ui.root, font=ui.font(12))
        style = ttk.Style(ui.root)
        style.configure("Report.Treeview", font=self.face,
                        rowheight=max(ui.px(21), self.face.metrics("linespace") + 3))
        style.configure("Report.Treeview.Heading", font=ui.font(12, True))
        self.button = ui.link(bar, "查看明细", self.open)
        self.button.configure(takefocus=True, highlightthickness=1, highlightcolor=self.button["fg"],
                              state="disabled")
        self.button.pack(side="left", padx=ui.px(10))
        self.tree = self._table(container, 2)
        self.tree.bind("<Return>", lambda _: self.open_selected())
        self.tree.bind("<Double-1>", lambda e: self.open(self.tree.identify_row(e.y)))

    def _table(self, parent, height):
        frame = self.ui.frame(parent)
        bar = tk.Scrollbar(frame)
        bar.pack(side="right", fill="y")
        tree = ttk.Treeview(
            frame, style="Report.Treeview", show="headings", height=height, selectmode="browse",
            takefocus=True, columns=[name for name, _, _ in _COLUMNS], yscrollcommand=bar.set,
        )
        tree.pack(fill="both", expand=True)
        bar.configure(command=tree.yview)
        for name, label, width in _COLUMNS:
            tree.heading(name, text=label, anchor="w")
            tree.column(name, width=self.ui.px(width), stretch=name in ("summary", "path"))
        return tree

    def _values(self, row):
        name = row["path"].replace("\\", "/").rstrip("/") or "未保留路径"
        if name == ".":
            name = "当前目录"
        width = self.ui.px(_COLUMNS[2][2] - 10)
        if "/" in name and self.face.measure(name) > width:
            folder, _, filename = name.rpartition("/")
            room = width - self.face.measure("/" + filename)
            name = (_fit(self.face, folder, room) + "/" + filename
                    if room >= self.face.measure("…") else filename)
        risk = row["risk"] or ("待补读" if row["priority"] == 1 else "—")
        if row["priority"] == 0:
            risk = row["status"]
        fields = (row["time"], row["action"], name, row["summary"] or row["status"], risk)
        return tuple(_fit(self.face, text, self.ui.px(width - 10), tail=key == "path")
                     for (key, _, width), text in zip(_COLUMNS, fields))

    def _fill(self, tree, rows, selected=None):
        old = tree.selection()
        # ReportBook assigns an immutable id to each finalized record. Reuse unchanged
        # rows so a new operation doesn't remeasure two tables of long paths.
        ids = [str(row["id"]) for row in rows]
        removed = set(tree.get_children()).difference(ids)
        if removed:
            tree.delete(*removed)
        for key, row in zip(ids, rows):
            if not tree.exists(key):
                tree.insert("", "end", iid=key, values=self._values(row))
        tree.set_children("", *ids)
        key = selected or (old[0] if old else "")
        if not key or not tree.exists(key):
            key = str(rows[0]["id"]) if rows else ""
        if key:
            tree.selection_set(key)
            tree.focus(key)
            if selected:
                tree.see(key)

    def reset(self):
        self.close()
        if self.records:
            self.records = ()
            self.tree.delete(*self.tree.get_children())
            self.tree.master.pack_forget()
            self.fallback.pack(fill="both", expand=True)
            self.button.configure(state="disabled")

    def refresh(self):
        conn = self.ui.connection
        stop = getattr(conn, "stop_event", None)
        if not conn or not conn.connected.is_set() or stop is None or stop.is_set():
            self.reset()
            return
        records = conn.server.gate.reports()
        if not isinstance(records, tuple) or not records:
            self.reset()
            return
        if records == self.records:
            return
        self.records = records
        self.button.configure(state="normal")
        self.fallback.pack_forget()
        self.tree.master.pack(fill="both", expand=True)
        self._fill(self.tree, records)
        if self.popup:
            self._filter()

    def open_selected(self):
        selected = self.tree.selection()
        if selected:
            self.open(selected[0])

    def open(self, selected=None):
        self.refresh()
        if not self.records or (selected is not None and (not selected or not self.tree.exists(selected))):
            return
        if not self.popup:
            ui, p = self.ui, self.ui.px
            self.popup, page = ui.window("本次连接 · 操作明细", 694, 526)
            self.popup.protocol("WM_DELETE_WINDOW", self.close)
            self.popup.bind("<Escape>", lambda _: self.close())
            bar = ui.frame(page)
            bar.pack(fill="x")
            self.root_filter = self._choice(bar, "主目录", 24)
            self.task_filter = self._choice(bar, "任务", 12)
            ui.link(bar, "关闭", self.close).pack(side="right")
            ui.label(page, "最多保留 100 条，优先列出未返回、待补读和需核对的操作。用方向键选择记录。",
                     12).pack(anchor="w", pady=p(7))
            self.table = self._table(page, 7)
            self.table.master.pack(fill="both", expand=True)
            self.table.bind("<<TreeviewSelect>>", self._detail)
            box = ui.frame(page)
            box.pack(fill="both", expand=True, pady=(p(10), 0))
            scroll = tk.Scrollbar(box)
            scroll.pack(side="right", fill="y")
            self.body = tk.Text(box, height=8, width=1, wrap="char", bd=0, font=ui.font(13),
                                state="disabled", takefocus=True, exportselection=False,
                                yscrollcommand=scroll.set)
            self.body.pack(fill="both", expand=True)
            scroll.configure(command=self.body.yview)
            self.table.bind("<Return>", lambda _: self.body.focus_set())
            self.body.bind("<Tab>", lambda _: self._navigate(True))
            self.body.bind("<Shift-Tab>", lambda _: self._navigate(False))
            self.roots = self.tasks = ()
        self._filter(selected, clear=True)
        self.table.focus_set()

    def _navigate(self, forward):
        target = self.body.tk_focusNext() if forward else self.body.tk_focusPrev()
        if target:
            target.focus_set()
        return "break"

    def _choice(self, bar, label, width):
        self.ui.label(bar, label, 13).pack(side="left")
        combo = ttk.Combobox(bar, state="readonly", font=self.ui.font(13), width=width)
        combo.pack(side="left", padx=self.ui.px(7))
        combo.bind("<<ComboboxSelected>>", lambda _: self._filter())
        return combo

    def _filter(self, selected=None, *, clear=False):
        if not self.popup:
            return

        def choose(combo, values, previous, title):
            index = combo.current()
            old = previous[index - 1] if 0 < index <= len(previous) and not clear else None
            if values != previous or not combo["values"]:
                labels = [title]
                for i, value in enumerate(values, 1):
                    if combo is self.root_filter:
                        value = f"{i} · " + _fit(self.face, value, self.ui.px(127), tail=True)
                    labels.append(value)
                combo.configure(values=labels)
            if old not in values:
                old = None
            combo.current(values.index(old) + 1 if old else 0)
            return old

        roots = tuple(dict.fromkeys(r["root"] for r in self.records if r["root"]))
        root = choose(self.root_filter, roots, self.roots, "全部主目录")
        self.roots = roots
        rows = [r for r in self.records if not root or r["root"] == root]
        tasks = tuple(dict.fromkeys(r["task"] for r in rows if r["task"]))
        task = choose(self.task_filter, tasks, self.tasks, "全部任务")
        self.tasks = tasks
        if task:
            rows = [r for r in rows if r["task"] == task]
        self._fill(self.table, sorted(rows, key=lambda r: r["priority"]), selected)
        self._detail()

    def _detail(self, event=None):
        if not self.popup:
            return
        keys = self.table.selection()
        row = next((r for r in self.records if str(r["id"]) in keys), None)
        if not row:
            self._show_detail("")
            return
        lines = [f'{row["time"]}  ·  {row["action"]}  ·  {row["task"]}  ·  {row["status"]}']
        if row["status"] == "已交给本机传输层":
            lines.append("本机无法确认网页是否已收到结果、生成回答或保存对话。")
        lines.append(row["summary"])
        if row["risk"] and row["risk"] != row["summary"]:
            lines.append(row["risk"])
        if row["root"]:
            lines.append(f'主目录　{row["root"]}')
        lines.append(f'相对路径　{row["path"]}' if row["path"] else "本次操作未保留路径")
        lines.extend(line for line in row["detail"].splitlines()
                     if line not in (row["summary"], row["risk"]))
        self._show_detail("\n".join(lines))

    def _show_detail(self, text):
        if self.body.get("1.0", "end-1c") != text:
            self.body.configure(state="normal")
            self.body.delete("1.0", "end")
            self.body.insert("1.0", text)
            self.body.configure(state="disabled")
            self.body.yview_moveto(0)

    def close(self):
        if self.popup:
            self.popup.destroy()
            self.popup = self.table = self.body = self.root_filter = self.task_filter = None
            self.roots = self.tasks = ()
