"""Read-only specimen browser. Never join independent transmissions by barcode."""
import json
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import ttk


@dataclass
class Result:
    code: str
    name: str
    value: str
    unit: str = ""
    flag: str = ""
    status: str = ""

    @property
    def marked(self):
        return str(self.flag or "").strip().upper() not in ("", "N", "NORMAL", "-")


@dataclass
class Report:
    key: tuple
    sample: str
    received: str
    note: str = ""
    items: list = field(default_factory=list)


def components(value):
    return " / ".join(x.strip() for x in str(value or "").split("^") if x.strip())


def decode(message, kind, seq):
    stamp = message.get("received_at", "")
    key = (seq, stamp)
    if kind == "kube":
        for i, specimen in enumerate(message.get("specimens", [])):
            report = Report((*key, i), specimen.get("specimen_id"), stamp,
                            "病歷號 " + (specimen.get("patient_id") or "—"))
            for test in specimen.get("tests", []):
                report.items.append(Result(test.get("test_identifier"), test.get("test_name"),
                                           test.get("value"), test.get("unit"),
                                           test.get("abnormal_flags"), test.get("result_status")))
            yield report
    elif kind == "mini":
        f = message["fields"]
        report = Report(key, f.get("ci"), stamp, "完成 " + f.get("td", "") + " " + f.get("tt", ""))
        value = " / ".join(x for x in (f.get("ql"), f.get("qn")) if x)
        report.items.append(Result(f.get("rt"), f.get("rn"), value,
                                   status="稀釋 " + f["qd"] if f.get("qd") else ""))
        yield report
    elif kind == "afias":
        report = Report((message["id"], stamp), message["sample"], stamp,
                        f"序號 {message['id']}　訊息時間 {message['time']}")
        for x in message["items"]:
            report.items.append(Result("", x["name"], x["value"], x["unit"], x["flag"], x["status"]))
        yield report
    else:
        report = None
        for i, record in enumerate(message.get("records", [])):
            if record.get("type") == "O":
                if report is not None:
                    yield report
                sample = str(record.get("sample_id") or "").strip()
                note = ""
                if kind == "ha":
                    sample = sample.split("^")[0].rstrip("-").strip()
                    error = record.get("additional_comment", "").split("^")[0].strip()
                    if error.strip("0"):
                        note = "儀器錯誤碼 " + error
                report = Report((*key, i), sample if sample.strip("-") else "", stamp, note)
            elif record.get("type") == "R":
                if report is None:
                    report = Report((*key, i), "", stamp)
                parts = [x.strip() for x in record.get("item", "").split("^") if x.strip()]
                name = parts[-1] if parts else ""
                report.items.append(Result(" / ".join(parts[:-1]), name,
                                           components(record.get("value")), components(record.get("unit")),
                                           record.get("flag"), record.get("status")))
        if report is not None:
            yield report


