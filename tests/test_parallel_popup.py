"""Offline unit tests for the 2026-12-21 SIS site-popup recovery (no browser)."""
import os
import sys
import tempfile
import unittest
from collections import deque
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import form_tools
import parallel_runner as pr

CARD_HTML = (
    b"<div>Student name Sok Dara #1 Grade 9A Title Term 1 Report Card "
    b"Report ID ABCDEF1234567</div>"
    b'<div style="page-break-after: always"></div>'
)


class FakeDialog:
    def __init__(self, kind="alert", message=""):
        self.type = kind
        self.message = message
        self.accepted = 0
        self.dismissed = 0

    def accept(self):
        self.accepted += 1

    def dismiss(self):
        self.dismissed += 1


class FakePage:
    """Tiny Playwright page stand-in for offline _Worker.process_class runs."""

    def __init__(self, rows=None, popups=None, pre_popup=None, persistent_popup=None):
        self.rows = [list(r) for r in (rows or [["1", "Sok Dara"]])]
        self.popups = list(popups or [])
        self.pre_popup = pre_popup               # visible only before the click
        self.persistent_popup = persistent_popup  # always visible, never dismissed
        self.post_click_read = False             # next detector read is post-click
        self.handlers = {}
        self.routes = []
        self.screenshots = []
        self.click_calls = 0
        self.dismiss_calls = 0
        self.heal_calls = 0
        self.click_hook = None
        self.before_classroom = ""               # pre-switch snapshot (FIELD_SET_JS)
        self.before_roster = []

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def route(self, pattern, handler):
        self.routes.append(pattern)

    def evaluate(self, js, arg=None):
        if js == pr.FIELD_SET_JS:
            cid, term, title, rtype, _esc = arg
            return {"before_classroom": self.before_classroom,
                    "before_roster": [list(r) for r in self.before_roster],
                    "classroom": str(cid), "term": str(term),
                    "title": str(title), "rtype": rtype}
        if js == pr.SITE_POPUP_JS:
            if self.persistent_popup is not None:
                return dict(self.persistent_popup)
            if self.post_click_read:
                self.post_click_read = False
                return self.popups.pop(0) if self.popups else None
            return dict(self.pre_popup) if self.pre_popup is not None else None
        if js == pr.DISMISS_POPUP_JS:
            self.dismiss_calls += 1
            return None
        if js == form_tools.STUDENT_FILL_JS:
            rows = arg[0]
            self.rows = [[str(v), str(t)] for v, t in rows]
            self.heal_calls += 1
            return {"ok": True, "before": 0, "filled": len(self.rows),
                    "readback": self.rows}
        if "btnGenerageReportCard" in str(js):
            self.click_calls += 1
            self.post_click_read = True
            if self.click_hook:
                self.click_hook()
            return None
        return None

    def eval_on_selector_all(self, selector, js):
        if selector == "#students option":
            return self.rows
        return []

    def wait_for_timeout(self, ms):
        return None

    def screenshot(self, path):
        self.screenshots.append(path)


def drive(gen):
    while True:
        try:
            next(gen)
        except StopIteration:
            return


def opts_for(td):
    return {"term": "21", "title": "Term 1 Report Card", "rtype": "basic",
            "scope": None, "html_dir": td, "shot_dir": td,
            "report_card_url": "https://example.invalid/form", "workers": 1,
            "known_rosters": {"601": [["1", "Sok Dara"]]}}


