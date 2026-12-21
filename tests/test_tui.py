"""Offline tests for the SIS TUI (stdlib unittest; no live site, no browser)."""
import inspect
import os
import sys
import unittest
from collections import deque
from unittest import mock

os.environ.pop("SIS_DRY_RUN", None)
PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJ not in sys.path:
    sys.path.insert(0, PROJ)

import sis_bulk  # noqa: E402  (module-level LOG fence only; no console run)
import sis_select  # noqa: E402
import login_flow  # noqa: E402
import parallel_runner  # noqa: E402
import progress_bars  # noqa: E402
from rich.cells import cell_len  # noqa: E402
from tui.console_mirror import ConsoleMirror, MirrorStream  # noqa: E402
from tui.messages import ConsoleWrite  # noqa: E402
from tui.widgets_badges import (AMBER, class_prompt, fit_cells, log_text,  # noqa: E402
                                student_prompt)


class _Out:
    def __init__(self, tty):
        self._tty = tty

    def isatty(self):
        return self._tty

    def write(self, s):
        return len(s)

    def flush(self):
        pass


class TestRouteMode(unittest.TestCase):
    """T1"""

    def _route(self, argv, env=None, tty=False):
        env = env or {}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "stdout", _Out(tty)):
            return sis_bulk.route_mode(argv)

    def test_route_mode(self):
        self.assertEqual(self._route(["--plain"], tty=True), "plain")
        self.assertEqual(self._route(["--tui"], env={"SIS_DRY_RUN": "1"}), "tui")
        self.assertEqual(self._route([], env={"SIS_TARGETS": "9A"}, tty=True), "plain")
        self.assertEqual(self._route([], env={"SIS_DRY_RUN": "1"}, tty=True), "plain")
        self.assertEqual(self._route([], tty=False), "plain")
        self.assertEqual(self._route([], tty=True), "tui")


