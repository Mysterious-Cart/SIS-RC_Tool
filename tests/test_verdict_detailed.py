"""Offline tests for the final DETAILED report-card verdict fixes.

DEFECT A: roster option text carries a '[<sid>] ' prefix while card headers
carry only the student name; strip_roster_name_prefix() cleans live_names at
construction (live_roster rows stay raw for menu/selection consumers).

DEFECT B: DETAILED cards emit many page-break sections per student, so the OK
verdict gate uses secs >= len(roster) (ids_ok proves coverage).

No browser, no network: fake pages and temporary HTML files only.
"""
import os
import sys
import tempfile
import unittest
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.pop("SIS_DRY_RUN", None)

import form_tools  # noqa: E402
import parallel_runner as pr  # noqa: E402
from tests.test_parallel_popup import FakePage, drive, opts_for  # noqa: E402

TITLE = "Term 1 Report Card"
ROSTER_ROWS = [
    ["102234", "[102234] Athireach Pen"],
    ["102607", "[102607] Chanzikhan Nim"],
    ["102616", "[102616] Justin Meng"],
]
CLEAN_NAMES = {
    "102234": "Athireach Pen",
    "102607": "Chanzikhan Nim",
    "102616": "Justin Meng",
}


def header(sid, name, title=TITLE):
    return f"Student name {name} #{sid} Grade 7A Title {title} Report ID 999"


def detailed_html(students, continuation_pages=3, title=TITLE):
    parts = []
    for sid, name in students:
        parts.append(f"<div>{header(sid, name, title)}</div><div>page 1 body</div>")
        for p in range(2, continuation_pages + 2):
            parts.append(f"<div>continuation page {p} score table for {name}</div>")
    return "page-break".join(parts) + "page-break"


class TestStripRosterNamePrefix(unittest.TestCase):
    def test_strips_bracketed_sid_prefix(self):
        self.assertEqual(
            form_tools.strip_roster_name_prefix("[102234] Athireach Pen"),
            "Athireach Pen")

    def test_plain_name_unchanged(self):
        self.assertEqual(
            form_tools.strip_roster_name_prefix("Athireach Pen"),
            "Athireach Pen")

    def test_short_sid_prefix_stripped(self):
        self.assertEqual(form_tools.strip_roster_name_prefix("[12] X"), "X")

    def test_prefix_without_space_stripped(self):
        self.assertEqual(
            form_tools.strip_roster_name_prefix("[102234]Athireach Pen"),
            "Athireach Pen")

    def test_pure_digit_text_unchanged(self):
        self.assertEqual(form_tools.strip_roster_name_prefix("102234"), "102234")

    def test_empty_and_none_safe(self):
        self.assertEqual(form_tools.strip_roster_name_prefix(""), "")
        self.assertIsNone(form_tools.strip_roster_name_prefix(None))


class TestVerdictOk(unittest.TestCase):
    def test_detailed_multi_section_ok(self):
        self.assertTrue(pr.verdict_ok(True, True, True, 414, 23))

    def test_equal_sections_still_ok(self):
        self.assertTrue(pr.verdict_ok(True, True, True, 3, 3))

    def test_names_none_is_allowed(self):
        self.assertTrue(pr.verdict_ok(True, None, True, 12, 3))

    def test_fewer_sections_still_fails(self):
        self.assertFalse(pr.verdict_ok(True, True, True, 2, 3))

    def test_false_ingredients_still_fail(self):
        self.assertFalse(pr.verdict_ok(False, True, True, 12, 3))
        self.assertFalse(pr.verdict_ok(True, False, True, 12, 3))
        self.assertFalse(pr.verdict_ok(True, True, False, 12, 3))


class TestDetailedVerdictIntegration(unittest.TestCase):
    def _verify(self, html, live_ids, live_names, title=TITLE):
        fd, path = tempfile.mkstemp(suffix=".html", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(html)
            return form_tools.verify_file(path, live_ids, live_names, title)
        finally:
            os.unlink(path)

    def test_bracketed_roster_normalizes_and_detailed_verdict_ok(self):
        live_roster = dict(ROSTER_ROWS)
        live_names = {
            v: form_tools.strip_roster_name_prefix(t)
            for v, t in live_roster.items() if t and not t.isdigit()
        }
        # live_roster itself stays raw for selection/menu consumers
        self.assertEqual(live_roster["102234"], "[102234] Athireach Pen")
        self.assertEqual(live_names["102234"], "Athireach Pen")

        students = [(sid, name) for sid, name in CLEAN_NAMES.items()]
        sections, ids_ok, names_ok, title_ok = self._verify(
            detailed_html(students), set(live_roster), live_names)
        self.assertEqual(sections, 12)          # 3 students x 4 pages
        self.assertGreater(sections, len(live_roster))
        self.assertTrue(ids_ok)
        self.assertIs(names_ok, True)
        self.assertTrue(title_ok)
        self.assertTrue(pr.verdict_ok(ids_ok, names_ok, title_ok,
                                      sections, len(live_roster)))

    def test_genuinely_different_card_name_still_fails(self):
        live_names = {
            v: form_tools.strip_roster_name_prefix(t)
            for v, t in dict(ROSTER_ROWS).items() if t and not t.isdigit()
        }
        students = [("102234", "Athireach Pen"),
                    ("102607", "Wrong Person"),
                    ("102616", "Justin Meng")]
        sections, ids_ok, names_ok, title_ok = self._verify(
            detailed_html(students), set(live_names), live_names)
        self.assertTrue(ids_ok)
        self.assertIs(names_ok, False)
        self.assertTrue(title_ok)
        self.assertFalse(pr.verdict_ok(ids_ok, names_ok, title_ok,
                                       sections, len(live_names)))

    def test_worker_detailed_flow_reaches_ok_with_bracketed_rows(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            page = FakePage(rows=ROSTER_ROWS)
            worker = pr._Worker(0, page, deque(), opts_for(td), logs.append,
                                lambda *a: None, None)
            html = detailed_html(list(CLEAN_NAMES.items()))
            page.click_hook = lambda: worker.cap.update(
                gen="200 1000B text/html", body=html.encode("utf-8"),
                uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK", msg=logs)
            self.assertTrue(rec["ids_ok"])
            self.assertIs(rec["names_ok"], True)
            self.assertTrue(rec["title_ok"])
            self.assertEqual(rec["sections"], 12)
            self.assertGreater(rec["sections"], rec["options"])

    def test_worker_genuine_name_mismatch_stays_check(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            page = FakePage(rows=ROSTER_ROWS)
            worker = pr._Worker(0, page, deque(), opts_for(td), logs.append,
                                lambda *a: None, None)
            students = [("102234", "Athireach Pen"),
                        ("102607", "Wrong Person"),
                        ("102616", "Justin Meng")]
            html = detailed_html(students)
            page.click_hook = lambda: worker.cap.update(
                gen="200 1000B text/html", body=html.encode("utf-8"),
                uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "CHECK")
            self.assertIs(rec["names_ok"], False)


if __name__ == "__main__":
    unittest.main()
