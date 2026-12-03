"""HA-8180V RS-232C receiver based on ARKRAY HA-8180-B-55A-0006."""
from __future__ import annotations

import json
import logging
import queue
import re
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk


STX, ETX, ETB = 0x02, 0x03, 0x17
ENQ, ACK, NAK, EOT = b"\x05", b"\x06", b"\x15", b"\x04"
FRAME_BOUNDARY = re.compile(rb"[\x02\x04\x05]")  # STX, EOT, ENQ
BAUDRATES = (300, 600, 1200, 2400, 4800, 9600, 19200)
QUERY_FRAME_ATTEMPTS = 6
REPORT_DIR = Path("04_資料") / "received"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def report_directories(app_path: Path) -> tuple[Path, Path]:
    project_dir = app_path.resolve().parent.parent
    return project_dir / REPORT_DIR, project_dir.parent / REPORT_DIR


def report_timestamp(message: dict) -> float:
    try:
        return datetime.fromisoformat(message.get("received_at", "")).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return float("-inf")


def load_report_history(current: Path, legacy: Path) -> tuple[list[tuple[str, dict]], list[str]]:
    messages = []
    errors = []
    seen_paths = set()
    for source, directory in (("legacy", legacy), ("current", current)):
        path = directory / "results.jsonl"
        try:
            resolved_path = path.resolve()
            if resolved_path in seen_paths:
                continue
            with path.open("rb") as stream:
                seen_paths.add(resolved_path)
                for line_number, line in enumerate(stream):
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict) or not isinstance(message.get("received_at"), str):
                        continue
                    records = message.get("records")
                    if not isinstance(records, list) or any(
                        not isinstance(record, dict) or not isinstance(record.get("type"), str)
                        for record in records
                    ):
                        continue
                    messages.append((f"{source}:{line_number}", message))
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError) as exc:
            errors.append(f"讀取檢體報告失敗（{path}）：{exc}")
    messages.reverse()
    messages.sort(key=lambda entry: report_timestamp(entry[1]), reverse=True)
    return messages, errors


def log_raw(path: Path, direction: str, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"{now_iso()} {direction} {data.hex(' ')}\n")


def parse_record(raw: bytes) -> dict:
    fields = raw.decode("ascii", errors="replace").split("|")
    kind = fields[0] if fields else ""
    item = fields[2] if len(fields) > 2 else ""
    result = {"type": kind, "fields": fields, "raw": raw.decode("ascii", errors="replace")}
    if kind == "H":
        sender = fields[4].split("^") if len(fields) > 4 else []
        result.update({"device": sender[0] if sender else "", "serial_number": sender[1].strip() if len(sender) > 1 else "", "version": sender[2].strip() if len(sender) > 2 else "", "communication_time": fields[13].strip() if len(fields) > 13 else ""})
    elif kind == "Q":
        result.update({"sample_id": fields[2] if len(fields) > 2 else "", "query_code": fields[12] if len(fields) > 12 else ""})
    elif kind == "O":
        result.update({"sample_id": fields[2] if len(fields) > 2 else "", "measurement_number": fields[3] if len(fields) > 3 else "", "measurement_item": item, "priority": fields[5] if len(fields) > 5 else "", "sample_type": fields[15] if len(fields) > 15 else "", "additional_comment": fields[19] if len(fields) > 19 else ""})
    elif kind == "R":
        result.update({"sequence": fields[1] if len(fields) > 1 else "", "item": item, "value": fields[3] if len(fields) > 3 else "", "unit": fields[4] if len(fields) > 4 else "", "flag": fields[6] if len(fields) > 6 else "", "status": fields[8] if len(fields) > 8 else "", "measurement_time": fields[11] if len(fields) > 11 else ""})
    elif kind == "L":
        result.update({"sequence": fields[1] if len(fields) > 1 else "", "end_code": fields[2] if len(fields) > 2 else ""})
    return result


def checksum_ok(frame: bytes) -> bool:
    if len(frame) < 8 or frame[0] != STX or frame[-2:] != b"\r\n" or frame[-5] not in (ETB, ETX):
        return False
    try:
        return sum(frame[1:-4]) % 256 == int(frame[-4:-2].decode("ascii"), 16)
    except (UnicodeDecodeError, ValueError):
        return False