class _StubPage:
    def on(self, *a, **k):
        pass

    def route(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        pass


class _StubWorker(parallel_runner._Worker):
    def process_class(self, label, cid, rec):
        self.proc_calls.append(label)
        rec["status"] = "OK"
        yield None


class TestCancelHook(unittest.TestCase):
    """T11"""

    def test_worker_stops_between_classes(self):
        opts = {"term": "21", "title": "T", "rtype": None, "scope": None,
                "html_dir": ".", "shot_dir": ".", "report_card_url": "x", "workers": 1}
        q = deque([("9A", "601"), ("9B", "602")])
        w = _StubWorker(0, _StubPage(), q, opts, lambda *a: None, lambda *a: None, None)
        w.proc_calls = []
        w.should_stop = lambda: bool(w.proc_calls)
        g = w.drive()
        try:
            while True:
                next(g)
        except StopIteration:
            pass
        self.assertEqual(list(w.results), ["9A"])
        self.assertEqual(list(q), [("9B", "602")])

    def test_run_classes_accepts_should_stop(self):
        sig = inspect.signature(parallel_runner.run_classes)
        self.assertIn("should_stop", sig.parameters)
        wsig = inspect.signature(parallel_runner._Worker.__init__)
        self.assertIn("should_stop", wsig.parameters)

    def test_reach_form_should_stop_immediate(self):
        self.assertIn("should_stop", inspect.signature(login_flow.reach_form).parameters)
        self.assertIn("should_stop", inspect.signature(login_flow.wait_for_manual_signin).parameters)
        self.assertFalse(login_flow.reach_form(object(), lambda *a: None, lambda *a: None,
                                              should_stop=lambda: True))


class TestMirror(unittest.TestCase):
    """T9"""

    def test_mirror_stream(self):
        replaces, commits = [], []
        mirror = ConsoleMirror(replaces.append, commits.append)
        seen = []
        stream = MirrorStream(post=lambda msg: (seen.append(msg), mirror.feed(msg.text)))

        st = progress_bars.StageLine("Loading roster 9A", out=stream)
        st.start("setting #classroom + waiting for the site to populate #students ...")
        self.assertEqual(len(replaces), 1)
        self.assertIn("Loading roster 9A", replaces[-1])
        st.renote("retrying - re-applying the class field with escalated triggers ...")
        self.assertEqual(len(replaces), 2)
        self.assertIn("retrying", replaces[-1])
        n_rep = len(replaces)
        st.finish("23 student(s)", ok=True)
        self.assertEqual(len(commits), 1)
        self.assertIn("\u2713 Loading roster 9A - 23 student(s)", commits[0])
        self.assertEqual(len(replaces), n_rep + 1)   # clear write
        self.assertEqual(replaces[-1], "")
        self.assertTrue(all(isinstance(m, ConsoleWrite) for m in seen))

        bar = progress_bars.Bar("\u2b07", "html", 2, out=stream)
        bar.advance(note="9A 1.0KB")
        self.assertEqual(len(commits), 1)            # no commit until finish
        self.assertIn("html 1/2", replaces[-1])
        bar.advance(note="9B 2.0KB")
        self.assertEqual(len(commits), 1)
        bar.finish(ok=True)
        self.assertEqual(len(commits), 2)
        self.assertIn("\u2713 html 2/2", commits[-1])


class TestKhmerNoMarkup(unittest.TestCase):
    """T10"""

    def test_khmer_cells_no_markup(self):
        name = "\u179f\u17bb\u1781 \u178a\u17b6\u179a\u17b6"
        s = fit_cells(name + " " + name, 10)
        self.assertLessEqual(cell_len(s), 10)
        self.assertTrue(s.endswith("\u2026"))
        self.assertEqual(log_text("[9A] Sok").plain, "[9A] Sok")
        prompt = student_prompt(1, "[9A] " + name, "103401", width=48)
        self.assertIn("[9A] " + name, prompt.plain)
        self.assertLessEqual(cell_len(prompt.plain), 48)
        cp = class_prompt("[9B] Khmer", "healed", 22)
        self.assertTrue(cp.plain.startswith("[9B] Khmer "))
        self.assertIn("\u25b2", cp.plain)
        self.assertIn(AMBER, str(cp.spans))


import asyncio  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

from rich.text import Text  # noqa: E402
from textual.widgets import (Button, Input, RadioButton, RadioSet, RichLog,  # noqa: E402
                             Static)
from textual.widgets import SelectionList  # noqa: E402

import sis_pipeline  # noqa: E402
from tests.fake_bridge import FakeBridge  # noqa: E402
from tui import adapters  # noqa: E402
from tui.app import ExtractApp  # noqa: E402
from tui.messages import (BridgeEvent, EV_CLASS_DONE, EV_DONE, EV_ERROR,  # noqa: E402
                          EV_FAIL, EV_OK, EV_STAGE, JOB_CONNECT, JOB_FINISH,
                          JOB_INVENTORY, JOB_ROSTER, JOB_RUN)
from tui.screens_classes import ClassScreen  # noqa: E402
from tui.screens_connect import ConnectScreen  # noqa: E402
from tui.screens_run import RunScreen  # noqa: E402
from tui.screens_setup import SetupScreen  # noqa: E402
from tui.screens_students import StudentScreen  # noqa: E402
from tui.state import Inventory, RosterState  # noqa: E402

INV = Inventory(
    classes=[("9A", "687"), ("9B", "688"), ("10C", "689"), ("9A ខ្មែរ", "690")],
    live_types=[("Detailed", "D"), ("Basic", "B")],
    controls=[{"kind": "checkbox", "name": "summative", "label": "Summative",
               "value": "1"},
              {"kind": "checkbox", "name": "formative", "label": "Formative",
               "value": "2"}],
)
INV2 = Inventory(classes=[("9A", "687"), ("9B", "688")],
                 live_types=[("Basic", "B")], controls=[])
INV3 = Inventory(classes=[("10C", "689"), ("9B", "688"), ("9A", "687")],
                 live_types=[("Basic", "B")], controls=[])


def s_text(static) -> str:
    c = static.content
    if isinstance(c, str):
        return c
    plain = getattr(c, "plain", None)
    return plain if plain is not None else str(c)


def log_lines(screen):
    return [s.text for s in screen.query_one("#log", RichLog).lines]


def log_styles(screen):
    out = []
    for s in screen.query_one("#log", RichLog).lines:
        segs = getattr(s, "_segments", []) or getattr(s, "segments", [])
        out.append(" ".join(str(getattr(seg, "style", "")) for seg in segs))
    return out


class TuiCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = {k: os.environ.pop(k) for k in list(os.environ)
                           if k.startswith("SIS_")}
        self._td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._td, True)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._saved_env.items():
            os.environ[k] = v

    def make_app(self, bridge=None):
        b = bridge if bridge is not None else FakeBridge()
        app = ExtractApp(bridge=b, log_path=os.path.join(self._td, "bulk_log.txt"))
        app.result_path = os.path.join(self._td, "bulk_result.json")
        return app, b

    async def deliver(self, app, pilot, job, name, payload=None, n=4):
        app.post_message(BridgeEvent(job, name, payload))
        for _ in range(n):
            await pilot.pause()

    async def reach_setup(self, app, pilot, inv=INV):
        await pilot.pause()
        await self.deliver(app, pilot, JOB_CONNECT, EV_OK, (True, "ok"))
        await self.deliver(app, pilot, JOB_INVENTORY, EV_DONE, inv)
        return app.screen

    async def next_setup(self, pilot, n=1):
        """Advance n setup steps via the REAL R2 continuous flow: choice steps
        commit by clicking the RadioSet option, text steps by Enter submitting
        the focused Input. There is no Next button any more."""
        for _ in range(n):
            scr = pilot.app.screen
            if not isinstance(scr, SetupScreen):
                return  # setup already finished (ClassScreen)
            heading = s_text(scr.query_one("#heading", Static))
            if "Organise output by" in heading:
                await pilot.click("#mode-class")   # preselected: idempotent click commit
            elif "Report type" in heading:
                await pilot.press("enter")         # commits the highlighted option
            elif "Assessment scope" in heading:
                await pilot.click("#scope-none")   # mouse commit of the default scope
            else:
                await pilot.press("enter")         # term/title: Input focused, valid default
            for _ in range(4):
                await pilot.pause()

    async def reach_classes(self, app, pilot, inv=INV):
        await self.reach_setup(app, pilot, inv)
        await self.next_setup(pilot, 5)
        return app.screen


