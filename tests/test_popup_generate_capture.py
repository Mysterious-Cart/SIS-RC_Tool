"""Offline tests for the 2026-12-21 popup-tab generate capture (no browser).

report_card.js opens /app/reports/report-card/generate?uid=... in a NEW TAB via
a.target=_blank, so the generate response fires on the popup page, not the
worker page. These tests drive fake page/response objects only.
"""
import os
import sys
import tempfile
import time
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
GEN_URL = "https://example.invalid/app/reports/report-card/generate?uid=abcdef1234567"

BIG_CARD_HTML = (
    "<div>Student name Sok Dara #1 Grade 9A Title Term 1 Report Card "
    "Report ID ABCDEF1234567</div>"
    "<div>" + ("report-padding " * 20000) + "</div>"
    '<div style="page-break-after: always"></div>'
)


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def monotonic(self):
        return self.now


class FakeContext:
    def __init__(self, pages=None):
        self.pages = list(pages or [])


class FakeTabPage:
    """Generate-tab stand-in: DOM content is served via content()."""

    def __init__(self, url=GEN_URL, html=BIG_CARD_HTML, fail_times=0):
        self.url = url
        self.html = html
        self.fail_times = fail_times
        self.content_calls = 0
        self.closed = False
        self.close_calls = 0

    def is_closed(self):
        return self.closed

    def content(self):
        self.content_calls += 1
        if self.content_calls <= self.fail_times:
            raise RuntimeError("content not ready")
        return self.html

    def close(self):
        self.closed = True
        self.close_calls += 1


class FakeResponse:
    def __init__(self, url=GEN_URL, body=CARD_HTML, status=200,
                 ctype="text/html; charset=utf-8"):
        self.url = url
        self._body = body
        self.status = status
        self.headers = {"content-type": ctype}
        self.body_calls = 0

    def body(self):
        self.body_calls += 1
        return self._body


class FakeDownload:
    pass


class FakePopupPage:
    """Popup-tab stand-in: records listeners and lets tests emit events."""

    def __init__(self):
        self.handlers = {}
        self.closed = 0

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def emit(self, event, obj):
        for h in list(self.handlers.get(event, [])):
            h(obj)

    def close(self):
        self.closed += 1


class FakePage:
    """Tiny Playwright page stand-in modelled on tests/test_parallel_popup.py."""

    def __init__(self, rows=None):
        self.rows = [list(r) for r in (rows or [["1", "Sok Dara"]])]
        self.handlers = {}
        self.routes = []
        self.screenshots = []
        self.click_calls = 0
        self.click_hook = None
        self.before_classroom = ""
        self.before_roster = []
        self.context = FakeContext()
        self.clock = None

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def route(self, pattern, handler):
        self.routes.append(pattern)

    def emit(self, event, obj):
        for h in list(self.handlers.get(event, [])):
            h(obj)

    def evaluate(self, js, arg=None):
        if js == pr.FIELD_SET_JS:
            cid, term, title, rtype, _esc = arg
            return {"before_classroom": self.before_classroom,
                    "before_roster": [list(r) for r in self.before_roster],
                    "classroom": str(cid), "term": str(term),
                    "title": str(title), "rtype": rtype}
        if js == pr.SITE_POPUP_JS:
            return None
        if js == pr.DISMISS_POPUP_JS:
            return None
        if js == form_tools.STUDENT_FILL_JS:
            rows = arg[0]
            self.rows = [[str(v), str(t)] for v, t in rows]
            return {"ok": True, "before": 0, "filled": len(self.rows),
                    "readback": self.rows}
        if "btnGenerageReportCard" in str(js):
            self.click_calls += 1
            if self.click_hook:
                self.click_hook()
            return None
        return None

    def eval_on_selector_all(self, selector, js):
        if selector == "#students option":
            return self.rows
        return []

    def wait_for_timeout(self, ms):
        if self.clock is not None:
            self.clock.now += 0.5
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


