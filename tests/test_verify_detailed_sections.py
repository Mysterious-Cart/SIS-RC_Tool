"""Offline regression tests for form_tools.verify_file on DETAILED report cards.

DETAILED cards run many pages per student (e.g. ~18). Only the first page of a
student's card carries the STUDENT_HEADER_RE header; the remaining pages are
continuation fragments split on the literal 'page-break'. Those fragments must
not flip names_ok to False, while real mismatches (wrong name, missing student,
zero headers) must still be detected.

No browser, no network: verify_file reads a temporary HTML file only.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.pop("SIS_DRY_RUN", None)

import form_tools  # noqa: E402

TITLE = "Term 1"


def header(sid, name, title=TITLE):
    return f"Student name {name} #{sid} Grade 7A Title {title} Report ID 999"


def detailed_html(students, continuation_pages=3, title=TITLE):
    """Build a DETAILED-style combined card.

    students: list of (sid, name) tuples. Each student gets one header-bearing
    fragment followed by `continuation_pages` header-less continuation fragments.
    A trailing 'page-break' terminates the final fragment (verify_file drops the
    chunk after the last marker).
    """
    parts = []
    for sid, name in students:
        parts.append(f"<div>{header(sid, name, title)}</div><div>page 1 body</div>")
        for p in range(2, continuation_pages + 2):
            parts.append(f"<div>continuation page {p} score table for {name}</div>")
    return "page-break".join(parts) + "page-break"


ROSTER = {"101": "Sok Dara", "102": "Chan Vanna", "103": "Li Wei"}
STUDENTS = [("101", "Sok Dara"), ("102", "Chan Vanna"), ("103", "Li Wei")]


class TestVerifyDetailedSections(unittest.TestCase):
    def _verify(self, html, live_ids, live_names, title=TITLE):
        fd, path = tempfile.mkstemp(suffix=".html", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(html)
            return form_tools.verify_file(path, live_ids, live_names, title)
        finally:
            os.unlink(path)

    def test_a_detailed_cards_with_continuations_pass(self):
        html = detailed_html(STUDENTS)
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        # 3 students x (1 header page + 3 continuation pages) = 12 sections
        self.assertEqual(sections, 12)
        self.assertTrue(ids_ok)
        self.assertTrue(names_ok)
        self.assertTrue(title_ok)

    def test_b_altered_name_still_fails(self):
        students = [("101", "Sok Dara"), ("102", "Wrong Person"), ("103", "Li Wei")]
        html = detailed_html(students)
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        self.assertEqual(sections, 12)
        self.assertTrue(ids_ok)
        self.assertIs(names_ok, False)
        self.assertTrue(title_ok)

    def test_c_missing_student_fails_ids_and_names(self):
        students = [("101", "Sok Dara"), ("102", "Chan Vanna")]
        html = detailed_html(students)
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        self.assertEqual(sections, 8)
        self.assertIs(ids_ok, False)
        self.assertIs(names_ok, False)
        self.assertTrue(title_ok)

    def test_d_zero_headers_with_live_names_fails(self):
        html = "page-break".join([
            "<div>body without header</div>",
            "<div>another continuation page</div>",
        ]) + "page-break"
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        self.assertEqual(sections, 2)
        self.assertIs(ids_ok, False)
        self.assertIs(names_ok, False)
        self.assertTrue(title_ok)

    def test_e_empty_live_names_keeps_none(self):
        html = detailed_html(STUDENTS)
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], {})
        self.assertEqual(sections, 12)
        self.assertTrue(ids_ok)
        self.assertIsNone(names_ok)
        self.assertTrue(title_ok)

    def test_f_title_mismatch_still_detected_in_detailed_card(self):
        html = detailed_html(STUDENTS, title="Term 2")
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        self.assertEqual(sections, 12)
        self.assertTrue(ids_ok)
        self.assertTrue(names_ok)
        self.assertIs(title_ok, False)

    def test_g_name_match_stays_case_and_whitespace_insensitive(self):
        students = [("101", "  sok   DARA "), ("102", "CHAN vanna"), ("103", "li wei")]
        html = detailed_html(students)
        sections, ids_ok, names_ok, title_ok = self._verify(
            html, ["101", "102", "103"], ROSTER)
        self.assertEqual(sections, 12)
        self.assertTrue(ids_ok)
        self.assertIs(names_ok, True)
        self.assertTrue(title_ok)


if __name__ == "__main__":
    unittest.main()