class TestSetupScreens(TuiCase):
    """T2 + T3"""

    def test_setup_defaults(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                self.assertIsInstance(setup, SetupScreen)
                # sequential stepper: one decision per screen, Step X of Y
                self.assertIn("Step 1 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertEqual(setup.query_one("#mode", RadioSet).pressed_button.id,
                                 "mode-class")
                self.assertTrue(setup.query_one("#step-mode").display)
                self.assertFalse(setup.query_one("#step-term").display)
                self.assertIn("Default: class",
                              s_text(setup.query_one("#hint-mode", Static)))
                footer = s_text(setup.query_one("#footer", Static))
                self.assertIn("Up/Down choose", footer)
                self.assertIn("Enter continues", footer)
                self.assertNotIn("Quit", footer)
                await self.next_setup(pilot, 1)
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertTrue(setup.query_one("#step-term").display)
                self.assertEqual(setup.query_one("#term", Input).value, "1")
                self.assertIn("Default: 1",
                              s_text(setup.query_one("#hint-term", Static)))
                await self.next_setup(pilot, 1)
                self.assertIn("Step 3 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertEqual(setup.query_one("#title", Input).value,
                                 "Term 1 Report Card")
                self.assertIn("Default: Term 1 Report Card",
                              s_text(setup.query_one("#hint-title", Static)))
                await self.next_setup(pilot, 1)
                self.assertIn("Step 4 of 5", s_text(setup.query_one("#heading", Static)))
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Basic")
                self.assertIn("Default: Basic",
                              s_text(setup.query_one("#hint-rtype", Static)))
                await self.next_setup(pilot, 1)
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                sc = setup.query_one("#scope", RadioSet).pressed_button
                self.assertEqual(sc.id, "scope-none")
                footer = s_text(setup.query_one("#footer", Static))
                self.assertIn("Back", footer)
                self.assertIn("Quit", footer)
        asyncio.run(scenario())

    def test_setup_validation(self):
        with mock.patch.dict(os.environ, {"SIS_REPORT_TYPE": "nope",
                                          "SIS_ASSESSMENT_SCOPE": "sf"}, clear=False):
            d = adapters.setup_defaults([("Detailed", "D"), ("Basic", "B")], [])
            self.assertEqual(d["scope"], ["summative", "formative"])
            self.assertIsNone(d["report_type_label"])
            self.assertIsNone(d["report_type_value"])

        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                await self.next_setup(pilot, 1)   # term step
                # invalid term -> warn + stay (Enter submits the focused Input)
                term = setup.query_one("#term", Input)
                term.value = "abc"
                await pilot.pause()
                await pilot.press("enter")
                for _ in range(3):
                    await pilot.pause()
                self.assertIs(app.screen, setup)
                self.assertIn("numeric", s_text(setup.query_one("#warn", Static)))
                # valid term 2 re-derives title while untouched
                term = setup.query_one("#term", Input)
                term.value = "2"
                for _ in range(3):
                    await pilot.pause()
                title = setup.query_one("#title", Input)
                self.assertEqual(title.value, "Term 2 Report Card")
                # touched title is preserved across term changes
                title.value = "Custom"
                await pilot.pause()
                term.value = "1"
                for _ in range(3):
                    await pilot.pause()
                self.assertEqual(title.value, "Custom")
                # walk to the assessment-scope step
                await self.next_setup(pilot, 3)
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                # scope Other via REAL click: enables the custom input, stays put
                await pilot.click("#scope-other")
                for _ in range(3):
                    await pilot.pause()
                self.assertIs(app.screen, setup)
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertFalse(setup.query_one("#scope_custom", Input).disabled)
                # empty names + Enter -> warn + stay (existing validation kept)
                await pilot.press("enter")
                for _ in range(3):
                    await pilot.pause()
                self.assertIs(app.screen, setup)
                self.assertIn("No names entered",
                              s_text(setup.query_one("#warn", Static)))
                # typing names + Enter finishes setup
                setup.query_one("#scope_custom", Input).value = "summative"
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, ClassScreen)
                self.assertEqual(app.cfg.scope, ["summative"])
        asyncio.run(scenario())

    def test_setup_has_no_next_button(self):
        """R2: NO Button widget on any wizard step; footer copy matches the
        real continuous-flow interaction (item 6 + item 9 strengthening).
        R3 re-expression: footers now LEAD WITH ARROWS - "Esc Back" became
        "Left Back" and choice steps show "Right/Enter continues"; the
        no-Button assertion and the step-1 forbid rules are kept intact."""
        expected = [
            ("Step 1 of 5 · Organise output by",
             ["Up/Down choose", "Right/Enter continues"], ["Back", "Quit"]),
            ("Step 2 of 5 · Which term?",
             ["Left Back", "Enter submit"], ["Quit"]),
            ("Step 3 of 5 · Report card title",
             ["Left Back", "Enter submit"], ["Quit"]),
            ("Step 4 of 5 · Report type",
             ["Left Back", "Up/Down choose", "Right/Enter continues"], ["Quit"]),
            ("Step 5 of 5 · Assessment scope",
             ["Left Back", "Up/Down choose", "Right/Enter continues",
              "Ctrl+Q Quit"], []),
        ]

        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for i, (head, want, forbid) in enumerate(expected):
                    self.assertIn(head, s_text(setup.query_one("#heading", Static)))
                    footer = s_text(setup.query_one("#footer", Static))
                    for frag in want:
                        self.assertIn(frag, footer)
                    for frag in forbid:
                        self.assertNotIn(frag, footer)
                    self.assertEqual(list(setup.query(Button)), [],
                                     f"Button widget found on {head}")
                    if i < len(expected) - 1:
                        await self.next_setup(pilot, 1)
        asyncio.run(scenario())

    def test_choice_commit_is_idempotent(self):
        """R2 trap (item 8): committing the ALREADY-highlighted option fires no
        RadioSet.Changed, yet the wizard must still advance - Enter and click
        both commit-and-advance; Up/Down move the highlight; Esc-back kept."""

        async def enter_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for _ in range(2):
                    await pilot.pause()   # let _focus_current land on #mode
                self.assertIn("Step 1 of 5", s_text(setup.query_one("#heading", Static)))
                # "class" is preselected: Enter fires no Changed, must advance
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertTrue(setup.query_one("#step-term").display)

        async def click_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for _ in range(2):
                    await pilot.pause()
                await pilot.click("#mode-class")   # already selected -> no Changed
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))

        async def highlight_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for _ in range(2):
                    await pilot.pause()
                await pilot.press("down")          # highlight moves to "student"
                await pilot.pause()
                await pilot.press("enter")         # commits the highlighted option
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("escape")        # R1 Esc-back mechanism kept
                for _ in range(3):
                    await pilot.pause()
                self.assertIn("Step 1 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertEqual(setup.query_one("#mode", RadioSet).pressed_button.id,
                                 "mode-student")

        asyncio.run(enter_scenario())
        asyncio.run(click_scenario())
        asyncio.run(highlight_scenario())

    def test_rtype_and_scope_auto_advance(self):
        """Choice steps advance with NO second confirm; a scope click finishes
        setup immediately (items 2 + 9 strengthening)."""

        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                await self.next_setup(pilot, 3)   # mode -> term -> title -> rtype
                self.assertIn("Step 4 of 5 · Report type",
                              s_text(setup.query_one("#heading", Static)))
                # Up/Down + Enter commits the highlighted (non-default) option
                await pilot.press("up")
                await pilot.pause()
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("escape")       # back to rtype: choice committed
                for _ in range(3):
                    await pilot.pause()
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Detailed")
                await self.next_setup(pilot, 1)   # forward to the scope step
                await pilot.click("#scope-all")   # mouse commit finishes setup
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, ClassScreen)
                self.assertEqual(app.cfg.scope, "all")
        asyncio.run(scenario())


