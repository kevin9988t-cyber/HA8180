import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


source = Path(__file__).resolve().parents[1] / "01_程式" / "ha8180_receiver.pyw"
loader = importlib.machinery.SourceFileLoader("ha8180_receiver", str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
receiver = importlib.util.module_from_spec(spec)
loader.exec_module(receiver)


def report(sample_id, received_at):
    return {
        "received_at": received_at,
        "records": [{"type": "O", "sample_id": sample_id}],
    }


def sample_ids(history):
    return [message["records"][0]["sample_id"] for _, message in history]


class ReportHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name).resolve() / "project"
        self.current = self.project / "04_資料" / "received"
        self.legacy = self.project.parent / "04_資料" / "received"

    def seed(self, folder, message):
        folder.mkdir(parents=True)
        path = folder / "results.jsonl"
        path.write_text(json.dumps(message) + "\n", encoding="utf-8")
        (folder / "reports.txt").write_bytes(b"existing report\n")
        (folder / "raw-traffic.log").write_bytes(b"existing raw traffic\n")
        return {item: item.read_bytes() for item in folder.iterdir()}

    def test_cmd_source_and_exe_use_the_same_paths(self):
        expected = (self.current, self.legacy)
        app_files = (
            self.project / "01_程式" / "ha8180_receiver.pyw",
            self.project / "03_應用程式" / "HA-8180V 連線程式.exe",
        )
        for app_file in app_files:
            with self.subTest(app_file=app_file.name):
                self.assertEqual(receiver.report_directories(app_file), expected)

    def test_read_both_histories_and_append_new_reports_to_current_only(self):
        originals = self.seed(self.current, report("EXE-HISTORY", "2026-12-03T10:05:00+08:00"))
        legacy_files = self.seed(self.legacy, report("CMD-HISTORY", "2026-12-03T02:10:00+00:00"))
        history, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(errors, [])
        self.assertEqual(sample_ids(history), ["CMD-HISTORY", "EXE-HISTORY"])
        self.assertEqual({path: path.read_bytes() for path in originals | legacy_files}, originals | legacy_files)
        original_ids = {message["records"][0]["sample_id"]: key for key, message in history}

        with patch.object(receiver, "now_iso", return_value="2026-12-03T10:15:00+08:00"):
            receiver.ResultWriter(self.current).save(report("NEW", "")["records"])

        updated, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(errors, [])
        self.assertEqual(sample_ids(updated), ["NEW", "CMD-HISTORY", "EXE-HISTORY"])
        self.assertEqual(
            {message["records"][0]["sample_id"]: key for key, message in updated[1:]},
            original_ids,
        )
        self.assertEqual(receiver.load_report_history(self.current, self.legacy), (updated, []))
        self.assertEqual({path: path.read_bytes() for path in legacy_files}, legacy_files)
        for path, contents in originals.items():
            self.assertTrue(path.read_bytes().startswith(contents))

    def test_legacy_only_history_does_not_create_the_current_directory(self):
        original = self.seed(self.legacy, report("CMD-HISTORY", "2026-12-03T10:10:00+08:00"))
        history, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(sample_ids(history), ["CMD-HISTORY"])
        self.assertEqual(errors, [])
        self.assertFalse(self.current.exists())
        self.assertEqual({path: path.read_bytes() for path in original}, original)

    def test_append_preserves_a_report_with_no_final_newline(self):
        self.current.mkdir(parents=True)
        path = self.current / "results.jsonl"
        original = json.dumps(report("EXE-HISTORY", "2026-12-03T10:05:00+08:00")).encode("utf-8")
        path.write_bytes(original)
        with patch.object(receiver, "now_iso", return_value="2026-12-03T10:15:00+08:00"):
            receiver.ResultWriter(self.current).save(report("NEW", "")["records"])
        history, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(errors, [])
        self.assertEqual(sample_ids(history), ["NEW", "EXE-HISTORY"])
        self.assertTrue(path.read_bytes().startswith(original + b"\n"))

    def test_unreadable_legacy_file_does_not_hide_current_reports(self):
        self.seed(self.current, report("EXE-HISTORY", "2026-12-03T10:05:00+08:00"))
        legacy_file = self.legacy / "results.jsonl"
        legacy_file.mkdir(parents=True)
        history, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(sample_ids(history), ["EXE-HISTORY"])
        self.assertEqual(len(errors), 1)
        self.assertIn(str(legacy_file), errors[0])

    def test_skips_bad_lines_and_preserves_valid_reports(self):
        self.seed(self.current, report("FIRST", "2026-12-03T10:05:00+08:00"))
        path = self.current / "results.jsonl"
        with path.open("ab") as stream:
            stream.write(b'\xff\n[]\n{"received_at": "invalid", "records": ["invalid"]}\n')
            stream.write((json.dumps(report("SECOND", "2026-12-03T10:05:00+08:00")) + "\n").encode("utf-8"))
            stream.write(b'{"received')
        original = path.read_bytes()
        history, errors = receiver.load_report_history(self.current, self.legacy)
        self.assertEqual(sample_ids(history), ["SECOND", "FIRST"])
        self.assertEqual(errors, [])
        self.assertEqual(path.read_bytes(), original)

    def test_does_not_read_the_same_physical_path_twice(self):
        self.seed(self.current, report("EXE-HISTORY", "2026-12-03T10:05:00+08:00"))
        history, errors = receiver.load_report_history(self.current, self.current)
        self.assertEqual(sample_ids(history), ["EXE-HISTORY"])
        self.assertEqual(errors, [])
