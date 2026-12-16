"""Read-only specimen browser. Never join independent transmissions by barcode."""
import json
import tkinter as tk
from dataclasses import dataclass, field, replace
from tkinter import ttk, font as tkfont


@dataclass
class Result:
    code: str
    name: str
    value: str
    unit: str = ""
    flag: str = ""
    status: str = ""
    peak_time: str = ""
    peak_area: str = ""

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


HA_FIELDS = {
    "ValueHbA1c": "HbA1c", "ValueIFCC": "IFCC", "ValueHbF": "HbF",
    "AreaTotal": "AreaTotal", "PeakHbA1ab": "HbA1ab", "PeakHbF": "HbF",
    "PeakLA1c": "LA1c", "PeakSA1c": "SA1c", "PeakA0": "A0",
}


def ha_display(report):
    """Project a report into display order without changing received records."""
    items = []
    for key, label in HA_FIELDS.items():
        for row in report.items:
            if row.name != key:
                continue
            if key.startswith("Peak"):
                items.append(replace(row, name=label, value="", unit=""))
            else:
                items.append(replace(row, name=label))
    hidden = sum(row.marked for row in report.items if row.name not in HA_FIELDS)
    note = report.note
    if hidden:
        note = f"{note}　另有 {hidden} 筆未列出的異常旗標，請核對儀器".strip()
    return replace(report, items=items, note=note)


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
                # Preserve empty ASTM components so a ratio never shifts into Area.
                peak_time = peak_area = ""
                if kind == "ha" and name.startswith("Peak"):
                    fields = str(record.get("value") or "").split("^")
                    peak_time, peak_area = (x.strip() for x in (fields + ["", ""])[:2])
                report.items.append(Result(" / ".join(parts[:-1]), name,
                                           components(record.get("value")), components(record.get("unit")),
                                           record.get("flag"), record.get("status"), peak_time, peak_area))
        if report is not None:
            yield report


NAVY, INK, MUTED = "#102e48", "#19344b", "#546e85"
BLUE, TEAL, RED = "#105f9b", "#087769", "#ad313c"
LINE, BG, WHITE = "#d5e2eb", "#eef3f7", "#ffffff"
FONT = "Microsoft JhengHei UI"


def header(parent, model):
    root = parent.winfo_toplevel()
    root.geometry(f"{min(1380, root.winfo_screenwidth()-42)}x{min(870, root.winfo_screenheight()-92)}")
    parent.configure(padding=0)
    style = ttk.Style(parent)
    style.configure("TFrame", background=BG)
    style.configure("TButton", font=(FONT, 10, "bold"), padding=(12, 7),
                    borderwidth=0, background=WHITE, foreground=INK)
    style.map("TButton", background=[("active", "#e2f1ff")], foreground=[("disabled", "#8397a8")])
    for name in ("Accent.TButton", "Start.TButton"):
        style.configure(name, background="#167c72", foreground=WHITE)
        style.map(name, background=[("disabled", "#547583"), ("active", "#106a62")],
                  foreground=[("disabled", "#dbe8ef")])
    style.configure("Status.TLabel", background=WHITE, foreground=MUTED, font=(FONT, 10, "bold"))
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(15, 8, 0, 0))
    style.configure("TNotebook.Tab", background=BG, foreground=MUTED, borderwidth=0,
                    font=(FONT, 11, "bold"), padding=(20, 7), expand=(0, 0, 0, 0))
    style.map("TNotebook.Tab", padding=[("selected", (20, 7))], expand=[("selected", (0, 0, 0, 0))], background=[("selected", "#23658c")],
              foreground=[("selected", WHITE)])
    style.map("TCombobox", fieldbackground=[("readonly", WHITE)], foreground=[("readonly", INK)])
    for direction in ("Vertical", "Horizontal"):
        style.layout(direction+".TScrollbar", [(direction+".Scrollbar.trough",
                     {"sticky": "nswe", "children": [(direction+".Scrollbar.thumb",
                      {"sticky": "nswe", "expand": True})]})])
    style.configure("TScrollbar", arrowsize=10, gripcount=0, lightcolor="#cbdce8", darkcolor="#cbdce8", bordercolor=BG, background="#cedce6", troughcolor="#f5f8fa",
                    borderwidth=0, relief="flat")
    bar = tk.Frame(parent, bg=NAVY, padx=18, pady=12)
    bar.pack(fill="x")
    icon = tk.Canvas(bar, width=32, height=32, bg=NAVY, highlightthickness=0)
    icon.pack(side="left", padx=(0, 12))
    icon.create_rectangle(2, 2, 30, 30, outline="#73d6cb", width=2)
    icon.create_line(6, 17, 11, 17, 14, 8, 18, 24, 21, 14, 26, 14,
                     width=2, fill="#73d6cb", joinstyle="round")
    tk.Label(bar, text=model, bg=NAVY, fg=WHITE, font=(FONT, 16, "bold")).pack(side="left")
    tk.Label(bar, text="  /  檢驗報告", bg=NAVY, fg="#c7e0ef", font=(FONT, 12, "bold")).pack(side="left")
    return bar