def make_frame(data: bytes, number: int, last: bool = False) -> bytes:
    terminator = bytes([ETX if last else ETB])
    body = bytes([ord(str(number % 8))]) + data + terminator
    check = f"{sum(body) % 256:02X}".encode("ascii")
    return bytes([STX]) + body + check + b"\r\n"


def frame_records(records: list[bytes]) -> list[bytes]:
    # Each HA-8180 record fits in one frame. Keep frames below the 240-byte limit.
    frames = []
    for index, record in enumerate(records):
        data = record + b"\r"
        if len(data) > 240:
            raise ValueError("回覆資料超過 HA-8180 每框 240 bytes 限制。")
        frames.append(make_frame(data, index + 1, last=index == len(records) - 1))
    return frames


class ResultWriter:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)

    def save(self, records: list[dict]) -> None:
        message = {"received_at": now_iso(), "records": records}
        line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        with (self.folder / "results.jsonl").open("a+b") as stream:
            if stream.tell():
                stream.seek(-1, 2)
                if stream.read(1) != b"\n":
                    line = b"\n" + line
            stream.write(line)
        report = self.format_report(message)
        with (self.folder / "reports.txt").open("a", encoding="utf-8") as stream:
            stream.write(report + "\n\n")
        logging.info("已儲存完整檢驗報告")

    @staticmethod
    def format_report(message: dict) -> str:
        records = message["records"]
        header = next((r for r in records if r["type"] == "H"), {})
        order = next((r for r in records if r["type"] == "O"), {})
        sample_id = (order.get("sample_id") or "").split("^")[0].rstrip("-").strip()
        lines = ["=" * 68, "HA-8180V 檢驗結果", f"接收時間：{message['received_at']}", f"設備：{header.get('device', '-')}  序號：{header.get('serial_number', '-')}  版本：{header.get('version', '-')}", f"檢體編號：{sample_id or '未提供'}", f"測量編號：{order.get('measurement_number') or '-'}", f"測量項目：{order.get('measurement_item') or '-'}", f"樣本類型：{order.get('sample_type') or '全血/未提供'}"]
        comment = order.get("additional_comment", "")
        if comment:
            lines.append(f"錯誤／儀器資訊：{comment}")
        lines.extend(["", "測量結果："])
        results = [r for r in records if r["type"] == "R"]
        for r in results:
            label = r.get("item", "").split("^")[-1] or "未知項目"
            value = " / ".join(x for x in r.get("value", "").split("^") if x)
            unit = " / ".join(x for x in r.get("unit", "").split("^") if x)
            flag = r.get("flag", "").strip()
            lines.append(f"  {label:<18} {value or '—'} {unit}" + (f"  [{flag}]" if flag else ""))
        if not results:
            lines.append("  （沒有測量結果記錄）")
        lines.append("=" * 68)
        return "\n".join(lines)


def read_ack(port, stop_event: threading.Event, timeout: float = 15.0) -> bytes | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stop_event.is_set():
            return None
        byte = port.read(1)
        if byte in (ACK, NAK, ENQ, EOT):
            return byte
    raise TimeoutError("等待儀器 ACK 超過 15 秒。")


