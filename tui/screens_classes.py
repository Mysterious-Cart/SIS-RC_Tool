"""ClassScreen: multi-select class picker with roster badges."""
from __future__ import annotations

from rich.segment import Segment
from rich.text import Text
from textual.binding import Binding
from textual.strip import Strip
from textual.widgets import SelectionList, Static
from textual.widgets.selection_list import Selection

import sis_select
from tui.screens_base import KeyFooter, SisScreen
from tui.state import (MODE_STUDENT, RosterState, STATUS_HEALED, STATUS_LOADED)
from tui.widgets_badges import class_prompt

PICK_TICK = "\u2713"


class PickerList(SelectionList):
    """SelectionList wired for wizard pickers.

    Two fixes over the stock widget:

    * OptionList (SelectionList's base) binds Enter to ``select``, which
      shadows the screen's own Enter-confirm binding: pressing Enter on the
      list flips the tick instead of continuing. Enter is re-bound here to
      forward to the owning screen's ``action_confirm``.
    * SelectionList paints the same 3-cell box glyph for every row, so a
      ticked row looks identical to an unticked one. ``render_line`` swaps
      that prefix for a clear tick (ticked) or blank cells (unticked).
    """

    BINDINGS = [
        Binding("space", "select", "Toggle", show=False),
        Binding("enter", "confirm_pick", "Continue"),
    ]

    def action_confirm_pick(self) -> None:
        """Enter: confirm/continue on the screen that owns this list."""
        action = getattr(self.screen, "action_confirm", None)
        if action is not None:
            action()

    def render_line(self, y: int) -> Strip:
        line = super().render_line(y)
        _x, scroll_y = self.scroll_offset
        try:
            selection = self.get_option_at_index(scroll_y + y)
        except Exception:
            return line
        segments = list(line)
        if len(segments) < 4:
            return line
        # First four cells are: button left, button inner, button right,
        # space. Keep the button/space styles (and their option meta) but
        # draw a 2-cell tick marker so the row width stays fixed.
        button_style = segments[1].style
        space_style = segments[3].style
        mark = PICK_TICK if selection.value in self._selected else " "
        head = [Segment(mark, style=button_style),
                Segment(" ", style=space_style)]
        return Strip(head + list(line.crop(4)))


class ClassScreen(SisScreen):
    # R3: Left = back (alias of Esc-back), Right = confirm (alias of
    # Enter-confirm). NON-priority on purpose: SelectionList/OptionList bind
    # no left/right keys natively, so these screen bindings fire when the list
    # (or nothing) holds focus.
    BINDINGS = [
        Binding("enter", "confirm", "Confirm"),
        Binding("a", "select_all_classes", "All"),
        Binding("n", "clear_all_classes", "None"),
        Binding("escape", "back", "Back"),
        Binding("left", "back", show=False),
        Binding("right", "confirm", show=False),
        Binding("ctrl+q", "quit_app", "Quit", show=False),
    ]

    def compose(self):
        yield Static("Select classes — Space ticks a class · Enter continues",
                     id="title")
        yield PickerList(id="classes")
        yield Static("", id="hint", markup=False)
        yield KeyFooter([("Space", "Toggle"), ("Enter", "Continue"),
                         ("A", "All"), ("N", "None"), ("Esc", "Back")])

    def on_mount(self) -> None:
        self._rebuild()
        self._refresh_hint()
        self.call_after_refresh(self._focus_list)

    def _focus_list(self) -> None:
        try:
            sl = self.query_one("#classes", PickerList)
            sl.focus()
            if sl.highlighted is None and sl.option_count:
                sl.highlighted = 0
        except Exception:
            pass

    # -- options -----------------------------------------------------------
    def _sorted_classes(self):
        inv = self.app.inventory
        classes = list(inv.classes) if inv else []
        return sorted(classes, key=lambda lc: (sis_select.grade_of(lc[0]), lc[0]))

    def _options(self, selected: set):
        opts = []
        for label, cid in self._sorted_classes():
            cid = str(cid)
            rs = self.app.rosters.get(cid) or RosterState()
            opts.append(Selection(prompt=class_prompt(label, rs.status, rs.count),
                                  value=cid, initial_state=(cid in selected)))
        return opts

    def _rebuild(self, keep=None) -> None:
        sl = self.query_one("#classes", PickerList)
        if keep is None:
            try:
                keep = set(sl.selected)
            except Exception:
                keep = set()
        else:
            keep = set(keep)
        sl.clear_options()
        sl.add_options(self._options(keep))
        if sl.highlighted is None and sl.option_count:
            try:
                sl.highlighted = 0
            except Exception:
                pass

    def refresh_rosters(self) -> None:
        # rebuild keeps badge text in sync without losing ticks
        self._rebuild()

    def _hint(self, msg: str) -> None:
        try:
            self.query_one("#hint", Static).update(Text(msg) if msg else Text(""))
        except Exception:
            pass

    def _refresh_hint(self) -> None:
        """Live feedback: how many classes are ticked, or how to tick one."""
        try:
            n = len(self.query_one("#classes", PickerList).selected)
        except Exception:
            return
        if n:
            self._hint(f"{n} class(es) ticked — press Enter to continue")
        else:
            self._hint("No class ticked yet — Space ticks the highlighted class, "
                       "A ticks all.")

    def on_selection_list_selected_changed(
            self, event: SelectionList.SelectedChanged) -> None:
        try:
            if event.selection_list.id == "classes":
                self._refresh_hint()
        except Exception:
            pass

    # -- actions -------------------------------------------------------------
    def action_select_all_classes(self) -> None:
        try:
            self.query_one("#classes", PickerList).select_all()
        except Exception:
            pass

    def action_clear_all_classes(self) -> None:
        try:
            self.query_one("#classes", PickerList).deselect_all()
        except Exception:
            pass

    def action_confirm(self) -> None:
        sl = self.query_one("#classes", PickerList)
        chosen = {str(v) for v in sl.selected}
        targets = [(label, str(cid)) for label, cid in self._sorted_classes()
                   if str(cid) in chosen]
        if not targets:
            self._hint("Select at least one class — press Space to tick the "
                       "highlighted class, or A for all.")
            return
        self._hint("")
        self.app.cfg.targets = targets
        if self.app.cfg.mode == MODE_STUDENT:
            from tui.screens_students import StudentScreen
            self.app.switch_screen(StudentScreen())
        else:
            self.app.start_run()

    def action_back(self) -> None:
        from tui.screens_setup import SetupScreen
        self.app.switch_screen(SetupScreen())