class TestPopupGenerateCapture(unittest.TestCase):
    def _worker(self, page, td, logs):
        return pr._Worker(0, page, deque(), opts_for(td), logs.append,
                          lambda *a: None, None)

    def test_popup_generate_html_response_is_captured_and_consumed(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            popup = FakePopupPage()
            resp = FakeResponse()
            seen = {}

            def click_hook():
                # popup opens; its generate response is a 200 text/html
                page.emit("popup", popup)
                popup.emit("response", resp)
                seen["stashed"] = len(worker.cap["gen_resps"])
                seen["body_calls_in_handler"] = resp.body_calls
                seen["body_before_drain"] = worker.cap["body"]

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))

            self.assertEqual(seen["stashed"], 1)               # stashed, not consumed in cb
            self.assertEqual(seen["body_calls_in_handler"], 0)  # no nested sync call in handler
            self.assertIsNone(seen["body_before_drain"])
            self.assertEqual(resp.body_calls, 1)               # body read by _drain_caps
            self.assertEqual(worker.cap["gen_resps"], [])      # drained
            self.assertEqual(worker.cap["body"], CARD_HTML)
            self.assertEqual(worker.cap["n"], 1)
            self.assertEqual(rec["status"], "OK")
            self.assertTrue(any("generate #1: 200" in m for m in logs))
            self.assertTrue(any("text/html" in m for m in logs))
            expected = os.path.join(td, "9A_Term 1.html")
            self.assertTrue(os.path.exists(expected))
            with open(expected, "rb") as f:
                self.assertEqual(f.read(), CARD_HTML)
            self.assertEqual(popup.closed, 1)
            self.assertEqual(page.screenshots, [])

    def test_popup_download_logs_loudly_and_fails_class_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            popup = FakePopupPage()
            dl = FakeDownload()

            def click_hook():
                page.emit("popup", popup)
                popup.emit("download", dl)

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            started = time.monotonic()
            with patch.object(pr, "GEN_BUDGET_S", 0.2):
                drive(worker.process_class("9A", "601", rec))
            elapsed = time.monotonic() - started

            self.assertEqual(rec["status"], "POPUP_DOWNLOAD_DETECTED")
            self.assertNotEqual(rec["status"], "NO_GENERATE_RESPONSE")
            self.assertTrue(any("popup_download_detected" in m for m in logs))
            self.assertEqual(worker.cap["body"], None)
            self.assertEqual(page.click_calls, 1)              # no popup retry loop
            self.assertEqual(popup.closed, 1)
            self.assertTrue(any(path.endswith("bulk_popup_download_9A.png")
                                for path in page.screenshots))
            self.assertLess(elapsed, 2.0)                      # no 240s hang

    def test_no_popup_behaves_exactly_as_before(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            resp = FakeResponse(
                url="https://example.invalid/app/reports/report-card/generate?uid=abcdef1234567")

            def click_hook():
                # worker-page response listener path (pre-popup behavior)
                page.emit("response", resp)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            drive(worker.process_class("9A", "601", rec))

            self.assertEqual(rec["status"], "OK")
            self.assertEqual(worker.cap["uid"], "abcdef1234567")
            self.assertEqual(worker.cap["body"], CARD_HTML)
            self.assertEqual(worker.popups, [])
            self.assertFalse(worker.popup_download)
            self.assertEqual(page.click_calls, 1)
            self.assertFalse(any("popup_download_detected" in m for m in logs))
            self.assertFalse(any("popup" in m.lower() for m in logs))
            self.assertTrue(any("generate #" in m and ": 200 " in m for m in logs))
            self.assertTrue(any("pre-check #1: HTTP 200 uid='abcdef1234567'" in m
                                for m in logs))
            self.assertEqual(page.screenshots, [])
            expected = os.path.join(td, "9A_Term 1.html")
            self.assertTrue(os.path.exists(expected))
            with open(expected, "rb") as f:
                self.assertEqual(f.read(), CARD_HTML)

    def test_popup_non_html_or_non_200_generate_response_is_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page = [], FakePage()
            worker = self._worker(page, td, logs)
            popup = FakePopupPage()
            bad_status = FakeResponse(status=500)
            bad_type = FakeResponse(ctype="application/json", body=b"{}")
            other_url = FakeResponse(
                url="https://example.invalid/app/reports/report-card/status",
                ctype="application/json", body=b"{}")

            def click_hook():
                page.emit("popup", popup)
                popup.emit("response", bad_status)
                popup.emit("response", bad_type)
                popup.emit("response", other_url)

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "GEN_BUDGET_S", 0.01):
                drive(worker.process_class("9A", "601", rec))

            self.assertEqual(rec["status"], "NO_GENERATE_RESPONSE")
            self.assertEqual(worker.cap["gen_resps"], [])
            self.assertEqual(worker.cap["body"], None)