class TestPopupPureHelpers(unittest.TestCase):
    def test_format_dialog_entry_truncates_and_collapses(self):
        entry = pr.format_dialog_entry("alert", "line1\n  line2   " + "x" * 300)
        self.assertTrue(entry.startswith("alert: line1 line2 "))
        self.assertEqual(len(entry.split(": ", 1)[1]), pr.DIALOG_TEXT_LIMIT)
        self.assertEqual(pr.format_dialog_entry("", None), "dialog: ")

    def test_dialog_message(self):
        self.assertEqual(pr.dialog_message("alert: Student list is empty"),
                         "Student list is empty")
        self.assertEqual(pr.dialog_message("plain text"), "plain text")
        self.assertEqual(pr.dialog_message(""), "")

    def test_popup_looks_student_related(self):
        self.assertTrue(pr.popup_looks_student_related("Please select students first"))
        self.assertTrue(pr.popup_looks_student_related("STUDENT LIST NOT LOADED"))
        self.assertTrue(pr.popup_looks_student_related("No roster available"))
        self.assertFalse(pr.popup_looks_student_related("Connection error 500"))
        self.assertFalse(pr.popup_looks_student_related(""))
        self.assertFalse(pr.popup_looks_student_related(None))

    def test_read_site_popup_normalizes_and_caps(self):
        class Page:
            def __init__(self, res):
                self.res = res

            def evaluate(self, js, arg=None):
                if isinstance(self.res, Exception):
                    raise self.res
                return self.res

        long_text = "  error\n" + "y" * 600
        pop = pr.read_site_popup(Page({"selector": ".modal.show", "text": long_text}))
        self.assertEqual(pop["selector"], ".modal.show")
        self.assertTrue(pop["text"].startswith("error y"))
        self.assertEqual(len(pop["text"]), pr.POPUP_TEXT_LIMIT)
        self.assertIsNone(pr.read_site_popup(Page(None)))
        self.assertIsNone(pr.read_site_popup(Page({"selector": ".x", "text": "   "})))
        self.assertIsNone(pr.read_site_popup(Page("not a dict")))
        self.assertIsNone(pr.read_site_popup(Page(RuntimeError("boom"))))

    def test_dismiss_site_popup_never_raises(self):
        class Page:
            def __init__(self, res):
                self.res = res

            def evaluate(self, js):
                if isinstance(self.res, Exception):
                    raise self.res
                return self.res

        self.assertEqual(pr.dismiss_site_popup(Page(".swal2-confirm")), ".swal2-confirm")
        self.assertIsNone(pr.dismiss_site_popup(Page(None)))
        self.assertIsNone(pr.dismiss_site_popup(Page(RuntimeError("boom"))))


