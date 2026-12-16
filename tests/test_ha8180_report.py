import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src").is_dir():
    sys.path.insert(0, str(ROOT / "src"))
    from ui.report_view import decode, ha_display
else:
    sys.path.insert(0, str(ROOT / "01_程式"))
    from report_view import decode, ha_display


class HAReportTest(unittest.TestCase):
    def test_order_values_and_hidden_alert(self):
        names = "ADCount1 PeakA0 PeakVar PeakSA1c PeakLA1c PeakHbF PeakHbA1ab AreaTotal ValueHbF ValueIFCC ValueHbA1c TimeBase Peak#A0"
        records = [{"type": "O", "sample_id": "DEMO"}]
        for name in names.split():
            records.append(dict(type="R", item="^^^"+name, value="19^1361^3.5",
                                unit="sec^count^%", flag="ERR." if name=="PeakVar" else ""))
        original = next(decode({"records":records}, "ha", 0))
        result = ha_display(original)
        self.assertEqual([x.name for x in result.items],
                         "HbA1c IFCC HbF AreaTotal PeakHbA1ab PeakHbF PeakLA1c PeakSA1c PeakA0".split())
        self.assertEqual(result.items[7].value, "19 / 1361 / 3.5")
        self.assertIn("未列出的異常旗標", result.note)
        self.assertEqual(len(original.items), 13)
        self.assertEqual(original.items[10].name, "ValueHbA1c")

    def test_repeated_peaks_and_missing_fields(self):
        records = [dict(type="R", item="^^^PeakHbA1ab", value=v) for v in ("4^895^2.3","6^934^2.4")]
        report = next(decode({"records":records}, "ha", 1))
        self.assertEqual([r.value for r in ha_display(report).items], ["4 / 895 / 2.3", "6 / 934 / 2.4"])