class TestR3WizardArrows(TuiCase):
    """R3 item 1: LEFT = back one step (exact alias of the Esc-back action),
    RIGHT = commit/advance, Up/Down keep moving the highlight; answers
    survive a round trip."""

    def test_right_advances_choice_step_idempotent(self):
        """Right on a choice step commits the highlighted option and advances -
        even when that option was ALREADY committed (idempotent trap)."""

        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for _ in range(2):
                    await pilot.pause()   # let _focus_current land on #mode
                self.assertIn("Step 1 of 5", s_text(setup.query_one("#heading", Static)))
                # "class" is preselected AND highlighted: Right must still
                # commit-and-advance (no RadioSet.Changed fires, yet it moves)
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertTrue(setup.query_one("#step-term").display)
        asyncio.run(scenario())

    def test_left_back_preserves_answers(self):
        """Left from step 2 shows step 1; typed term/title and the committed
        mode survive the round trip. Right also submits text steps."""

        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                for _ in range(2):
                    await pilot.pause()
                # step 1 (choice): Down highlights "student", Right commits it
                await pilot.press("down")
                await pilot.pause()
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                # step 2 (text): type term 2; Right submits the value
                setup.query_one("#term", Input).value = "2"
                await pilot.pause()
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 3 of 5", s_text(setup.query_one("#heading", Static)))
                # step 3 (text): custom title, then Left back twice to step 1
                setup.query_one("#title", Input).value = "My Custom Title"
                await pilot.pause()
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertEqual(setup.query_one("#term", Input).value, "2")
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIn("Step 1 of 5", s_text(setup.query_one("#heading", Static)))
                # the step-1 answer survived: "student" is still committed
                self.assertEqual(setup.query_one("#mode", RadioSet).pressed_button.id,
                                 "mode-student")
                # forward again with Right (idempotent commit of "student"),
                # then Right submits the term step; the title round-tripped
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 3 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertEqual(setup.query_one("#title", Input).value,
                                 "My Custom Title")
        asyncio.run(scenario())


class TestClassScreen(TuiCase):
    """T4"""

    def test_class_picker_badges(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV3)
                self.assertIsInstance(scr, ClassScreen)
                sl = scr.query_one("#classes", SelectionList)
                self.assertEqual(sl.option_count, len(INV3.classes))
                expected = [cid for _lab, cid in sorted(
                    INV3.classes, key=lambda lc: (sis_select.grade_of(lc[0]), lc[0]))]
                got = [sl.get_option_at_index(i).value for i in range(sl.option_count)]
                self.assertEqual(got, expected)

                await pilot.press("space")
                await pilot.pause()
                self.assertEqual(len(sl.selected), 1)
                await pilot.press("space")
                await pilot.pause()
                self.assertEqual(len(sl.selected), 0)
                await pilot.press("a")
                await pilot.pause()
                self.assertEqual(len(sl.selected), len(INV3.classes))
                await pilot.press("n")
                await pilot.pause()
                self.assertEqual(len(sl.selected), 0)

                app.rosters["687"] = RosterState(status="healed", count=0, healed=True)
                app.rosters["688"] = RosterState(status="failed", count=0, healed=False)
                scr.refresh_rosters()
                await pilot.pause()
                prompts = {sl.get_option_at_index(i).value:
                           sl.get_option_at_index(i).prompt
                           for i in range(sl.option_count)}
                self.assertIn("\u25b2", prompts["687"].plain)
                self.assertIn("209,154,0", " ".join(str(sp.style)
                                                    for sp in prompts["687"].spans))
                self.assertIn("\u2717", prompts["688"].plain)
        asyncio.run(scenario())

    def test_arrow_keys_back_and_confirm(self):
        """R3 item 2: Left = back (alias of the existing Esc-back action),
        Right = confirm (alias of the existing Enter-confirm action)."""

        async def back_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV)
                self.assertIsInstance(scr, ClassScreen)
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIsInstance(app.screen, SetupScreen)
        asyncio.run(back_scenario())

        async def confirm_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV)
                scr.action_select_all_classes()
                await pilot.pause()
                await pilot.press("right")   # Right = confirm -> run starts
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
        asyncio.run(confirm_scenario())