def send_query_response(port, query: dict, logger_path: Path, stop_event: threading.Event) -> None:
    fields = query.get("fields", [])
    sample_id = fields[2] if len(fields) > 2 else ""
    components = sample_id.split("^")
    barcode = components[0].rstrip("-") if components else ""
    port_no = components[1] if len(components) > 1 else "0001"
    rack = components[2] if len(components) > 2 else "01"
    if not barcode:
        barcode = "NO-ID"
    if len(barcode) > 18:
        barcode = barcode[:18]
    response_id = barcode.ljust(18, "-") + f"^{port_no or '0001'}^{rack or '01'}"
    timestamp = datetime.now().strftime("%Y%m%d%H%M")
    records = [
        f"H|$^&|||HA-8180V^00000000^V01.00    |||||||||{timestamp}".encode("ascii"),
        b"P|1",
        f"O|1|{response_id}||^^^HbA1c|R||||||||||".encode("ascii"),
        b"L|1|N",
    ]
    frames = frame_records(records)
    if stop_event.is_set():
        return
    logging.info("查詢檢體 %s；回覆 HbA1c 檢驗要求", barcode)
    port.write(ENQ); log_raw(logger_path, "TX", ENQ)
    end_response = True
    try:
        answer = read_ack(port, stop_event)
        if answer is None:
            return
        log_raw(logger_path, "RX", answer)
        if answer != ACK:
            end_response = False
            logging.warning("儀器未接受回覆階段（%s）", answer.hex())
            return
        for frame in frames:
            for attempt in range(1, QUERY_FRAME_ATTEMPTS + 1):
                if stop_event.is_set():
                    return
                port.write(frame); log_raw(logger_path, "TX", frame)
                answer = read_ack(port, stop_event)
                if answer is None:
                    return
                log_raw(logger_path, "RX", answer)
                if answer == ACK:
                    break
                if answer != NAK:
                    logging.warning("儀器中止查詢回覆（%s）", answer.hex())
                    return
                logging.warning("儀器回覆 NAK，訊框 %s 第 %d 次傳送未確認", chr(frame[1]), attempt)
            else:
                logging.warning("查詢回覆訊框 %s 達到傳送上限，結束本次回覆", chr(frame[1]))
                return
    except TimeoutError as exc:
        logging.warning("查詢回覆逾時：%s", exc)
        return
    finally:
        if end_response:
            port.write(EOT); log_raw(logger_path, "TX", EOT)
    logging.info("已完成檢驗要求回覆")


def receive_serial(port_name: str, baudrate: int, output_dir: Path, stop_event: threading.Event) -> None:
    try:
        import serial
    except ImportError as exc:
        raise RuntimeError("缺少 RS-232C 元件，請執行建立桌面版。") from exc
    writer = ResultWriter(output_dir)
    logging.info("開啟 %s，%d bps、8N1", port_name, baudrate)
    with serial.Serial(port_name, baudrate, timeout=0.2, bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE) as port:
        logging.info("連線成功，等待 HA-8180V 資料")
        buffer = bytearray()
        record_buffer = bytearray()
        message_records: list[dict] = []
        expected_frame = None
        previous_frame = None
        receiving = False
        last_frame = False
        pending_query = None
        while not stop_event.is_set():
            chunk = port.read(4096)
            if not chunk:
                continue
            log_raw(output_dir / "raw-traffic.log", "RX", chunk)
            buffer.extend(chunk)
            while buffer:
                if buffer[0] == ENQ[0]:
                    del buffer[0]
                    receiving = True
                    last_frame = False
                    expected_frame = None
                    previous_frame = None
                    pending_query = None
                    record_buffer.clear()
                    message_records.clear()
                    port.write(ACK); log_raw(output_dir / "raw-traffic.log", "TX", ACK)
                    continue
                if buffer[0] == EOT[0]:
                    del buffer[0]
                    if not receiving:
                        continue
                    receiving = False
                    query, pending_query = pending_query, None
                    record_buffer.clear()
                    message_records.clear()
                    if query is not None:
                        send_query_response(port, query, output_dir / "raw-traffic.log", stop_event)
                    continue
                if buffer[0] != STX:
                    # Ignore idle noise and protocol replies not part of a frame.
                    del buffer[0]
                    continue
                frame_end = buffer.find(b"\r\n")
                boundary = FRAME_BOUNDARY.search(buffer, 1, frame_end if frame_end >= 0 else len(buffer))
                if boundary:
                    # A new control byte can follow a frame cut off before its CR/LF.
                    del buffer[:boundary.start()]
                    continue
                if frame_end < 0:
                    break
                frame = bytes(buffer[:frame_end + 2]); del buffer[:frame_end + 2]
                if not receiving:
                    continue
                if not checksum_ok(frame):
                    logging.warning("訊框 checksum 錯誤，回覆 NAK")
                    port.write(NAK); log_raw(output_dir / "raw-traffic.log", "TX", NAK)
                    continue
                if frame == previous_frame:
                    # A retransmitted frame may follow a lost ACK. Acknowledge it
                    # again, but do not duplicate its records in the saved result.
                    port.write(ACK); log_raw(output_dir / "raw-traffic.log", "TX", ACK)
                    continue
                frame_no = frame[1] - ord("0")
                if last_frame or not 0 <= frame_no < 8 or (expected_frame is not None and frame_no != expected_frame):
                    logging.warning("訊框順序異常，回覆 NAK")
                    port.write(NAK); log_raw(output_dir / "raw-traffic.log", "TX", NAK)
                    continue
                previous_frame = frame
                expected_frame = (frame_no + 1) % 8
                record_buffer.extend(frame[2:-5])
                last_frame = frame[-5] == ETX
                while True:
                    try:
                        end = record_buffer.index(0x0D)
                    except ValueError:
                        break
                    raw = bytes(record_buffer[:end]); del record_buffer[:end + 1]
                    if raw:
                        parsed = parse_record(raw)
                        message_records.append(parsed)
                        logging.info("收到 %s 記錄", parsed["type"] or "未知")
                if last_frame:
                    kinds = [record["type"] for record in message_records]
                    if record_buffer or not kinds or kinds[0] != "H" or kinds[-1] != "L":
                        logging.warning("結尾訊框未包含完整訊息")
                    elif kinds == ["H", "Q", "L"]:
                        pending_query = message_records[1]
                    elif "R" in kinds:
                        if kinds.count("O") == 1 and kinds.count("H") == kinds.count("L") == 1:
                            writer.save(message_records)
                        else:
                            logging.warning("檢驗結果的檢體歸屬不明，未儲存報告")
                port.write(ACK); log_raw(output_dir / "raw-traffic.log", "TX", ACK)
        logging.info("已停止接收")