class ReportView(ttk.Frame):
    def __init__(self, parent, kind, count=None):
        super().__init__(parent)
        self.kind, self.count = kind, count
        self.reports = []
        self.current = None
        self.query = tk.StringVar(self)
        self.only = tk.BooleanVar(self)
        self.priority = tk.BooleanVar(self, True)
        style = ttk.Style(self)
        style.configure("Lab.Treeview", rowheight=30, font=("Microsoft JhengHei UI", 10),
                        background="white", fieldbackground="white", foreground="#19344b")
        style.configure("Lab.Treeview.Heading", background="#23658c", foreground="white",
                        font=("Microsoft JhengHei UI", 10, "bold"), padding=5)
        style.map("Lab.Treeview", background=[("selected", "#cde8fa")],
                  foreground=[("selected", "#123d63")])
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(2, 8))
        label = "本頁識別碼（待核對）" if kind == "afias" else "檢體條碼"
        ttk.Label(bar, text=label).pack(side="left")
        ttk.Entry(bar, textvariable=self.query, width=19).pack(side="left", padx=6)
        ttk.Button(bar, text="清除", command=lambda: self.query.set("")).pack(side="left")
        self.total = ttk.Label(bar)
        self.total.pack(side="left", padx=10)
        if kind != "mini":
            for title, var in (("只看異常旗標", self.only), ("異常優先", self.priority)):
                ttk.Checkbutton(bar, text=title, variable=var, command=self.show).pack(side="right", padx=5)
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=4)
        self.list_title = ttk.Label(left, text="檢體清單", padding=6)
        self.list_title.pack(fill="x")
        self.title = ttk.Label(right, padding=6, foreground="#125781", width=1)
        self.title.pack(fill="x")
        self.samples = self.table(left, [("識別碼" if kind == "afias" else "檢體條碼", 126),
                                         ("接收時間", 158), ("旗標", 48)])
        self.results = self.table(right, [("代碼", 76), ("檢驗項目", 146), ("本次結果", 140),
                                          ("單位", 84), ("旗標", 68), ("狀態 / 備註", 108)])
        self.samples.bind("<<TreeviewSelect>>", self.show)
        self.query.trace_add("write", lambda *_: self.refresh())

    def table(self, parent, columns):
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        tree = ttk.Treeview(box, columns=[c for c, _ in columns], show="headings",
                            selectmode="browse", style="Lab.Treeview", height=5)
        for col, width in columns:
            tree.heading(col, text=col)
            tree.column(col, width=width, minwidth=width, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        for axis, row, col, sticky in (("x", 1, 0, "ew"), ("y", 0, 1, "ns")):
            scroll = ttk.Scrollbar(box, orient="horizontal" if row else "vertical",
                                   command=getattr(tree, axis + "view"))
            scroll.grid(row=row, column=col, sticky=sticky)
            tree.configure(**{axis + "scrollcommand": scroll.set})
        tree.tag_configure("stripe", background="#f0f6fa")
        tree.tag_configure("marked", foreground="#a32135", background="#ffebec")
        return tree

    def load(self, path):
        reports = []
        skipped = 0
        try:
            with path.open(encoding="utf-8-sig") as source:
                for n, line in enumerate(source):
                    if not line.strip():
                        continue
                    try:
                        batch = list(decode(json.loads(line), self.kind, n))
                        reports.extend(batch)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        skipped += 1
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as exc:
            self.replace([])
            self.title.configure(text=f"讀取失敗 {exc}")
            return
        self.replace(reports[::-1])
        if skipped:
            self.list_title.configure(text=f"檢體清單　略過 {skipped} 筆格式錯誤")

    def replace(self, reports):
        self.reports = reports
        self.list_title.configure(text="檢體清單　｜　最新在上")
        if self.count is not None:
            self.count.set(f"共 {len(reports)} 份報告")
        self.refresh()

    def refresh(self):
        self.samples.delete(*self.samples.get_children())
        match = self.query.get().strip().casefold()
        target = None
        for i, report in enumerate(self.reports):
            if match not in (report.sample or "").casefold():
                continue
            flags = sum(x.marked for x in report.items)
            stamp = report.received.replace("T", " ")[:19]
            iid = self.samples.insert("", "end", iid=str(i),
                                      values=(report.sample or "未提供", stamp, flags or "—"),
                                      tags=("marked" if flags or report.note.startswith("儀器錯誤") else
                                            "stripe" if i % 2 else "",))
            if report.key == self.current or target is None:
                target = iid
        self.total.configure(text=f"顯示 {len(self.samples.get_children())} 份")
        if target is not None:
            self.samples.selection_set(target)
            self.samples.see(target)
        self.show()

    def show(self, event=None):
        self.results.delete(*self.results.get_children())
        selected = self.samples.selection()
        if not selected:
            self.title.configure(text="沒有符合的報告")
            return
        report = self.reports[int(selected[0])]
        self.current = report.key
        rows = [x for x in report.items if not self.only.get() or x.marked]
        if self.priority.get():
            rows.sort(key=lambda x: not x.marked)
        summary = f"{report.sample or '未提供'}　{report.note}　共 {len(report.items)} 項"
        if self.kind != "mini":
            summary += f"　異常旗標 {sum(x.marked for x in report.items)} 項"
        self.title.configure(text=summary)
        for i, x in enumerate(rows):
            values = (x.code, x.name, x.value, x.unit, x.flag, x.status)
            self.results.insert("", "end", values=tuple(v if v not in ("", None) else "—" for v in values),
                                tags=("marked" if x.marked else "stripe" if i % 2 else "",))
