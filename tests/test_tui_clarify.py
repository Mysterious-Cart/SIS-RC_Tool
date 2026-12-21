"""Tests for the TUI picker/Enter and report-type digit clarifications."""
import asyncio
import os
import sys
import unittest

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJ not in sys.path:
    sys.path.insert(0, PROJ)

from textual.widgets import Input, RadioSet, Static  # noqa: E402
from textual.widgets import SelectionList  # noqa: E402

from tests.test_tui import (INV, INV3, TuiCase, s_text)  # noqa: E402
from tui.messages import EV_DONE, JOB_ROSTER  # noqa: E402
from tui.screens_classes import ClassScreen, PICK_TICK  # noqa: E402
from tui.screens_run import RunScreen  # noqa: E402
from tui.screens_setup import SetupScreen  # noqa: E402
from tui.screens_students import StudentScreen  # noqa: E402


class TestPickerEnter(TuiCase):
    """Enter on a picker must confirm/continue, not untick the class."""

    def test_class_space_then_enter_starts_run(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV)
                self.assertIsInstance(scr, ClassScreen)
                for _ in range(3):
                    await pilot.pause()
                sl = scr.query_one("#classes", SelectionList)
                await pilot.press("space")
                for _ in range(3):
                    await pilot.pause()
                self.assertEqual(len(sl.selected), 1)
                self.assertIn("1 class(es) ticked",
                              s_text(scr.query_one("#hint", Static)))
                # the regression: Enter used to toggle the tick and stay put
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
        asyncio.run(scenario())

    def test_class_enter_with_nothing_ticked_stays_and_warns(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV)
                for _ in range(3):
                    await pilot.pause()
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIs(app.screen, scr)
                hint = s_text(scr.query_one("#hint", Static))
                self.assertIn("Space", hint)
                self.assertIn("A", hint)
                # nothing was ticked or unticked by that Enter press
                sl = scr.query_one("#classes", SelectionList)
                self.assertEqual(len(sl.selected), 0)
        asyncio.run(scenario())

    def test_class_ticked_row_renders_a_tick(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                scr = await self.reach_classes(app, pilot, INV)
                for _ in range(3):
                    await pilot.pause()
                sl = scr.query_one("#classes", SelectionList)
                before = sl.render_line(0).text
                self.assertFalse(before.startswith(PICK_TICK))
                await pilot.press("space")
                for _ in range(3):
                    await pilot.pause()
                ticked = sl.render_line(0).text
                unticked = sl.render_line(1).text
                self.assertTrue(ticked.startswith(PICK_TICK))
                self.assertNotIn(PICK_TICK, unticked)
                # two-cell marker on both rows, so widths stay consistent
                self.assertEqual(ticked[:2], PICK_TICK + " ")
                self.assertEqual(unticked[:2], "  ")
        asyncio.run(scenario())

    def test_student_list_enter_after_tick_starts_run(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV3)
                await pilot.click("#mode-student")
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
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("101", "Sok")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("201", "Chan")], False))
                await self.deliver(app, pilot, JOB_ROSTER, EV_DONE,
                                   ([("301", "Da")], False))
                for _ in range(4):
                    await pilot.pause()
                sl = scr.query_one("#students", SelectionList)
                sl.focus()
                await pilot.pause()
                sl.select(("687", "101"))
                for _ in range(3):
                    await pilot.pause()
                await pilot.press("enter")
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, RunScreen)
        asyncio.run(scenario())


class TestRtypeDigits(TuiCase):
    """Report-type step also accepts 1..N to pick the Nth option."""

    async def _reach_rtype(self, app, pilot, inv=INV):
        setup = await self.reach_setup(app, pilot, inv)
        await self.next_setup(pilot, 3)
        return setup

    def test_digit_picks_option_and_advances(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self._reach_rtype(app, pilot)
                self.assertIn("Step 4 of 5", s_text(setup.query_one("#heading", Static)))
                hint = s_text(setup.query_one("#hint-rtype", Static))
                self.assertIn("1 Detailed", hint)
                self.assertIn("2 Basic", hint)
                self.assertIn("Default: Basic", hint)
                footer = s_text(setup.query_one("#footer", Static))
                self.assertIn("1-9 pick", footer)

                await pilot.press("1")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("escape")
                for _ in range(3):
                    await pilot.pause()
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Detailed")

                await pilot.press("2")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("escape")
                for _ in range(3):
                    await pilot.pause()
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Basic")
        asyncio.run(scenario())

    def test_digit_pick_reaches_finish_with_chosen_label(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self._reach_rtype(app, pilot)
                await pilot.press("1")
                for _ in range(4):
                    await pilot.pause()
                self.assertIn("Step 5 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.click("#scope-none")
                for _ in range(4):
                    await pilot.pause()
                self.assertIsInstance(app.screen, ClassScreen)
                self.assertEqual(app.cfg.report_type_label, "Detailed")
                self.assertEqual(app.cfg.report_type_value, "D")
        asyncio.run(scenario())

    def test_out_of_range_digit_ignored(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self._reach_rtype(app, pilot)
                await pilot.press("9")
                for _ in range(4):
                    await pilot.pause()
                self.assertIs(app.screen, setup)
                self.assertIn("Step 4 of 5", s_text(setup.query_one("#heading", Static)))
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Basic")
        asyncio.run(scenario())

    def test_digit_on_term_step_does_not_change_rtype(self):
        async def scenario():
            app, br = self.make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                setup = await self.reach_setup(app, pilot, INV)
                await self.next_setup(pilot, 1)   # to term step (focused Input)
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                await pilot.press("1")
                for _ in range(4):
                    await pilot.pause()
                self.assertIs(app.screen, setup)
                self.assertIn("Step 2 of 5", s_text(setup.query_one("#heading", Static)))
                self.assertIsInstance(setup.query_one("#term", Input), Input)
                rt = setup.query_one("#rtype", RadioSet).pressed_button
                self.assertEqual(str(rt.label), "Basic")
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
