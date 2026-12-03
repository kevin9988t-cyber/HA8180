import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


source = Path(__file__).resolve().parents[1] / "01_程式" / "ha8180_receiver.pyw"
loader = importlib.machinery.SourceFileLoader("ha8180_receiver", str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
receiver = importlib.util.module_from_spec(spec)
loader.exec_module(receiver)


class FakeSerial:
    def __init__(self, chunks, stop_event):
        self.chunks = deque(chunks)
        self.stop_event = stop_event
        self.writes = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        pass

    def read(self, size):
        if not self.chunks:
            self.stop_event.set()
            return b""
        chunk = self.chunks.popleft()
        if len(chunk) > size:
            self.chunks.appendleft(chunk[size:])
        return chunk[:size]

    def write(self, data):
        self.writes.append(data)
        return len(data)


def result_frames(sample, hba1c):
    return receiver.frame_records([
        b"H|$^&", b"P|1", b"O|1|" + sample,
        b"R|1|^^^ValueHbA1c|" + hba1c + b"|%", b"L|1|N",
    ])


class ReceiveSerialTests(unittest.TestCase):
    def receive(self, chunks):
        stop_event = threading.Event()
        port = FakeSerial(chunks, stop_event)
        serial = SimpleNamespace(Serial=lambda *args, **kwargs: port,
                                 EIGHTBITS=8, PARITY_NONE="N", STOPBITS_ONE=1)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, serial=serial):
            output_dir = Path(directory)
            receiver.receive_serial("TEST", 9600, output_dir, stop_event)
            json_path = output_dir / "results.jsonl"
            text_path = output_dir / "reports.txt"
            lines = json_path.read_text(encoding="utf-8").splitlines() if json_path.exists() else []
            results = [json.loads(line) for line in lines]
            report = text_path.read_text(encoding="utf-8") if text_path.exists() else ""
        return results, report, port.writes

    def test_interrupted_result_does_not_mix_with_next_specimen(self):
        frames_a = result_frames(b"SYNTH-A", b"5.1")
        frames_b = result_frames(b"SYNTH-B", b"7.2")
        for name, interruption in (
            ("new ENQ", []),
            ("early EOT", [receiver.EOT]),
            ("truncated frame", [frames_a[-1][:4]]),
        ):
            with self.subTest(interruption=name):
                results, report, _ = self.receive([
                    receiver.ENQ, *frames_a[:-1], *interruption,
                    receiver.ENQ, *frames_b, receiver.EOT,
                ])
                self.assertEqual(len(results), 1)
                records = results[0]["records"]
                self.assertEqual([r["sample_id"] for r in records if r["type"] == "O"], ["SYNTH-B"])
                self.assertEqual([r["value"] for r in records if r["type"] == "R"], ["7.2"])
                self.assertIn("SYNTH-B", report)
                self.assertNotIn("SYNTH-A", report)

    def test_retransmitted_final_result_frame_is_acked_and_saved_once(self):
        frames = result_frames(b"SYNTH-A", b"5.1")
        results, _, writes = self.receive([receiver.ENQ, *frames, frames[-1], receiver.EOT])
        self.assertEqual(len(results), 1)
        self.assertEqual(writes, [receiver.ACK] * (len(frames) + 2))

    def test_acknowledged_complete_result_survives_missing_eot(self):
        frames_a = result_frames(b"SYNTH-A", b"5.1")
        frames_b = result_frames(b"SYNTH-B", b"7.2")
        results, _, _ = self.receive([
            receiver.ENQ, *frames_a, receiver.ENQ, *frames_b, receiver.EOT,
        ])
        self.assertEqual([
            [r["sample_id"] for r in result["records"] if r["type"] == "O"]
            for result in results
        ], [["SYNTH-A"], ["SYNTH-B"]])

    def test_frames_outside_a_transfer_do_not_create_a_report(self):
        frames = result_frames(b"SYNTH-A", b"5.1")
        results, report, writes = self.receive([*frames, receiver.EOT])
        self.assertEqual((results, report, writes), ([], "", []))

    def test_result_with_two_orders_is_not_assigned_to_the_first_specimen(self):
        frames = receiver.frame_records([
            b"H|$^&", b"P|1", b"O|1|SYNTH-A", b"O|2|SYNTH-B",
            b"R|1|^^^ValueHbA1c|7.2|%", b"L|1|N",
        ])
        results, report, _ = self.receive([receiver.ENQ, *frames, receiver.EOT])
        self.assertEqual((results, report), ([], ""))

    def test_split_record_survives_frame_number_rollover_and_checksum_retry(self):
        frames = [
            receiver.make_frame(b"H|$^&\rP|1\rO|1|SYNTH-A\r", 6),
            receiver.make_frame(b"R|1|^^^ValueHb", 7),
            receiver.make_frame(b"A1c|5.1|%\r", 0),
            receiver.make_frame(b"L|1|N\r", 1, last=True),
        ]
        corrupt = frames[2].replace(b"5.1", b"5.2")
        results, _, writes = self.receive([
            receiver.ENQ, frames[0], frames[1], corrupt, *frames[2:], receiver.EOT,
        ])
        self.assertEqual(len(results), 1)
        self.assertEqual([r["value"] for r in results[0]["records"] if r["type"] == "R"], ["5.1"])
        self.assertEqual(writes, [receiver.ACK] * 3 + [receiver.NAK] + [receiver.ACK] * 2)

    def test_incomplete_query_does_not_start_a_response(self):
        frames = receiver.frame_records([b"H|$^&", b"Q|1|SYNTH-Q", b"L|1|N"])
        for name, partial in (
            ("missing L", frames[:-1]),
            ("L in an intermediate frame", [*frames[:-1], receiver.make_frame(b"L|1|N\r", 3)]),
            ("no established session", None),
        ):
            with self.subTest(query=name):
                chunks = [receiver.ENQ, *partial] if partial is not None else frames
                # Preload ACKs so a regression that responds can still finish quickly.
                results, _, writes = self.receive([*chunks, receiver.EOT, *([receiver.ACK] * 5)])
                self.assertEqual(results, [])
                self.assertNotIn(receiver.ENQ, writes)

    def test_complete_query_sends_one_response_after_eot(self):
        frames = receiver.frame_records([b"H|$^&", b"Q|1|SYNTH-Q", b"L|1|N"])
        results, _, writes = self.receive([
            receiver.ENQ, *frames, receiver.EOT, *([receiver.ACK] * 5),
            receiver.EOT, *([receiver.ACK] * 5),
        ])
        self.assertEqual(results, [])
        response_at = len(frames) + 1
        self.assertEqual(writes[:response_at], [receiver.ACK] * response_at)
        self.assertEqual(writes[response_at], receiver.ENQ)
        self.assertEqual(writes.count(receiver.ENQ), 1)
        self.assertEqual(writes[-1], receiver.EOT)
        self.assertIn(b"|SYNTH-Q", writes[response_at + 3])

    def test_query_frame_nak_retries_the_same_frame(self):
        query = receiver.frame_records([b"H|$^&", b"Q|1|SYNTH-Q", b"L|1|N"])
        results, _, writes = self.receive([
            receiver.ENQ, *query, receiver.EOT,
            receiver.ACK, receiver.NAK, *([receiver.ACK] * 4),
        ])
        response = writes[len(query) + 1:]
        self.assertEqual(results, [])
        self.assertEqual(response[0], receiver.ENQ)
        self.assertEqual(response[1], response[2])
        self.assertEqual([frame[1:2] for frame in response[1:-1]], [b"1", b"1", b"2", b"3", b"4"])
        self.assertEqual(response[-1], receiver.EOT)

    def test_query_retry_limit_ends_reply_and_keeps_receiving(self):
        query = receiver.frame_records([b"H|$^&", b"Q|1|SYNTH-Q", b"L|1|N"])
        measurement = result_frames(b"SYNTH-A", b"5.1")
        results, _, writes = self.receive([
            receiver.ENQ, *query, receiver.EOT,
            receiver.ACK, *([receiver.NAK] * receiver.QUERY_FRAME_ATTEMPTS),
            receiver.ENQ, *measurement, receiver.EOT,
        ])
        response = writes[len(query) + 1:-(len(measurement) + 1)]
        self.assertEqual(response[0], receiver.ENQ)
        self.assertEqual(response[1:-1], [response[1]] * receiver.QUERY_FRAME_ATTEMPTS)
        self.assertEqual(response[-1], receiver.EOT)
        self.assertEqual(len(results), 1)
        self.assertEqual([r["sample_id"] for r in results[0]["records"] if r["type"] == "O"], ["SYNTH-A"])

    def test_query_timeout_ends_reply(self):
        query = receiver.frame_records([b"H|$^&", b"Q|1|SYNTH-Q", b"L|1|N"])
        with patch.object(receiver, "read_ack", side_effect=[receiver.ACK, TimeoutError("synthetic timeout")]):
            results, _, writes = self.receive([receiver.ENQ, *query, receiver.EOT])
        self.assertEqual(results, [])
        self.assertEqual(writes[-1], receiver.EOT)