def label(parent, text="", color=INK, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, fg=color, bg=WHITE, anchor="w", bd=0,
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


def badge(canvas, x, y, value, fg, bg, font):
    width = font.measure(value) + 20
    height = font.metrics("linespace") + 6
    canvas.create_line(x+6, y, x+width-6, y, fill=bg, width=height, capstyle="round")
    canvas.create_text(x+width/2, y, text=value, fill=fg, font=font)
    return width


class ReportView(ttk.Frame):
    def __init__(self, parent, kind, count=None):
        super().__init__(parent, padding=(14, 10, 14, 12))
        self.kind, self.count = kind, count
        self.reports, self.visible, self.rows = [], [], []
        self.current = self.selected = None
        self.query = tk.StringVar(self)
        self.date = tk.StringVar(self, "全部日期")
        self.only = tk.BooleanVar(self)
        self.priority = tk.BooleanVar(self, kind != "ha")
        self.regular, self.bold, self.small, self.heavy = [
            tkfont.Font(self, family=FONT, size=size, weight=weight)
            for size, weight in ((11, "normal"), (11, "bold"), (10, "normal"), (10, "bold"))]
        self.rh = max(38, self.bold.metrics("linespace")+16)
        self.ch = max(75, self.rh*2)
        bar = tk.Frame(self, bg=WHITE, padx=14, pady=10, highlightbackground=LINE, highlightthickness=1)
        bar.pack(fill="x", pady=(0, 12))
        label(bar, "接收日期", MUTED, bold=True).pack(side="left")
        self.dates = ttk.Combobox(bar, width=12, textvariable=self.date, state="readonly", font=self.small)
        self.dates.pack(side="left", padx=(8, 18), ipady=4)
        label(bar, "本頁識別碼" if kind == "afias" else "檢體條碼", MUTED, bold=True).pack(side="left")
        entry = tk.Entry(bar, textvariable=self.query, font=self.regular, width=16, relief="flat",
                         highlightthickness=1, highlightbackground="#b7cbdc", highlightcolor=BLUE, fg=INK)
        entry.pack(side="left", padx=8, ipady=5)
        self.winfo_toplevel().bind("<Control-f>", lambda e: entry.focus_set(), add="+")
        tk.Button(bar, text="清除", font=self.heavy, command=self.reset, bg="#eaf2f8", fg=BLUE,
                  relief="flat", padx=12, pady=4, cursor="hand2").pack(side="left")
        if kind != "mini":
            for title, var in (("只看異常", self.only), ("異常優先", self.priority)):
                tk.Checkbutton(bar, text=title, variable=var, indicatoron=False, cursor="hand2",
                               bg="#f3f6fa", selectcolor="#ccece6", activebackground="#dbeef4",
                               fg="#105e59", font=self.heavy, bd=0, padx=12, pady=6,
                               command=self.show).pack(side="right", padx=(6, 0))
        panes = tk.PanedWindow(self, orient="horizontal", bg=BG, bd=0, sashwidth=12, relief="flat")
        panes.pack(fill="both", expand=True)
        left, right = [tk.Frame(panes, bg=WHITE, highlightbackground=LINE, highlightthickness=1)
                       for _ in range(2)]
        panes.add(left, minsize=205, width=310, stretch="never")
        panes.add(right, minsize=360, stretch="always")
        lh = tk.Frame(left, bg=WHITE, padx=14, pady=14)
        lh.pack(fill="x")
        self.list_title = label(lh, "檢體清單", size=12, bold=True)
        self.list_title.pack(side="left")
        self.total = label(lh, color=BLUE, bold=True)
        self.total.pack(side="right")
        self.warning = label(left, color=RED, bold=True)

        self.cards = tk.Canvas(left, bg=WHITE, highlightthickness=0, width=1, height=1,
                               cursor="hand2", takefocus=True, yscrollincrement=1)
        self.scroll(self.cards, self.paint_cards)
        self.cards.pack(fill="both", expand=True)
        self.cards.bind("<Button-1>", self.pick)
        for seq, delta in (("<Down>", 1), ("<Up>", -1), ("<Home>", -10**9), ("<End>", 10**9)):
            self.cards.bind(seq, lambda e, n=delta: self.select((self.selected or 0)+n))
        head = tk.Frame(right, bg=WHITE, padx=15, pady=10)
        head.pack(fill="x")
        self.summary = label(head, color=TEAL, bold=True, padx=10, pady=5)
        self.summary.pack(side="right", padx=(6, 0))
        self.title = label(head, "檢驗結果", size=14, bold=True, width=1, justify="left")
        self.title.pack(side="left", expand=True, fill="x")
        self.title.bind("<Configure>", lambda e: self.title.configure(wraplength=max(110, e.width-10)))
        self.note = label(right, color=MUTED, padx=15, pady=4, justify="left")
        self.note.pack(fill="x")
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(e.width-34, 100)))
        self.columns = tk.Canvas(right, height=self.rh, bg="#23658c", highlightthickness=0, width=1)
        self.columns.pack(fill="x", padx=(0, 10))
        self.gridbody = tk.Canvas(right, yscrollincrement=self.rh, bg=WHITE, highlightthickness=0, height=1, width=1)
        self.xbar = ttk.Scrollbar(right, orient="horizontal", command=self.xview)

        self.gridbody.configure(xscrollcommand=self.xbar.set)
        self.scroll(self.gridbody)
        self.gridbody.pack(fill="both", expand=True)
        self.gridbody.bind("<Configure>", self.paint_rows)
        self.gridbody.bind("<Shift-MouseWheel>", lambda e: self.xview("scroll", -1 if e.delta>0 else 1, "units"))
        self.query.trace_add("write", lambda *_: self.refresh())
        self.date.trace_add("write", lambda *_: self.refresh())
        self.replace([])

    def xview(self, *args):
        self.gridbody.xview(*args)
        self.columns.xview_moveto(self.gridbody.xview()[0])

    def scroll(self, canvas, paint=None):
        bar = ttk.Scrollbar(canvas.master, orient="vertical", command=canvas.yview)
        bar.pack(side="right", fill="y")
        def sync(a, b):
            bar.set(a, b)
            if paint:
                paint()
        canvas.configure(yscrollcommand=sync)
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(
            (-1 if e.delta > 0 else 1) * (self.ch if paint else 2), "units"))
        if paint:
            canvas.bind("<Configure>", lambda e: paint())

    def reset(self):
        self.query.set("")
        self.date.set("全部日期")
        self.only.set(False)
        self.show()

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
            self.warning.pack(side="bottom", fill="x", before=self.cards)
            self.warning.configure(text=f"  略過 {skipped} 筆格式錯誤")

    def replace(self, reports):
        if self.kind == "ha":
            reports = [ha_display(report) for report in reports]
        self.reports = reports
        self.warning.pack_forget()
        dates = sorted({r.received[:10] for r in reports if r.received}, reverse=True)
        self.dates.configure(values=["全部日期", *dates])
        if self.count is not None:
            self.count.set(f"共 {len(reports)} 份報告")
        self.refresh()

    def refresh(self):
        match = self.query.get().strip().casefold()
        date = self.date.get()
        self.visible = [r for r in self.reports if match in (r.sample or "").casefold()
                        and (date == "全部日期" or r.received.startswith(date))]
        self.total.configure(text=f"{len(self.visible)} 份")
        self.cards.configure(scrollregion=(0, 0, 1, len(self.visible)*self.ch))
        self.select(next((i for i, r in enumerate(self.visible) if r.key == self.current), 0))

    def pick(self, event):
        self.cards.focus_set()
        i = int(self.cards.canvasy(event.y)//self.ch)
        if 0 <= i < len(self.visible):
            self.select(i)

    def select(self, index):
        self.selected = None
        if self.visible:
            i = self.selected = min(max(0, index), len(self.visible)-1)
            self.current = self.visible[i].key
            top, h = self.cards.canvasy(0), self.cards.winfo_height()
            if i*self.ch < top or (i+1)*self.ch > top+h:
                self.cards.yview_moveto(i/len(self.visible))
        self.paint_cards()
        self.show()

    def paint_cards(self):
        c = self.cards
        c.delete("all")
        w, h = c.winfo_width(), self.ch
        start = max(0, int(c.canvasy(0)//h))
        for i in range(start, min(len(self.visible), start+c.winfo_height()//h+2)):
            r, y, chosen = self.visible[i], i*h, i == self.selected
            c.create_rectangle(0, y, w, y+h, fill="#e5f2ff" if chosen else WHITE, outline="")
            c.create_line(0, y, w, y, fill=LINE)
            if chosen:
                c.create_rectangle(0, y, 4, y+h, fill="#146ab6", outline="")
            count = sum(x.marked for x in r.items)
            error = r.note.startswith("儀器錯誤")
            if "未列出的異常旗標" in r.note:
                error, tag = True, "需核對"
            else:
                tag = "錯誤碼" if error else f"旗標 {count}" if count else f"{len(r.items)} 項"
            x = w-self.heavy.measure(tag)-35
            badge(c, x, y+h*.33, tag, RED if count or error else MUTED,
                  "#ffe5e7" if count or error else "#eef3f7", self.heavy)
            sample = r.sample or "未提供"
            if self.bold.measure(sample)>x-25:
                while sample and self.bold.measure(sample+"…")>x-25:
                    sample = sample[:-1]
                sample += "…"
            c.create_text(15, y+h*.33, anchor="w", text=sample, font=self.bold, fill=BLUE if chosen else INK)
            c.create_text(15, y+h*.71, anchor="w", text=r.received[:19].replace("T", "  "),
                          font=self.small, fill=MUTED)

    def show(self):
        self.rows = []
        if self.selected is None:
            self.title.configure(text="檢驗結果")
            self.summary.configure(text="", bg=WHITE)
            self.note.configure(text="尚未收到報告" if not self.reports else "查無符合條件的檢體", fg=MUTED)
        else:
            report = self.visible[self.selected]
            count = sum(x.marked for x in report.items)
            self.rows = [x for x in report.items if not self.only.get() or x.marked]
            if self.priority.get():
                self.rows.sort(key=lambda x: not x.marked)
            self.title.configure(text=report.sample or "未提供")
            summary = f"共 {len(report.items)} 項"
            if self.kind != "mini":
                summary += f"　異常旗標 {count}"
            self.summary.configure(text=summary, fg=RED if count else TEAL,
                                   bg="#ffe9eb" if count else "#e1f5ee")
            desc = "　".join(x for x in (report.received[:19].replace("T", " "), report.note) if x)
            self.note.configure(text=desc, fg=RED if (report.note.startswith("儀器錯誤") or "未列出的異常旗標" in report.note) else MUTED)
        self.gridbody.yview_moveto(0)
        self.xview("moveto", 0)
        self.paint_rows()

    def paint_rows(self, event=None):
        c, header = self.gridbody, self.columns
        for canvas in (c, header):
            canvas.delete("all")
        headings = ["代碼", "檢驗項目", "本次結果", "單位", "旗標", "狀態 / 備註"]
        data = [[str(v) if v not in (None, "") else "—"
                 for v in (x.code, x.name, x.value, x.unit, x.flag, x.status)] for x in self.rows]
        indices = [i for i in range(6) if i in (1, 2) or any(row[i] != "—" for row in data)
                   or (i in (3, 4) and self.kind != "mini")]
        if self.kind == "ha":
            headings.extend(["Time", "Area"])
            for row, result in zip(data, self.rows):
                row.extend([result.peak_time or "—", result.peak_area or "—"])
            after_unit = indices.index(3) + 1
            indices[after_unit:after_unit] = [6, 7]
        widths = [max([self.heavy.measure(headings[i])+30, [76, 130, 120, 80, 72, 110, 76, 86][i]]
                      + [self.bold.measure(row[i])+44 for row in data]) for i in indices]
        spare = max(0, c.winfo_width()-sum(widths))
        weights = [[1, 4, 3, 1, 1, 2, 2, 2][i] for i in indices]
        widths = [w+int(spare*k/sum(weights)) for w, k in zip(widths, weights)]
        widths[-1] += max(0, c.winfo_width()-sum(widths))
        w, h = sum(widths), self.rh
        if w > c.winfo_width():
            if not self.xbar.winfo_manager():
                self.xbar.pack(side="bottom", fill="x", before=c)
        else:
            self.xbar.pack_forget()
        c.configure(scrollregion=(0, 0, w, h*len(data)))
        header.configure(scrollregion=(0, 0, w, h))
        header.xview_moveto(c.xview()[0])
        x = 0
        for i, width in zip(indices, widths):
            header.create_text(x+14, h/2, anchor="w", text=headings[i], font=self.heavy, fill=WHITE)
            x += width
        if not data:
            text = "此份報告沒有異常旗標" if self.selected is not None and self.only.get() else "目前無檢驗項目"
            c.create_text(c.winfo_width()/2, 58, text=text, fill=MUTED, font=self.regular)
        for j, row in enumerate(data):
            marked = self.rows[j].marked
            x, y = 0, j*h
            for i, width in zip(indices, widths):
                bg = WHITE if j%2 == 0 else "#f7fafc"
                color = MUTED if i in (0, 3, 5) else INK
                highlight = i in (2, 6, 7) and (self.kind != "ha" or row[i] != "—")
                if highlight:
                    bg, color = ("#fff0f1", RED) if marked else ("#eaf5ff", "#0a5189")
                c.create_rectangle(x, y, x+width, y+h, fill=bg, outline=LINE)
                if i == 4 and marked:
                    badge(c, x+15, y+h/2, row[i], RED, "#ffe1e4", self.heavy)
                else:
                    c.create_text(x+14, y+h/2, anchor="w", text=row[i], fill=color,
                                  font=self.bold if highlight else self.regular)
                x += width