class TestPopupTabDomCapture(unittest.TestCase):
    def _worker(self, page, td, logs):
        return pr._Worker(0, page, deque(), opts_for(td), logs.append,
                          lambda *a: None, None)

    def test_generate_tab_content_is_captured_after_settle(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            tab = FakeTabPage()
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            expected = BIG_CARD_HTML.encode("utf-8")
            self.assertIsInstance(worker.cap["body"], bytes)
            self.assertEqual(worker.cap["body"], expected)
            self.assertEqual(
                worker.cap["gen"],
                f"popup-tab {len(BIG_CARD_HTML)} chars text/html")
            self.assertTrue(any("generate via popup tab:" in m for m in logs))
            self.assertTrue(any(f"{len(BIG_CARD_HTML):,} chars" in m for m in logs))
            self.assertEqual(tab.content_calls, 1)
            self.assertEqual(elapsed, 2.0)                 # settle gate, not the budget
            self.assertLess(elapsed, pr.GEN_BUDGET_S)
            self.assertEqual(tab.close_calls, 1)           # captured tab closed
            self.assertEqual(rec["status"], "OK")
            expected_path = os.path.join(td, "9A_Term 1.html")
            with open(expected_path, "rb") as f:
                self.assertEqual(f.read(), expected)

    def test_generate_tab_content_failure_retries_next_tick(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            tab = FakeTabPage(fail_times=1)
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            self.assertEqual(tab.content_calls, 2)
            self.assertTrue(any("popup generate tab content failed" in m for m in logs))
            self.assertTrue(any("generate via popup tab:" in m for m in logs))
            self.assertEqual(worker.cap["body"], BIG_CARD_HTML.encode("utf-8"))
            self.assertLess(elapsed, 5.0)                  # retried, not budget-long
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(tab.close_calls, 1)

    def test_non_generate_tab_url_is_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            tab = FakeTabPage(
                url="https://example.invalid/app/reports/report-card/status")
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "GEN_BUDGET_S", 1.0), patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            self.assertEqual(rec["status"], "NO_GENERATE_RESPONSE")
            self.assertIsNone(worker.cap["gen"])
            self.assertIsNone(worker.cap["body"])
            self.assertEqual(tab.content_calls, 0)
            self.assertFalse(any("generate via popup tab" in m for m in logs))
            self.assertLess(elapsed, 5.0)
            self.assertEqual(tab.close_calls, 0)

    # -- 2026-12-22 cross-class contamination regression tests --------------
    def test_capture_binds_to_current_uid_and_closes_only_captured_tab(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            first = FakeTabPage(html="<div>WRONG CLASS 7A</div>")
            second_uid = "0123456789abc"
            second = FakeTabPage(
                url=("https://example.invalid/app/reports/report-card/"
                     f"generate?uid={second_uid}"),
                html=BIG_CARD_HTML)
            started = clock.now

            def click_hook():
                page.context.pages.extend([first, second])
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=second_uid.encode(), ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            self.assertEqual(worker.cap["uid"], second_uid)
            self.assertEqual(worker.cap["body"], BIG_CARD_HTML.encode("utf-8"))
            self.assertTrue(any("generate via popup tab:" in m for m in logs))
            self.assertEqual(second.content_calls, 1)
            self.assertEqual(second.close_calls, 1)
            self.assertTrue(second.closed)
            self.assertEqual(first.content_calls, 0)       # other uid: never read
            self.assertEqual(first.close_calls, 0)         # other uid: never closed
            self.assertFalse(first.closed)
            self.assertEqual(elapsed, pr.POPUP_TAB_SETTLE_S)
            self.assertEqual(rec["status"], "OK")
            with open(os.path.join(td, "9A_Term 1.html"), "rb") as f:
                self.assertEqual(f.read(), BIG_CARD_HTML.encode("utf-8"))

    def test_missing_uid_skips_tab_scan_even_with_matching_tab(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            tab = FakeTabPage()                           # matching GEN_URL
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "GEN_BUDGET_S", 1.0), patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            self.assertIsNone(worker.cap["uid"])
            self.assertEqual(rec["status"], "NO_GENERATE_RESPONSE")
            self.assertIsNone(worker.cap["gen"])
            self.assertIsNone(worker.cap["body"])
            self.assertEqual(tab.content_calls, 0)
            self.assertEqual(tab.close_calls, 0)
            self.assertFalse(tab.closed)
            self.assertFalse(any("generate via popup tab" in m for m in logs))
            self.assertLess(elapsed, 5.0)

    def test_stale_tab_with_other_uid_is_never_read_or_closed(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            stale = FakeTabPage()                          # earlier class uid
            current_uid = "0123456789abc"
            started = clock.now

            def click_hook():
                page.context.pages.append(stale)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=current_uid.encode(), ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "GEN_BUDGET_S", 1.0), patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))
            elapsed = clock.now - started

            self.assertEqual(worker.cap["uid"], current_uid)
            self.assertEqual(rec["status"], "NO_GENERATE_RESPONSE")
            self.assertIsNone(worker.cap["gen"])
            self.assertIsNone(worker.cap["body"])
            self.assertEqual(stale.content_calls, 0)
            self.assertEqual(stale.close_calls, 0)
            self.assertFalse(stale.closed)
            self.assertFalse(any("generate via popup tab" in m for m in logs))
            self.assertLess(elapsed, 5.0)

    def test_uid_bound_tab_not_read_before_settle_gate(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            read_times = []

            class TimedTab(FakeTabPage):
                def content(self):
                    read_times.append(clock.now)
                    return super().content()

            tab = TimedTab()
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))

            self.assertEqual(len(read_times), 1)
            self.assertGreaterEqual(read_times[0] - started, pr.POPUP_TAB_SETTLE_S)
            self.assertEqual(read_times[0] - started, 2.0)
            self.assertEqual(tab.content_calls, 1)
            self.assertEqual(tab.close_calls, 1)
            self.assertEqual(worker.cap["body"], BIG_CARD_HTML.encode("utf-8"))
            self.assertEqual(rec["status"], "OK")

    def test_single_tab_happy_path_still_captures_and_logs(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)
            tab = FakeTabPage()
            started = clock.now

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))

            self.assertEqual(worker.cap["uid"], "abcdef1234567")
            self.assertEqual(worker.cap["body"], BIG_CARD_HTML.encode("utf-8"))
            self.assertEqual(
                worker.cap["gen"],
                f"popup-tab {len(BIG_CARD_HTML)} chars text/html")
            self.assertTrue(any(
                f"generate via popup tab: {len(BIG_CARD_HTML):,} chars text/html" in m
                for m in logs))
            self.assertEqual(tab.content_calls, 1)
            self.assertEqual(tab.close_calls, 1)
            self.assertTrue(tab.closed)
            self.assertEqual(rec["status"], "OK")
            self.assertEqual(clock.now - started, pr.POPUP_TAB_SETTLE_S)
            expected = os.path.join(td, "9A_Term 1.html")
            with open(expected, "rb") as f:
                self.assertEqual(f.read(), BIG_CARD_HTML.encode("utf-8"))

    def test_captured_tab_close_failure_is_logged_and_never_raises(self):
        with tempfile.TemporaryDirectory() as td:
            logs, page, clock = [], FakePage(), FakeClock()
            page.clock = clock
            worker = self._worker(page, td, logs)

            class StubbornTab(FakeTabPage):
                def close(self):
                    self.close_calls += 1
                    raise RuntimeError("tab already gone")

            tab = StubbornTab()

            def click_hook():
                page.context.pages.append(tab)
                page.emit("response", FakeResponse(
                    url="https://example.invalid/app/reports/report-card/pre-check",
                    body=b"abcdef1234567", ctype="text/plain"))

            page.click_hook = click_hook
            rec = {"cid": "601", "label": "9A"}
            with patch.object(pr, "time", clock):
                drive(worker.process_class("9A", "601", rec))

            self.assertEqual(worker.cap["body"], BIG_CARD_HTML.encode("utf-8"))
            self.assertTrue(any("popup generate tab close failed" in m for m in logs))
            self.assertTrue(any("generate via popup tab:" in m for m in logs))
            self.assertEqual(tab.close_calls, 1)
            self.assertEqual(rec["status"], "OK")


if __name__ == "__main__":
    unittest.main()