class TestStudentScreen(TuiCase):
    """T5"""

    def test_student_flow(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV3)
                # real user path: clicking the option commits AND advances (R2)
                await pilot.click("#mode-student")
                for _ in range(3):
                    await pilot.pause()
                await self.next_setup(pilot, 4)
                classes = app.screen
                self.assertIsInstance(classes, ClassScreen)
                classes.action_select_all_classes()
                await pilot.pause()
                classes.action_confirm()
                for _ in range(4):
                    await pilot.pause()
                scr = app.screen
                self.assertIsInstance(scr, StudentScreen)
                self.assertIn("Type numbers, IDs, or all - comma separated",
                              s_text(scr.query_one("#roster-hint", Static)))
                self.assertIsInstance(scr.query_one("#student-tokens", Input), Input)
                # targets sorted by (grade,label): 9A(687), 9B(688), 10C(689)
                self.assertEqual([l for l, _ in app.cfg.targets], ["9A", "9B", "10C"])
                self.assertEqual(br.jobs.count("roster"), 1)

                # 9A ok (with Khmer name)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "Sok Dara"), ("102", "សុខ ដារា")], False))
                self.assertEqual(br.jobs.count("roster"), 2)
                self.assertEqual(app.rosters["687"].status, "loaded")
                # 9B fails
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE, ([], False))
                self.assertEqual(br.jobs.count("roster"), 3)
                self.assertEqual(app.rosters["688"].status, "failed")
                self.assertTrue(any("FIELD_SET_FAILED_STUDENTS" in ln
                                    for ln in log_lines(scr)))
                # 10C ok
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("301", "Chan")], True))
                self.assertEqual(app.rosters["689"].status, "healed")

                sl = scr.query_one("#students", SelectionList)
                # 3 headers + 2 + 0 + 1 students
                self.assertEqual(sl.option_count, 6)
                prompts = [sl.get_option_at_index(i).prompt.plain
                           for i in range(sl.option_count)]
                self.assertTrue(any("Grade 9 · 9A (2)" in p for p in prompts))
                self.assertTrue(sl.get_option_at_index(0).disabled)

                # grade filter 9 hides 10C
                g = scr.query_one("#grade-filter", Input)
                g.value = "9"
                for _ in range(3):
                    await pilot.pause()
                prompts = [sl.get_option_at_index(i).prompt.plain
                           for i in range(sl.option_count)]
                self.assertFalse(any("10C" in p for p in prompts))
                self.assertEqual(sl.option_count, 4)

                # failed class blocks enter
                scr.action_confirm()
                await pilot.pause()
                self.assertIs(app.screen, scr)
                warn = s_text(scr.query_one("#warn", Static))
                self.assertIn("roster never loaded", warn)
                self.assertIn("9B", warn)

                # r re-submits the failed roster
                scr.action_retry_failed()
                for _ in range(3):
                    await pilot.pause()
                self.assertEqual(br.jobs.count("roster"), 4)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE, ([("201", "B")], False))
                self.assertEqual(app.rosters["688"].status, "loaded")

                # clear filter, select 2 students, enter
                g.value = ""
                for _ in range(3):
                    await pilot.pause()
                sl.select(("687", "101"))
                sl.select(("687", "102"))
                for _ in range(3):
                    await pilot.pause()
                scr.action_confirm()
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
                self.assertEqual(app.cfg.students, {
                    "9A": [("101", "Sok Dara"), ("102", "សុខ ដារា")],
                    "9B": [],
                    "10C": [],
                })
        asyncio.run(scenario())

    def test_arrow_keys_and_input_cursor(self):
        """R3 item 2 on StudentScreen: Left = back, Right = confirm when the
        list (or nothing) holds focus; a FOCUSED Input keeps its native
        cursor left/right instead (non-priority bindings, per spec)."""

        async def _reach_students(app, pilot):
            setup = await self.reach_setup(app, pilot, INV3)
            await pilot.click("#mode-student")   # student mode
            for _ in range(3):
                await pilot.pause()
            await self.next_setup(pilot, 4)
            classes = app.screen
            classes.action_select_all_classes()
            await pilot.pause()
            classes.action_confirm()
            for _ in range(4):
                await pilot.pause()
            scr = app.screen
            self.assertIsInstance(scr, StudentScreen)
            return scr

        async def back_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await _reach_students(app, pilot)
                # default state after mount: the token Input auto-focuses and
                # KEEPS its native cursor left/right (documented R3 shadow -
                # non-priority screen bindings must not supersede it)
                self.assertIsInstance(app.focused, Input)
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIsInstance(app.screen, StudentScreen)
                # with focus off the Inputs, Left = back to classes
                app.set_focus(None)
                await pilot.pause()
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIsInstance(app.screen, ClassScreen)
        asyncio.run(back_scenario())

        async def confirm_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await _reach_students(app, pilot)
                # finish roster loading: 9A, 9B, 10C all ok
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "Sok")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("201", "Chan")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("301", "Da")], False))
                for _ in range(4):
                    await pilot.pause()
                # a focused Input keeps cursor left/right: NO navigation
                tok = scr.query_one("#student-tokens", Input)
                tok.focus()
                await pilot.pause()
                await pilot.press("right")
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIsInstance(app.screen, StudentScreen)
                # select one student, drop focus, Right confirms -> run starts
                sl = scr.query_one("#students", SelectionList)
                sl.select(("687", "101"))
                for _ in range(3):
                    await pilot.pause()
                app.set_focus(None)
                await pilot.pause()
                await pilot.press("right")      # Right = confirm -> run starts
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
        asyncio.run(confirm_scenario())


