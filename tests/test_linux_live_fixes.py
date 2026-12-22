"""Offline regression tests for the 2026-12-21 Linux live-run diagnosis.

Three fixes, each proven WITHOUT the live site:
  1. sis_select.fetch_classes skips the 'Select Classroom' placeholder loudly
     (fake page - no browser).
  2. sis_bulk.resolve_term_title gives the SIS_TARGETS scripted branch its
     TERM/TITLE (env patches; the UnboundLocalError at build_opts is gone).
  3. form_tools scope discovery/application never touches #students (headless
     chromium + synthetic file:// form page - the 2026-12-21 live failure had
     every roster option toggled off -> 'Please fill all required fields').
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# sis_bulk reads SIS_DRY_RUN at import time and would exit - isolate before importing.
os.environ.pop("SIS_DRY_RUN", None)

import form_tools  # noqa: E402
import sis_bulk  # noqa: E402
import sis_select  # noqa: E402


class FakeClassroomPage:
    """Minimal stand-in for the Playwright page fetch_classes touches."""

    def __init__(self, opts):
        self._opts = opts

    def eval_on_selector_all(self, selector, js):
        assert selector == "#classroom option"
        return self._opts


class TestFetchClassesPlaceholder(unittest.TestCase):
    def test_placeholder_skipped_loudly(self):
        logs = []
        page = FakeClassroomPage([
            ["", ""],                                   # empty value: old filter
            ["Select Classroom", "Select Classroom"],   # placeholder: NEW filter
            ["680", "7A"],
            ["681", "7B"],
        ])
        out = sis_select.fetch_classes(page, log=logs.append)
        self.assertEqual(out, [("7A", "680"), ("7B", "681")])
        self.assertTrue(any("Select Classroom" in m for m in logs),
                        f"skip must be loud, got {logs}")

    def test_without_log_callback_still_returns_clean_list(self):
        page = FakeClassroomPage([["Select Classroom", "Select Classroom"], ["687", "9A"]])
        self.assertEqual(sis_select.fetch_classes(page), [("9A", "687")])


class TestResolveTermTitle(unittest.TestCase):
    def test_term_menu_parity_and_defaults(self):
        cases = [
            ({"SIS_TERM": "1"}, "21"),
            ({"SIS_TERM": "2"}, "22"),
            ({"SIS_TERM": "21"}, "21"),
            ({"SIS_TERM": "99"}, "99"),          # raw code passes through
            ({}, sis_bulk.TERM_DEFAULT),          # unset -> default
            ({"SIS_TERM": "  "}, sis_bulk.TERM_DEFAULT),
        ]
        for env, want in cases:
            with patch.dict(os.environ, env, clear=True):
                term, title = sis_bulk.resolve_term_title()
            self.assertEqual(term, want, f"env={env} -> {term!r} != {want!r}")

    def test_title_default_and_custom(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(sis_bulk.resolve_term_title()[1], sis_bulk.TITLE_DEFAULT)
        with patch.dict(os.environ, {"SIS_TITLE": "My Title"}, clear=True):
            self.assertEqual(sis_bulk.resolve_term_title()[1], "My Title")


FORM_HTML = """<!DOCTYPE html>
<html><body>
<form id="formReportCard">
  <select id="classroom"><option value="">Select Classroom</option><option value="680">7A</option></select>
  <select id="reportType"><option value="basic">Basic</option><option value="detailed">Detailed</option></select>
  <select id="term"><option value="21">Term 1</option></select>
  <input type="text" name="title" id="title">
  <label><input type="checkbox" id="opt_summative" name="opt_summative" checked> Summative</label>
  <label><input type="checkbox" id="opt_formative" name="opt_formative"> Formative</label>
  <label><input type="checkbox" id="opt_library" name="opt_library" checked> Library</label>
  <select id="students" multiple size="4">
    <option selected>[102234] Athireach Pen</option>
    <option selected>[102607] Chanzikhan Nim</option>
    <option selected>[102667] Rutherford Heng</option>
  </select>
  <button type="button" id="btnGenerageReportCard">Generate</button>
</form>
</body></html>
"""


class TestScopeStudentsGuardDOM(unittest.TestCase):
    """Headless-chromium harness on a synthetic #formReportCard (file://, offline).

    Regression: with the OLD _SKIP_CTRL_IDS, a scope spec made
    apply_assessment_scope toggle EVERY #students option off (roster names never
    match 'summative'/'formative') -> site-side 'Please fill all required fields'
    on Generate for every class (2026-12-21 live run).
    """

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        try:
            cls._pw = sync_playwright().start()
            cls._browser = cls._pw.chromium.launch(headless=True)
        except Exception as e:  # missing browser build -> skip, never fail the suite
            raise unittest.SkipTest(f"no chromium for DOM harness: {e}")
        fd, cls._html_path = tempfile.mkstemp(suffix=".html")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(FORM_HTML)
        cls._uri = Path(cls._html_path).as_uri()

    @classmethod
    def tearDownClass(cls):
        try:
            cls._browser.close()
            cls._pw.stop()
        finally:
            os.unlink(cls._html_path)

    def setUp(self):
        self.page = self._browser.new_page()
        self.page.goto(self._uri)
        self.addCleanup(self.page.close)

    def test_discovery_excludes_students_select(self):
        ctrls = form_tools.discover_assessment_controls(self.page)
        names = [c.get("name") or c.get("id") or "" for c in ctrls]
        self.assertNotIn("students", names, f"#students must not be an assessment control: {ctrls}")
        kinds = [c.get("kind") for c in ctrls]
        self.assertEqual(kinds.count("checkbox"), 3)
        self.assertNotIn("select", kinds)  # classroom/reportType/term/students all skipped

    def test_sf_scope_keeps_every_student_selected(self):
        res = form_tools.apply_assessment_scope(self.page, ["summative", "formative"])
        self.assertIsInstance(res, dict)
        state = self.page.evaluate("""() => ({
            studentsTotal: document.querySelectorAll('#students option').length,
            studentsSelected: [...document.querySelectorAll('#students option')]
                .filter(o => o.selected).length,
            summative: document.getElementById('opt_summative').checked,
            formative: document.getElementById('opt_formative').checked,
            library: document.getElementById('opt_library').checked,
        })""")
        self.assertEqual(state["studentsSelected"], state["studentsTotal"],
                         f"scope application deselected roster options: {state}")
        self.assertTrue(state["summative"] and state["formative"])
        self.assertFalse(state["library"], "sf scope must uncheck non-matching assessments")

    def test_all_scope_keeps_every_student_selected(self):
        form_tools.apply_assessment_scope(self.page, "all")
        state = self.page.evaluate("""() => ({
            studentsTotal: document.querySelectorAll('#students option').length,
            studentsSelected: [...document.querySelectorAll('#students option')]
                .filter(o => o.selected).length,
        })""")
        self.assertEqual(state["studentsSelected"], state["studentsTotal"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