class QueueHandler(logging.Handler):
    def __init__(self, events: queue.Queue[str]) -> None:
        super().__init__(); self.events = events

    def emit(self, record: logging.LogRecord) -> None:
        self.events.put(self.format(record))


class ReceiverApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("HA-8180V 連線程式")
        root.geometry("980x680"); root.minsize(780, 540); root.configure(bg="#f4f7fb")
        self.events: queue.Queue[str] = queue.Queue()
        self.stop_event = threading.Event(); self.worker = None
        self.port = tk.StringVar(value="COM3"); self.baudrate = tk.StringVar(value="9600")
        self.status = tk.StringVar(value="尚未連線")
        app_path = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        self.output_dir, self.legacy_output_dir = report_directories(app_path)
        style = ttk.Style(); style.theme_use("clam")
        style.configure("TFrame", background="#f4f7fb"); style.configure("Card.TFrame", background="white")
        style.configure("TLabel", background="white", foreground="#26354a", font=("Microsoft JhengHei UI", 10))
        style.configure("Title.TLabel", background="#f4f7fb", foreground="#172b4d", font=("Microsoft JhengHei UI", 16, "bold"))
        style.configure("Accent.TButton", background="#176b54", foreground="white", font=("Microsoft JhengHei UI", 10), padding=8)
        outer = ttk.Frame(root, padding=20); outer.pack(fill="both", expand=True)
        toolbar = ttk.Frame(outer); toolbar.pack(fill="x", pady=(0, 14))
        ttk.Label(toolbar, text="HA-8180V 連線程式", style="Title.TLabel").pack(side="left")
        ttk.Button(toolbar, text="開始接收", style="Accent.TButton", command=self.start).pack(side="right", padx=4)
        ttk.Button(toolbar, text="停止", command=self.stop).pack(side="right", padx=4)
        ttk.Button(toolbar, text="連線設定", command=self.settings).pack(side="right", padx=4)
        status = ttk.Frame(outer, style="Card.TFrame", padding=14); status.pack(fill="x", pady=(0, 14))
        ttk.Label(status, text="連線狀態").pack(side="left"); ttk.Label(status, textvariable=self.status).pack(side="left", padx=10)
        book = ttk.Notebook(outer); book.pack(fill="both", expand=True)
        report_page = ttk.Frame(book, style="TFrame", padding=14); log_page = ttk.Frame(book, style="TFrame", padding=14)
        book.add(report_page, text="檢體報告"); book.add(log_page, text="連線紀錄")
        report_page.columnconfigure(0, weight=1); report_page.rowconfigure(1, weight=3); report_page.rowconfigure(3, weight=2)
        ttk.Label(report_page, text="每列一個檢體；選取檢體可查看完整報告。", style="TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        table_frame = ttk.Frame(report_page, style="Card.TFrame", padding=1)
        table_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        table_frame.columnconfigure(0, weight=1); table_frame.rowconfigure(0, weight=1)
        columns = ("sample", "received", "hba1c", "ifcc", "hbf", "area", "flags")
        headings = {"sample": "檢體條碼號", "received": "接收時間", "hba1c": "HbA1c (%)", "ifcc": "IFCC (mmol/mol)", "hbf": "HbF (%)", "area": "總面積", "flags": "異常旗標"}
        widths = {"sample": 145, "received": 145, "hba1c": 100, "ifcc": 125, "hbf": 100, "area": 110, "flags": 150}
        self.report_table = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        for column in columns:
            self.report_table.heading(column, text=headings[column])
            self.report_table.column(column, width=widths[column], minwidth=82, anchor="w", stretch=column in ("sample", "flags"))
        self.report_table.grid(row=0, column=0, sticky="nsew")
        self.report_table.tag_configure("alternate", background="#f7f9fc")
        table_y = ttk.Scrollbar(table_frame, orient="vertical", command=self.report_table.yview)
        table_y.grid(row=0, column=1, sticky="ns")
        table_x = ttk.Scrollbar(report_page, orient="horizontal", command=self.report_table.xview)
        table_x.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.report_table.configure(yscrollcommand=table_y.set, xscrollcommand=table_x.set)
        ttk.Label(report_page, text="完整報告", style="TLabel").grid(row=3, column=0, sticky="nw", pady=(0, 5))
        self.detail = tk.Text(report_page, wrap="word", bg="white", fg="#26354a", relief="flat", padx=12, pady=10, font=("Microsoft JhengHei UI", 10), state="disabled")
        self.detail.grid(row=4, column=0, sticky="nsew")
        report_page.rowconfigure(4, weight=2)
        detail_scroll = ttk.Scrollbar(report_page, orient="vertical", command=self.detail.yview)
        detail_scroll.grid(row=4, column=1, sticky="ns")
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.report_messages: dict[str, dict] = {}
        self.report_table.bind("<<TreeviewSelect>>", self.show_selected_report)
        self.log = tk.Text(log_page, wrap="word", bg="white", fg="#35445b", relief="flat", padx=12, pady=10, font=("Microsoft JhengHei UI", 10))
        self.log.pack(fill="both", expand=True)
        handler = QueueHandler(self.events); handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s", "%H:%M:%S"))
        logging.getLogger().handlers = [handler]; logging.getLogger().setLevel(logging.INFO)
        self.refresh_reports(); root.after(150, self.poll); root.protocol("WM_DELETE_WINDOW", self.close)

    def settings(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("連線設定", "請先停止接收，再修改設定。", parent=self.root); return
        dialog = tk.Toplevel(self.root); dialog.title("HA-8180V 連線設定"); dialog.transient(self.root); dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=18); body.pack(fill="both", expand=True)
        ttk.Label(body, text="RS-232C 序列埠").grid(row=0, column=0, sticky="w")
        port_box = ttk.Combobox(body, textvariable=self.port, width=18); port_box.grid(row=1, column=0, padx=(0, 12), pady=5)
        ttk.Label(body, text="鮑率（儀器需一致）").grid(row=0, column=1, sticky="w")
        ttk.Combobox(body, textvariable=self.baudrate, values=tuple(map(str, BAUDRATES)), state="readonly", width=12).grid(row=1, column=1, pady=5)
        def refresh():
            try:
                from serial.tools import list_ports
                ports = [p.device for p in list_ports.comports()]; port_box["values"] = ports
                if ports and self.port.get() not in ports: self.port.set(ports[0])
                messagebox.showinfo("序列埠", "找到：" + (", ".join(ports) if ports else "未找到序列埠。"), parent=dialog)
            except ImportError:
                messagebox.showerror("序列埠", "請先重新建立應用程式。", parent=dialog)
        ttk.Button(body, text="重新搜尋", command=refresh).grid(row=1, column=2, padx=8)
        ttk.Label(body, text="通訊格式固定為 8 data bits、無 parity、1 stop bit。鮑率選項依 HA-8180V 手冊設定。", wraplength=420).grid(row=2, column=0, columnspan=3, sticky="w", pady=12)
        ttk.Button(body, text="儲存設定", command=dialog.destroy).grid(row=3, column=2, sticky="e")
        dialog.grab_set()

    def start(self) -> None:
        if self.worker and self.worker.is_alive(): return
        try:
            from serial import Serial
            del Serial
        except ImportError:
            messagebox.showerror("無法連線", "此版本缺少 RS-232C 元件，請執行建立桌面版。", parent=self.root); return
        self.stop_event.clear(); self.status.set(f"連線中：{self.port.get()} / {self.baudrate.get()} bps")
        self.worker = threading.Thread(target=self._run, daemon=True); self.worker.start()

    def _run(self) -> None:
        try:
            receive_serial(self.port.get(), int(self.baudrate.get()), self.output_dir, self.stop_event)
        except Exception as exc:
            logging.exception("連線中斷：%s", exc)
            self.events.put("__ERROR__" + str(exc))

    def stop(self) -> None:
        self.stop_event.set(); self.status.set("正在停止…")

    def poll(self) -> None:
        while True:
            try: line = self.events.get_nowait()
            except queue.Empty: break
            if line.startswith("__ERROR__"):
                messagebox.showerror("連線失敗", line[len("__ERROR__"):], parent=self.root); self.status.set("連線中斷")
            else:
                self.log.configure(state="normal"); self.log.insert("end", line + "\n"); self.log.see("end"); self.log.configure(state="disabled")
                if "連線成功" in line: self.status.set("已連線，等待資料")
                elif "已停止" in line: self.status.set("已停止")
                elif "已接收完整結果" in line or "已儲存完整" in line: self.refresh_reports()
        self.root.after(150, self.poll)

    def refresh_reports(self) -> None:
        previous = self.report_table.selection()[0] if self.report_table.selection() else None
        messages, errors = load_report_history(self.output_dir, self.legacy_output_dir)
        for error in errors:
            logging.warning("%s", error)
        self.report_table.delete(*self.report_table.get_children())
        self.report_messages.clear()
        for index, (iid, message) in enumerate(messages):
            records = message.get("records", [])
            order = next((record for record in records if record.get("type") == "O"), {})
            sample_id = str(order.get("sample_id", "")).split("^")[0].rstrip("-").strip() or "未提供"
            received = str(message.get("received_at", "")).replace("T", " ")[:19]
            values = {"ValueHbA1c": [], "ValueIFCC": [], "ValueHbF": [], "AreaTotal": []}
            flags = []
            for result in records:
                if result.get("type") != "R":
                    continue
                item = str(result.get("item", "")).split("^")[-1].strip()
                if item in values:
                    value = " / ".join(part.strip() for part in str(result.get("value", "")).split("^") if part.strip())
                    values[item].append(value or "—")
                flag = str(result.get("flag", "")).strip()
                if flag and flag not in flags:
                    flags.append(flag)
            error_data = str(order.get("additional_comment", "")).split("^")[0].strip()
            try:
                if error_data and int(error_data, 16) != 0:
                    flags.append(f"儀器錯誤 {error_data}")
            except ValueError:
                if error_data:
                    flags.append(f"儀器資訊 {error_data}")
            def cell(item: str) -> str:
                return " / ".join(values[item]) if values[item] else "—"
            row = (sample_id, received, cell("ValueHbA1c"), cell("ValueIFCC"), cell("ValueHbF"), cell("AreaTotal"), "、".join(flags) or "—")
            self.report_table.insert("", "end", iid=iid, values=row, tags=("alternate",) if index % 2 else ())
            self.report_messages[iid] = message
        if previous in self.report_messages:
            self.report_table.selection_set(previous)
            self.report_table.focus(previous)
        elif self.report_table.get_children():
            first = self.report_table.get_children()[0]
            self.report_table.selection_set(first)
            self.report_table.focus(first)
        else:
            self.set_detail("\n".join(errors) if errors else "尚無檢體報告。\n完成接收後，報告會顯示在這裡。")

    def set_detail(self, content: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", content)
        self.detail.configure(state="disabled")

    def show_selected_report(self, _event=None) -> None:
        selection = self.report_table.selection()
        if not selection:
            return
        message = self.report_messages.get(selection[0])
        if message:
            self.set_detail(ResultWriter.format_report(message))

    def close(self) -> None:
        self.stop_event.set(); self.root.destroy()


def main() -> None:
    root = tk.Tk(); ReceiverApp(root); root.mainloop()


if __name__ == "__main__":
    main()