class TestRunScreen(TuiCase):
    """T6 + T7 + T8"""

    async def _reach_run(self, app, pilot, inv=INV2):
        scr = await self.reach_classes(app, pilot, inv)
        scr.action_select_all_classes()
        await pilot.pause()
        scr.action_confirm()
        for _ in range(4):
            await pilot.pause()
        return app.screen

    def test_run_stage_bar_mirror(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self._reach_run(app, pilot, INV2)
                self.assertIsInstance(scr, RunScreen)
                # run hierarchy: big step line, upcoming list, collapsed log
                self.assertIn("step 1 of 3", s_text(scr.query_one("#step", Static)))
                self.assertIn("Generate report cards",
                              s_text(scr.query_one("#upcoming", Static)))
                logw = scr.query_one("#log", RichLog)
                self.assertIn("collapsed", logw.classes)
                self.assertIn("Press l", s_text(scr.query_one("#log-hint", Static)))
                await pilot.press("l")
                await pilot.pause()
                self.assertNotIn("collapsed", logw.classes)
                self.assertIn("hide", s_text(scr.query_one("#log-hint", Static)))
                await pilot.press("l")
                await pilot.pause()
                self.assertIn("collapsed", logw.classes)
                # class-mode roster prefetch: 9A then 9B
                self.assertEqual(br.jobs.count("roster"), 1)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "A"), ("102", "B")], False))
                self.assertEqual(br.jobs.count("roster"), 2)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE, ([("201", "C")], False))
                self.assertEqual(br.jobs[-1], JOB_RUN)
                self.assertEqual(br.jobs.count("run"), 1)

                await self.deliver(app, pilot, JOB_RUN, EV_STAGE,
                                   ("fanout", "2 page(s) / 2 class(es)"))
                status = s_text(scr.query_one("#status", Static))
                self.assertIn("Starting workers", status)
                self.assertIn("page(s)", status)
                await self.deliver(app, pilot, JOB_RUN, EV_STAGE,
                                   ("worker-ready", ""))
                self.assertIn("page(s) ready", s_text(scr.query_one("#status", Static)))
                await self.deliver(app, pilot, JOB_RUN, EV_STAGE, ("class-start", "9A"))
                self.assertIn("Generating 9A ... step 2 of 3",
                              s_text(scr.query_one("#step", Static)))
                lines = log_lines(scr)
                self.assertTrue(any("\u2713 Starting workers - first class 9A - generating" in ln
                                    for ln in lines))
                self.assertEqual(s_text(scr.query_one("#status", Static)), "")

                await self.deliver(app, pilot, JOB_RUN, EV_CLASS_DONE,
                                   ("9A", {"cid": "687", "label": "9A",
                                           "file": "9A_Term 1.html", "bytes": 1024,
                                           "status": "OK"}))
                self.assertIn("html 1/2", s_text(scr.query_one("#status", Static)))
                await self.deliver(app, pilot, JOB_RUN, EV_CLASS_DONE,
                                   ("9B", {"cid": "688", "label": "9B",
                                           "file": "9B_Term 1.html", "bytes": 2048,
                                           "status": "OK"}))
                self.assertIn("html 2/2", s_text(scr.query_one("#status", Static)))

                results = {
                    "9A": {"cid": "687", "label": "9A", "file": "9A_Term 1.html",
                           "bytes": 1024, "status": "OK"},
                    "9B": {"cid": "688", "label": "9B", "file": "9B_Term 1.html",
                           "bytes": 2048, "status": "OK"},
                }
                await self.deliver(app, pilot, JOB_RUN, EV_DONE,
                                   (results, ["a.html", "b.html"]))
                self.assertEqual(br.jobs[-1], JOB_FINISH)
                lines = log_lines(scr)
                self.assertTrue(any("\u2713 html 2/2" in ln for ln in lines))
                self.assertEqual(len(lines), len(set(lines)))
                # simulate the finish job's say verdicts + done
                await self.deliver(app, pilot, JOB_FINISH, "say",
                                   "BULK_OK_CLASSES=2/2")
                await self.deliver(app, pilot, JOB_FINISH, "say",
                                   "BULK_RESULT: ALL OK")
                await self.deliver(app, pilot, JOB_FINISH, EV_DONE,
                                   {"n_ok": 2, "n_targets": 2, "split_records": {},
                                    "pdf_ran": False, "pdf_fail": 0})
                lines = log_lines(scr)
                self.assertEqual(sum(1 for ln in lines if "BULK_OK_CLASSES=2/2" in ln), 1)
                self.assertEqual(len(lines), len(set(lines)))
                self.assertEqual(s_text(scr.query_one("#status", Static)), "")
                summary = s_text(scr.query_one("#summary", Static))
                self.assertIn("Done", summary)
                self.assertIn("Classes OK 2/2", summary)
                self.assertIn("PDFs exported 0/0", summary)
                self.assertIn("Student cards split 0/0", summary)
                self.assertIn("Files in:", summary)
                # R3 re-expression: the finished screen no longer offers a bare
                # "Esc Quit" footer - it shows the What-next? choice keys.
                # Asserting the exact new pairs (and that the stale active-run
                # "Cancel" hint is gone) is strictly stronger than the old
                # single "Quit" fragment check.
                footer = s_text(scr.query_one("#footer", Static))
                self.assertIn("Up/Down choose", footer)
                self.assertIn("Right/Enter select", footer)
                self.assertIn("Esc Exit", footer)
                self.assertNotIn("Cancel", footer)
        asyncio.run(scenario())

    def test_healed_visible(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self._reach_run(app, pilot, INV2)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "A")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("201", "B")], False))
                self.assertEqual(br.jobs[-1], JOB_RUN)
                await self.deliver(app, pilot, JOB_RUN, EV_CLASS_DONE,
                                   ("9A", {"cid": "687", "label": "9A",
                                           "file": "9A_Term 1.html", "bytes": 100,
                                           "status": "OK", "healed": True}))
                self.assertEqual(app.rosters["687"].status, "healed")
                self.assertTrue(app.rosters["687"].healed)
                agg = s_text(scr.query_one("#selfheal", Static))
                self.assertIn("healed 1", agg)
                self.assertIn("failed 0", agg)
                lines = log_lines(scr)
                styles = log_styles(scr)
                idx = next(i for i, ln in enumerate(lines)
                           if "STUDENT_LIST_NOT_AUTOLOADED" in ln)
                self.assertIn("\u25b2", lines[idx])
                self.assertIn("d19a00", styles[idx])

                await self.deliver(app, pilot, JOB_RUN, EV_CLASS_DONE,
                                   ("9B", {"cid": "688", "label": "9B",
                                           "status": "FIELD_SET_FAILED"}))
                lines = log_lines(scr)
                styles = log_styles(scr)
                idx = next(i for i, ln in enumerate(lines)
                           if "FIELD_SET_FAILED" in ln and ln.startswith("\u2717"))
                self.assertIn("red", styles[idx])

                await self.deliver(app, pilot, JOB_RUN, EV_DONE,
                                   ({"9A": {"status": "OK", "label": "9A",
                                            "cid": "687", "file": "9A_Term 1.html"},
                                     "9B": {"status": "FIELD_SET_FAILED",
                                            "label": "9B", "cid": "688"}}, []))
                await self.deliver(app, pilot, JOB_FINISH, EV_DONE,
                                   {"n_ok": 1, "n_targets": 2, "split_records": {},
                                    "pdf_ran": False, "pdf_fail": 0})
                summary = scr.query_one("#summary", Static).content
                self.assertIn("healed", getattr(summary, "plain", str(summary)))
                self.assertIn(AMBER, str(getattr(summary, "spans", "")))
        asyncio.run(scenario())

    def test_escape_cancel(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self._reach_run(app, pilot, INV2)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "A")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("201", "B")], False))
                self.assertEqual(br.jobs[-1], JOB_RUN)

                await pilot.press("escape")
                for _ in range(3):
                    await pilot.pause()
                self.assertTrue(app.cancel_requested)
                self.assertTrue(br.cancelled())
                lines = log_lines(scr)
                styles = log_styles(scr)
                idx = next(i for i, ln in enumerate(lines)
                           if "Cancellation requested" in ln)
                self.assertIn("d19a00", styles[idx])

                await self.deliver(app, pilot, JOB_RUN, EV_DONE, (
                    {"9A": {"cid": "687", "label": "9A", "status": "OK"},
                     "9B": {"cid": "688", "label": "9B", "status": "NOT_PROCESSED"}},
                    []))
                self.assertNotIn(JOB_FINISH, br.jobs)
                self.assertTrue(os.path.exists(app.result_path))
                with open(app.result_path, encoding="utf-8") as f:
                    data = json.load(f)
                self.assertEqual(data["9B"]["status"], "NOT_PROCESSED")
                summary = s_text(scr.query_one("#summary", Static))
                self.assertIn("Cancelled", summary)
                self.assertIn("BULK_RESULT: CHECK FAILURES", summary)
                self.assertTrue(any("BULK_OK_CLASSES=1/2" in ln
                                    for ln in log_lines(scr)))
                self.assertEqual(app.rosters["688"].status, "pending")

                await pilot.press("escape")
                await pilot.pause()
            self.assertEqual(app.return_code, 0)
        asyncio.run(scenario())