class TestWorkerPopupRecovery(unittest.TestCase):
    def _worker(self, page, td, logs):
        return pr._Worker(0, page, deque(), opts_for(td), logs.append,
                          lambda *a: None, None)

    def test_dialog_handler_records_logs_accepts(self):
        logs, page = [], FakePage()
        worker = self._worker(page, tempfile.gettempdir(), logs)
        self.assertIn("dialog", page.handlers)
        dlg = FakeDialog("alert", "Student list is empty, please select students")
        page.handlers["dialog"][0](dlg)
        self.assertEqual(dlg.accepted, 1)
        self.assertEqual(worker.cap["dialogs"],
                         ["alert: Student list is empty, please select students"])
        self.assertTrue(any("SITE_DIALOG alert: Student list is empty" in m
                            for m in logs))
        d2 = FakeDialog("beforeunload", "Leave?")
        page.handlers["dialog"][0](d2)
        self.assertEqual((d2.accepted, d2.dismissed), (0, 1))

        class Bad(FakeDialog):
            def accept(self):
                raise RuntimeError("page gone")

        page.handlers["dialog"][0](Bad("alert", "x"))   # must not raise

    def test_happy_path_has_no_popup_logs_or_keys(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            page.click_hook = lambda: worker.cap.update(
                gen="200 100B text/html", body=CARD_HTML, uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.click_calls, 1)
            self.assertEqual(page.screenshots, [])
            self.assertFalse(any("SITE_POPUP" in m or "SITE_DIALOG" in m
                                 for m in logs))
            self.assertNotIn("popup", rec)
            self.assertNotIn("popup_text", rec)

    def test_popup_during_generate_recovers_on_retry(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            page = FakePage(popups=[{"selector": ".modal.show",
                                     "text": "Student list is required"}])
            worker = self._worker(page, td, logs)
            page.click_hook = lambda: worker.cap.update(
                gen="200 100B text/html", body=CARD_HTML, uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.click_calls, 2)      # initial + 1 retry
            self.assertEqual(page.dismiss_calls, 1)
            self.assertEqual(rec["popup_text"], "Student list is required")
            self.assertTrue(rec.get("popup_student_related"))
            self.assertTrue(any("SITE_POPUP during generate" in m for m in logs))
            self.assertTrue(any("popup recovery retry 1/" in m for m in logs))

    def test_dialog_during_generate_triggers_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            fired = {"n": 0}

            def click_hook():
                worker.cap.update(gen="200 100B text/html", body=CARD_HTML,
                                  uid="abcdef1234567")
                if fired["n"] == 0:
                    page.handlers["dialog"][0](
                        FakeDialog("alert", "Please select students"))
                fired["n"] += 1

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.click_calls, 2)
            self.assertEqual(rec["popup_text"], "Please select students")
            self.assertTrue(any("SITE_POPUP during generate" in m for m in logs))

    def test_popup_then_empty_students_heals_before_generate_again(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            page = FakePage(popups=[{"selector": ".modal.show",
                                     "text": "Student list is required"}])
            worker = self._worker(page, td, logs)
            calls = {"n": 0}

            def click_hook():
                calls["n"] += 1
                if calls["n"] == 1:
                    page.rows = []       # popup left the #students list empty
                else:
                    worker.cap.update(gen="200 100B text/html", body=CARD_HTML,
                                      uid="abcdef1234567")

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "ROSTER_BUDGET_S", 0.01):
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertGreaterEqual(page.heal_calls, 1)
            self.assertTrue(rec.get("healed"))
            self.assertTrue(any("STUDENT_LIST_NOT_AUTOLOADED" in m for m in logs))
            self.assertEqual(page.click_calls, 2)

    def test_persistent_preclick_alert_is_ignored_and_class_is_ok(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            alert = {"selector": "[role='alert']", "text": "Welcome to SIS"}
            page = FakePage(persistent_popup=alert)
            worker = self._worker(page, td, logs)
            page.click_hook = lambda: worker.cap.update(
                gen="200 100B text/html", body=CARD_HTML, uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.click_calls, 1)
            self.assertEqual(page.dismiss_calls, 1)    # pre-click dismiss only
            self.assertNotIn("popup_text", rec)
            self.assertFalse(any("SITE_POPUP" in m for m in logs))
            self.assertTrue(any("pre-existing popup before Generate" in m
                                for m in logs))

    def test_new_popup_after_preexisting_alert_triggers_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            page = FakePage(
                pre_popup={"selector": "[role='alert']", "text": "Welcome to SIS"},
                popups=[{"selector": ".modal.show",
                         "text": "Student list is required"}])
            worker = self._worker(page, td, logs)
            page.click_hook = lambda: worker.cap.update(
                gen="200 100B text/html", body=CARD_HTML, uid="abcdef1234567")
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.click_calls, 2)
            self.assertEqual(rec["popup_text"], "Student list is required")
            self.assertTrue(any("SITE_POPUP during generate" in m for m in logs))
            self.assertTrue(any("pre-existing popup before Generate: Welcome to SIS" in m
                                for m in logs))

    def test_permanent_popup_gets_blocked_status_and_shot(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            pop = {"selector": ".modal.show", "text": "Student list is required"}
            page = FakePage(popups=[dict(pop) for _ in range(pr.POPUP_RETRIES + 1)])
            worker = self._worker(page, td, logs)
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "SITE_POPUP_BLOCKED")
            self.assertEqual(rec["popup"], "Student list is required")
            self.assertEqual(page.click_calls, pr.POPUP_RETRIES + 1)
            self.assertEqual(page.dismiss_calls, pr.POPUP_RETRIES + 1)
            self.assertTrue(any(path.endswith("bulk_popup_9A.png")
                                for path in page.screenshots))
            self.assertTrue(any("SITE_POPUP_BLOCKED" in m for m in logs))


class TestRosterIsFresh(unittest.TestCase):
    """2026-12-21 manual-fill policy helper: pure freshness rule."""

    def test_empty_rows_is_never_fresh(self):
        self.assertFalse(pr.roster_is_fresh([], ("", ()), "601"))
        self.assertFalse(pr.roster_is_fresh([], ("601", (("1", "A"),)), "601"))
        self.assertFalse(pr.roster_is_fresh([], None, "601"))

    def test_already_on_this_classroom_is_fresh(self):
        base = ("601", (("1", "Sok Dara"),))
        self.assertTrue(pr.roster_is_fresh([["1", "Sok Dara"]], base, "601"))

    def test_different_rows_from_baseline_is_fresh(self):
        base = ("", (("9", "Old Class"),))
        self.assertTrue(pr.roster_is_fresh([["1", "Sok Dara"]], base, "601"))

    def test_equal_baseline_rows_is_stale(self):
        base = ("", (("9", "Old Class"),))
        self.assertFalse(pr.roster_is_fresh([["9", "Old Class"]], base, "601"))
        self.assertFalse(pr.roster_is_fresh([["9", "Old Class"]], ("602", [["9", "Old Class"]]), "601"))

    def test_empty_baseline_accepts_any_non_empty_list(self):
        self.assertTrue(pr.roster_is_fresh([["1", "Sok Dara"]], ("", ()), "601"))
        self.assertTrue(pr.roster_is_fresh([["1", "Sok Dara"]], None, "601"))


class TestManualRosterFill(unittest.TestCase):
    """2026-12-21: #students is read ONCE; filled manually from the known roster."""

    def _worker(self, page, td, logs, known=True):
        opts = opts_for(td)
        if not known:
            opts["known_rosters"] = {}
        return pr._Worker(0, page, deque(), opts, logs.append,
                          lambda *a: None, None)

    def _ok_hook(self, worker, page):
        page.click_hook = lambda: worker.cap.update(
            gen="200 100B text/html", body=CARD_HTML, uid="abcdef1234567")

    def test_empty_students_heals_immediately_without_waiting(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            page.rows = []                       # site autofill did nothing
            worker = self._worker(page, td, logs)
            self._ok_hook(worker, page)
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr._Worker, "_wait_roster_fresh",
                              side_effect=AssertionError("wait path must not run")):
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.heal_calls, 1)
            self.assertTrue(rec.get("healed"))
            self.assertEqual(page.click_calls, 1)
            self.assertTrue(any("STUDENT_LIST_NOT_AUTOLOADED" in m for m in logs))
            self.assertTrue(any("not waiting for autofill" in m for m in logs))
            self.assertTrue(any("manual fill CONFIRMED by read-back" in m for m in logs))

    def test_already_filled_students_used_as_is(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()          # default rows already fresh
            worker = self._worker(page, td, logs)
            self._ok_hook(worker, page)
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr._Worker, "_wait_roster_fresh",
                              side_effect=AssertionError("wait path must not run")):
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.heal_calls, 0)
            self.assertEqual(page.click_calls, 1)
            self.assertFalse(rec.get("healed"))
            self.assertTrue(any("already filled" in m for m in logs))

    def test_stale_snapshot_rows_trigger_manual_fill(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            page.rows = [["9", "Old Class"]]          # frozen previous class list
            page.before_classroom = ""
            page.before_roster = [["9", "Old Class"]]
            worker = self._worker(page, td, logs)
            self._ok_hook(worker, page)
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr._Worker, "_wait_roster_fresh",
                              side_effect=AssertionError("wait path must not run")):
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(page.heal_calls, 1)
            self.assertTrue(rec.get("healed"))
            self.assertEqual(page.click_calls, 1)
            self.assertTrue(any("STUDENT_LIST_NOT_AUTOLOADED" in m for m in logs))

    def test_no_known_roster_falls_back_to_wait_and_skips(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            page.rows = []
            worker = self._worker(page, td, logs, known=False)
            calls = {"n": 0}
            orig = pr._Worker._wait_roster_fresh

            def spy(self, *a, **k):
                calls["n"] += 1
                return (yield from orig(self, *a, **k))

            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "ROSTER_BUDGET_S", 0.01), \
                    patch.object(pr._Worker, "_wait_roster_fresh", spy):
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], "EMPTY_ROSTER_SKIP")
            self.assertEqual(page.heal_calls, 0)
            self.assertEqual(page.click_calls, 0)
            self.assertGreaterEqual(calls["n"], 1)       # old wait path used
            self.assertFalse(any("STUDENT_LIST_NOT_AUTOLOADED" in m for m in logs))

    def test_heal_readback_failure_is_terminal_no_click(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            page.rows = []
            worker = self._worker(page, td, logs)
            self._ok_hook(worker, page)
            rec = {"cid": "601", "label": "9A"}
            with patch.object(form_tools, "heal_students_from_list",
                              return_value=False) as heal:
                drive(worker.process_class("9A", "601", rec))
            self.assertEqual(rec["status"], form_tools.HEAL_FAIL_STATUS)
            self.assertEqual(rec["status"], "FIELD_SET_FAILED_STUDENTS")
            self.assertEqual(page.click_calls, 0)
            self.assertEqual(heal.call_count, pr.FIELD_SET_ATTEMPTS)  # once per attempt
            self.assertTrue(any("FIELD_SET_FAILED_STUDENTS" in m for m in logs))
            self.assertFalse(rec.get("healed"))


if __name__ == "__main__":
    unittest.main()
