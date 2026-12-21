"""StudentScreen: pick students per class (rosters loaded here in student mode)."""
from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.widgets import Input, RichLog, SelectionList, Static
from textual.widgets.selection_list import Selection

import sis_select
from tui.messages import BridgeEvent, EV_DONE, EV_ERROR, JOB_ROSTER
from tui.screens_base import KeyFooter, SisScreen
from tui.screens_classes import PickerList
from tui.state import (RosterState, STATUS_FAILED, STATUS_HEALED, STATUS_LOADED,
                       STATUS_PENDING)
from tui.widgets_badges import student_prompt


class StudentScreen(SisScreen):
    # R3: Left = back (alias of Esc-back), Right = confirm (alias of
    # Enter-confirm). NON-priority on purpose: a focused Input keeps its
    # native cursor left/right; SelectionList binds no left/right keys, so
    # the screen aliases fire when the list (or nothing) holds focus.
    BINDINGS = [
        Binding("enter", "confirm", "Confirm"),
        Binding("r", "retry_failed", "Retry failed"),
        Binding("escape", "back", "Back"),
        Binding("left", "back", show=False),
        Binding("right", "confirm", show=False),
        Binding("ctrl+q", "quit_app", "Quit", show=False),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.selected_keys: set = set()
        self._visible_keys: set = set()
        self._queue: list = []
        self._loading = False
        self._rebuilding = False

    def compose(self):
        yield Static("Select students — grouped by class; filter by grade below",
                     id="title")
        yield Static("Type numbers, IDs, or all - comma separated",
                     id="roster-hint", classes="hint", markup=False)
        yield Input(id="student-tokens", placeholder="e.g. 1, 3, 103401, or all")
        yield Input(id="grade-filter", placeholder="grade, e.g. 9")
        yield Static("Filter list by grade number. Leave empty for all.",
                     id="grade-hint", classes="hint", markup=False)
        yield PickerList(id="students")
        yield Static("", id="status", markup=False)
        yield RichLog(id="log", markup=False, highlight=False, max_lines=2000,
                      auto_scroll=True)
        yield Static("", id="warn", markup=False)
        yield KeyFooter([("Enter", "Confirm"), ("R", "Retry failed"),
                         ("Esc", "Back")])

    def on_mount(self) -> None:
        self._queue = [
            (label, str(cid)) for label, cid in self.app.cfg.targets
            if (self.app.rosters.get(str(cid)) or RosterState()).status
            not in (STATUS_LOADED, STATUS_HEALED)
        ]
        self._rebuild()
        self._start_next_roster()

    # -- roster loading ------------------------------------------------------
    def _start_next_roster(self) -> None:
        if not self._queue:
            self._loading = False
            return
        label, cid = self._queue.pop(0)
        self._loading = True
        self.app.start_roster(label, cid, self)

    def handle_bridge_event(self, msg: BridgeEvent) -> None:
        if super().handle_bridge_event(msg):
            return
        if msg.job != JOB_ROSTER:
            return
        if msg.name == EV_DONE:
            self.apply_roster_done(msg.payload)
        elif msg.name == EV_ERROR:
            self.apply_roster_error(msg.payload)
        else:
            return
        self._rebuild()
        self._start_next_roster()

    # -- list building -------------------------------------------------------
    def _filtered_targets(self):
        f = self.query_one("#grade-filter", Input).value.strip()
        out = []
        for label, cid in self.app.cfg.targets:
            if f and str(sis_select.grade_of(label)) != f:
                continue
            out.append((label, str(cid)))
        return out

    def _rebuild(self) -> None:
        sl = self.query_one("#students", PickerList)
        f = self.query_one("#grade-filter", Input).value.strip()
        opts = []
        visible = set()
        for label, cid in self._filtered_targets():
            rows = self.app.roster_rows.get(cid, [])
            n = len(rows)
            opts.append(Selection(f"Grade {sis_select.grade_of(label)} · {label} ({n})",
                                  value=("__h__", label, f), disabled=True))
            for i, (sid, name) in enumerate(rows, 1):
                key = (cid, str(sid))
                visible.add(key)
                opts.append(Selection(student_prompt(i, name, str(sid), width=48),
                                      value=key,
                                      initial_state=(key in self.selected_keys)))
        self._visible_keys = visible
        self._rebuilding = True
        try:
            sl.clear_options()
            sl.add_options(opts)
        finally:
            self._rebuilding = False
        try:
            if sl.highlighted is None and sl.option_count:
                sl.highlighted = 0
        except Exception:
            pass

    def _sync_selection(self) -> None:
        sl = self.query_one("#students", PickerList)
        cur = {v for v in sl.selected
               if isinstance(v, tuple) and len(v) == 2 and v[0] != "__h__"}
        self.selected_keys = (self.selected_keys - self._visible_keys) | cur

    # -- handlers ------------------------------------------------------------
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "grade-filter":
            self._sync_selection()
            self._rebuild()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "student-tokens":
            try:
                event.stop()
            except Exception:
                pass
            self._apply_token_input(event.value)

    def _apply_token_input(self, raw: str) -> None:
        raw = (raw or "").strip()
        if not raw:
            return
        self._sync_selection()
        targets = list(self.app.cfg.targets)
        rosters = {label: list(self.app.roster_rows.get(str(cid), []))
                   for label, cid in targets}
        sel, unmatched = sis_select.resolve_students(raw, targets, rosters)
        cid_by_label = {label: str(cid) for label, cid in targets}
        keys = set()
        for label, rows in sel.items():
            cid = cid_by_label.get(label, "")
            for sid, _name in rows:
                keys.add((cid, str(sid)))
        if not keys:
            self._warn("No students matched — check the numbers or IDs.")
            return
        if unmatched:
            self._warn(f"Unmatched: {', '.join(unmatched)}")
        else:
            self._warn("")
        self.selected_keys = keys
        self._rebuild()

    def on_selection_list_selected_changed(
            self, event: SelectionList.SelectedChanged) -> None:
        if self._rebuilding:
            return
        try:
            if event.selection_list.id == "students":
                self._sync_selection()
        except Exception:
            pass

    def _warn(self, msg: str) -> None:
        try:
            self.query_one("#warn", Static).update(Text(msg) if msg else Text(""))
        except Exception:
            pass

    # -- actions --------------------------------------------------------------
    def action_retry_failed(self) -> None:
        if self._loading:
            return
        failed = [(label, str(cid)) for label, cid in self.app.cfg.targets
                  if (self.app.rosters.get(str(cid)) or RosterState()).status
                  == STATUS_FAILED]
        if not failed:
            self._warn("No failed rosters to reload.")
            return
        self._warn("")
        for _label, cid in failed:
            self.app.set_roster_state(cid, RosterState(status=STATUS_PENDING))
        self._queue.extend(failed)
        self._start_next_roster()

    def action_confirm(self) -> None:
        if self._loading:
            self._warn("Rosters are still loading — wait for the badges to finish.")
            return
        self._sync_selection()
        failed = [label for label, cid in self.app.cfg.targets
                  if (self.app.rosters.get(str(cid)) or RosterState()).status
                  == STATUS_FAILED]
        if failed:
            self._warn(f"roster never loaded for {', '.join(failed)} — press r to retry "
                       f"or esc and deselect them")
            return
        students = {}
        total = 0
        for label, cid in self.app.cfg.targets:
            rows = self.app.roster_rows.get(str(cid), [])
            chosen = [tuple(r) for r in rows
                      if (str(cid), str(r[0])) in self.selected_keys]
            students[label] = chosen
            total += len(chosen)
        if total == 0:
            self._warn("Nothing selected — select at least one student.")
            return
        self._warn("")
        self.app.cfg.students = students
        self.app.start_run()

    def action_back(self) -> None:
        from tui.screens_classes import ClassScreen
        self.app.switch_screen(ClassScreen())