class TestR3EndOfRunChoice(TuiCase):
    """R3 item 3: every terminal path (Done / Cancelled / Failed) shows a
    two-option "What next?" choice; the app neither exits nor waits silently.
    Extract again -> fresh setup wizard with DEFAULT values; Exit -> exit(0)."""

    async def _cancel_finish(self, app, pilot, inv=INV2):
        """Reach RunScreen and finish it via the cancel epilogue (fastest
        offline terminal path); returns the finished RunScreen."""
        scr = await self.reach_classes(app, pilot, inv)
        scr.action_select_all_classes()
        await pilot.pause()
        scr.action_confirm()
        for _ in range(4):
            await pilot.pause()
        run = app.screen
        self.assertIsInstance(run, RunScreen)
        await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                           ([("101", "A")], False))
        await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                           ([("201", "B")], False))
        await pilot.press("escape")          # Esc DURING the run stays Cancel
        for _ in range(3):
            await pilot.pause()
        self.assertTrue(app.cancel_requested)
        await self.deliver(app, pilot, JOB_RUN, EV_DONE, (
            {"9A": {"cid": "687", "label": "9A", "status": "OK"},
             "9B": {"cid": "688", "label": "9B", "status": "NOT_PROCESSED"}},
            []))
        for _ in range(4):
            await pilot.pause()
        self.assertTrue(run.finished)
        return run

    def test_finished_shows_choice_and_does_not_self_exit(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                run = await self._cancel_finish(app, pilot)
                # the app did NOT exit by itself and stayed on the run screen
                self.assertIsNone(app.return_code)
                self.assertIsInstance(app.screen, RunScreen)
                self.assertTrue(run.query_one("#summary", Static).display)
                # the two-option What-next? choice is visible, radio-styled
                self.assertTrue(run.query_one("#next-wrap").display)
                self.assertIn("What next?",
                              s_text(run.query_one("#next-label", Static)))
                nxt = run.query_one("#next", RadioSet)
                labels = [str(b.label) for b in nxt.query(RadioButton)]
                self.assertEqual(labels, ["Extract again", "Exit"])
                # "Extract again" starts highlighted (first option)
                selected = [b for b in nxt.query(RadioButton)
                            if "-selected" in b.classes]
                self.assertEqual([str(b.label) for b in selected],
                                 ["Extract again"])
                footer = s_text(run.query_one("#footer", Static))
                self.assertIn("Up/Down choose", footer)
                self.assertIn("Right/Enter select", footer)
                self.assertIn("Esc Exit", footer)
                # Left does nothing here: highlight and screen unchanged
                await pilot.press("left")
                for _ in range(3):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
                selected = [b for b in nxt.query(RadioButton)
                            if "-selected" in b.classes]
                self.assertEqual([str(b.label) for b in selected],
                                 ["Extract again"])
                # still open after more idle time: no silent auto-exit
                for _ in range(5):
                    await pilot.pause()
                self.assertIsNone(app.return_code)
                self.assertIsInstance(app.screen, RunScreen)
        asyncio.run(scenario())

    def test_extract_again_fresh_defaults(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                # answer the wizard with NON-default values first
                setup = await self.reach_setup(app, pilot, INV2)
                for _ in range(2):
                    await pilot.pause()
                await pilot.press("right")       # step 1 -> 2 (commit mode)
                for _ in range(4):
                    await pilot.pause()
                setup.query_one("#term", Input).value = "2"
                await pilot.pause()
                await pilot.press("right")       # submit term -> step 3
                for _ in range(4):
                    await pilot.pause()
                setup.query_one("#title", Input).value = "Legacy Title"
                await pilot.pause()
                await pilot.press("right")       # submit title -> step 4
                for _ in range(4):
                    await pilot.pause()
                await pilot.press("right")       # rtype: commit default -> 5
                for _ in range(4):
                    await pilot.pause()
                await pilot.click("#scope-none")  # mouse commit finishes setup
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, ClassScreen)
                # run it and finish via cancel so the choice card shows
                scr = app.screen
                scr.action_select_all_classes()
                await pilot.pause()
                scr.action_confirm()
                for _ in range(4):
                    await pilot.pause()
                run = app.screen
                self.assertIsInstance(run, RunScreen)
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "A")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("201", "B")], False))
                await pilot.press("escape")
                for _ in range(3):
                    await pilot.pause()
                await self.deliver(app, pilot, JOB_RUN, EV_DONE, (
                    {"9A": {"cid": "687", "label": "9A", "status": "OK"},
                     "9B": {"cid": "688", "label": "9B",
                            "status": "NOT_PROCESSED"}}, []))
                for _ in range(4):
                    await pilot.pause()
                self.assertTrue(run.finished)
                # choose "Extract again" (already highlighted) via Right
                await pilot.press("right")
                for _ in range(4):
                    await pilot.pause()
                fresh = app.screen
                self.assertIsInstance(fresh, SetupScreen)
                self.assertIsNot(fresh, setup)   # a NEW instance, not reused
                self.assertIn("Step 1 of 5",
                              s_text(fresh.query_one("#heading", Static)))
                # DEFAULT values - the previous answers are NOT carried over
                self.assertEqual(fresh.query_one("#term", Input).value, "1")
                self.assertEqual(fresh.query_one("#title", Input).value,
                                 "Term 1 Report Card")
                self.assertEqual(
                    fresh.query_one("#mode", RadioSet).pressed_button.id,
                    "mode-class")
                self.assertIn("Default: 1",
                              s_text(fresh.query_one("#hint-term", Static)))
        asyncio.run(scenario())

    def test_exit_option_closes_app(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await self._cancel_finish(app, pilot)
                await pilot.press("down")        # highlight "Exit"
                await pilot.pause()
                await pilot.press("enter")       # Enter commits the option
                for _ in range(3):
                    await pilot.pause()
            self.assertEqual(app.return_code, 0)
        asyncio.run(scenario())


class TestConnectScreen(TuiCase):
    """T12"""

    def test_connect_cancel(self):
        async def escape_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                self.assertIsInstance(app.screen, ConnectScreen)
                await pilot.press("escape")
                for _ in range(3):
                    await pilot.pause()
            self.assertTrue(br.cancelled())
            self.assertEqual(app.return_code, 0)

        async def fail_scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                await self.deliver(app, pilot, JOB_CONNECT, EV_FAIL, "timeout")
                self.assertIsInstance(app.screen, ConnectScreen)
                text = s_text(app.screen.query_one("#status", Static)).lower()
                self.assertIn("retry", text)
                self.assertIn("esc", text)

        asyncio.run(escape_scenario())
        asyncio.run(fail_scenario())


if __name__ == "__main__":
    unittest.main()
