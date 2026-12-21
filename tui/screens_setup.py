"""SetupScreen: sequential stepper — mode, term, title, report type, scope."""
from __future__ import annotations

import os

from rich.text import Text
from textual.binding import Binding
from textual.containers import Vertical
from textual.events import Click
from textual.message import Message
from textual.widgets import Input, RadioButton, RadioSet, Static

import form_tools
import parallel_runner
import sis_select
from tui.adapters import setup_defaults
from tui.messages import JOB_CONNECT  # noqa: F401  (kept for symmetry / imports)
from tui.screens_base import KeyFooter, SisScreen
from tui.state import MODE_CLASS, MODE_STUDENT, Inventory
from tui.widgets_badges import CSS_TEXT as _CSS  # noqa: F401

SCOPE_PRESETS = form_tools.SCOPE_PRESETS

# Sequential stepper: ONE decision per screen (term -> title -> report type ->
# assessment scope), preceded by the existing output-mode choice.
STEPS = (
    ("mode", "Organise output by"),
    ("term", "Which term?"),
    ("title", "Report card title"),
    ("rtype", "Report type"),
    ("scope", "Assessment scope"),
)

HINT_MODE = "One file per class, or split per student. Default: class."
HINT_TERM = "Type 1, 2, or a numeric term code. Default: 1."
HINT_TITLE = "Name shown on report cards. Default: {default}."
HINT_RTYPE = ("Choose the report card format: {choices} — press a number or "
              "Up/Down, Enter continues. Default: {default}.")
HINT_SCOPE = "Pick assessment columns to export. Default: site defaults."
HINT_SCOPE_OTHER = "Type column names, comma separated. Used only for Other."


class ChoicePicked(Message):
    """Posted when the USER commits a wizard choice (Enter/Space or mouse).

    This is deliberately NOT RadioSet.Changed: re-committing the already
    highlighted option fires no Changed event, yet must still advance; and
    mount-time pre-selection (direct ``value = True``) must never advance.
    Only the user-action hooks below post this message, so both rules hold.
    """

    def __init__(self, set_id: str) -> None:
        super().__init__()
        self.set_id = set_id
        """Id of the RadioSet the user committed in."""


class StepRadioButton(RadioButton):
    """Wizard RadioButton: announces USER clicks, even idempotent ones."""

    async def _on_click(self, event: Click) -> None:
        await super()._on_click(event)
        set_id = getattr(self.parent, "id", None) or ""
        self.post_message(ChoicePicked(set_id))


class StepRadioSet(RadioSet):
    """Wizard RadioSet: Enter/Space always announces the commit, whether or
    not the highlighted option's value changes (the idempotent-commit trap)."""

    def action_toggle_button(self) -> None:
        super().action_toggle_button()
        self.post_message(ChoicePicked(self.id or ""))


class SetupScreen(SisScreen):
    # R3: LEFT/RIGHT are PRIORITY bindings so they fire even while a text
    # Input is focused (accepted consequence: cursor left/right inside text
    # fields is superseded; Backspace/Home/End/Delete still edit text) and so
    # they win over RadioSet's native left/right highlight movement.
    BINDINGS = [
        Binding("left", "back", "Back", priority=True, show=False),
        Binding("right", "arrow_right", "Continue", priority=True, show=False),
        Binding("enter", "submit", "Confirm"),
        Binding("escape", "back", "Back"),
        Binding("ctrl+q", "quit_app", "Quit", show=False),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._defaults = None
        self._prev_title_default = ""
        self._follow_title = True
        self._step = 0
        self._term = None
        self._term_num = None

    # -- compose -----------------------------------------------------------
    def compose(self):
        inv = self.app.inventory or Inventory([], [], [])
        yield Static("Step 1 of 5", id="heading")
        with Vertical(id="step-body"):
            with Vertical(id="step-mode", classes="step"):
                yield Static("Organise output by", classes="label")
                with StepRadioSet(id="mode"):
                    yield StepRadioButton("class — one combined file per class",
                                          id="mode-class")
                    yield StepRadioButton("student — split each class into per-student card files",
                                          id="mode-student")
                yield Static(HINT_MODE, id="hint-mode", classes="hint", markup=False)

            with Vertical(id="step-term", classes="step"):
                yield Static("Which term?", classes="label")
                yield Input(id="term", placeholder="1")
                yield Static(HINT_TERM, id="hint-term", classes="hint", markup=False)

            with Vertical(id="step-title", classes="step"):
                yield Static("Report card title", classes="label")
                yield Input(id="title")
                yield Static("", id="hint-title", classes="hint", markup=False)

            with Vertical(id="step-rtype", classes="step"):
                yield Static("Report type", classes="label")
                with StepRadioSet(id="rtype"):
                    if inv.live_types:
                        for lab, _val in inv.live_types:
                            yield StepRadioButton(str(lab))
                    else:
                        yield StepRadioButton("No live report types found — site default kept",
                                              disabled=True)
                yield Static("", id="hint-rtype", classes="hint", markup=False)

            with Vertical(id="step-scope", classes="step"):
                yield Static("Assessment scope", classes="label")
                with StepRadioSet(id="scope"):
                    yield StepRadioButton("Keep site defaults (default)", id="scope-none")
                    yield StepRadioButton("All (include all)", id="scope-all")
                    yield StepRadioButton("Summative/Formative only", id="scope-sf")
                    yield StepRadioButton("Summative/Formative And Attendance", id="scope-sfa")
                    yield StepRadioButton("Other — type column names below", id="scope-other")
                yield Static(HINT_SCOPE, id="hint-scope", classes="hint", markup=False)
                yield Input(id="scope_custom",
                            placeholder="column names, comma separated", disabled=True)
                yield Static(HINT_SCOPE_OTHER, id="hint-scope-other",
                             classes="hint", markup=False)

        yield Static("", id="warn", markup=False)
        yield Static(self._workers_text(), id="workers", markup=False)
        yield KeyFooter([("Up/Down", "choose"), ("Right/Enter", "continues")])

    # -- defaults ----------------------------------------------------------
    @staticmethod
    def _workers_text() -> str:
        par = os.environ.get("SIS_PARALLEL", "").strip()
        try:
            wv = int(par) if par else parallel_runner.DEFAULT_WORKERS
            wnote = ""
            if wv < 1:
                wnote = f" ({wv} clamped to 1 = sequential fallback)"
                wv = 1
        except ValueError:
            wv, wnote = parallel_runner.DEFAULT_WORKERS, f" (invalid '{par}' ignored)"
        return f"Workers: {wv} worker page(s) in ONE context; 1 = sequential fallback{wnote}"

    @staticmethod
    def _derive_title(raw: str):
        raw = (raw or "").strip()
        if raw in sis_select.TERM_CODES:
            num = int(raw)
        elif raw.isdigit():
            num = None
        else:
            return None
        return f"Term {num} Report Card" if num else "Report Card"

    def on_mount(self) -> None:
        inv = self.app.inventory or Inventory([], [], [])
        d = setup_defaults(inv.live_types, inv.controls)
        self._defaults = d

        self.query_one("#term", Input).value = str(d["term"])
        self.query_one("#mode-class", RadioButton).value = True

        env_title = os.environ.get("SIS_TITLE", "").strip()
        if env_title:
            tdefault = env_title
            self._follow_title = False
        else:
            tdefault = self._derive_title(str(d["term"])) or d["title"]
            self._follow_title = True
        self._prev_title_default = tdefault
        self.query_one("#title", Input).value = tdefault

        # report type preselect
        rtype_set = self.query_one("#rtype", RadioSet)
        if inv.live_types and d["report_type_label"]:
            for btn in rtype_set.query(RadioButton):
                if str(btn.label) == str(d["report_type_label"]):
                    try:
                        btn.value = True
                    except Exception:
                        pass
                    break

        # scope preselect
        scope = d["scope"]
        if scope is None:
            self.query_one("#scope-none", RadioButton).value = True
        elif scope == "all":
            self.query_one("#scope-all", RadioButton).value = True
        elif isinstance(scope, list):
            if list(scope) == list(SCOPE_PRESETS["sf"]):
                self.query_one("#scope-sf", RadioButton).value = True
            elif list(scope) == list(SCOPE_PRESETS["sfa"]):
                self.query_one("#scope-sfa", RadioButton).value = True
            else:
                self.query_one("#scope-other", RadioButton).value = True
                inp = self.query_one("#scope_custom", Input)
                inp.value = ", ".join(str(x) for x in scope)
        self._sync_scope_custom()
        self._update_title_hint()
        self._update_rtype_hint()
        self._apply_step(0)

    def _sync_scope_custom(self) -> None:
        try:
            pressed = self.query_one("#scope", RadioSet).pressed_button
            inp = self.query_one("#scope_custom", Input)
            want = bool(pressed is not None and pressed.id == "scope-other")
            inp.disabled = not want
        except Exception:
            pass

    def _update_title_hint(self) -> None:
        try:
            default = self._prev_title_default or "Term 1 Report Card"
            self.query_one("#hint-title", Static).update(
                Text(HINT_TITLE.format(default=default)))
        except Exception:
            pass

    def _update_rtype_hint(self) -> None:
        try:
            inv = self.app.inventory or Inventory([], [], [])
            if not inv.live_types:
                txt = "No live report types found; site default kept."
            else:
                label = (self._defaults or {}).get("report_type_label") or "first option"
                choices = " · ".join(
                    f"{i} {lab}" for i, (lab, _val) in enumerate(inv.live_types, 1))
                txt = HINT_RTYPE.format(default=label, choices=choices)
            self.query_one("#hint-rtype", Static).update(Text(txt))
        except Exception:
            pass

    def _warn(self, msg: str) -> None:
        try:
            self.query_one("#warn", Static).update(Text(msg) if msg else Text(""))
        except Exception:
            pass

    # -- stepper -----------------------------------------------------------
    def _apply_step(self, idx: int) -> None:
        self._step = max(0, min(len(STEPS) - 1, idx))
        self._warn("")
        for i, (key, _label) in enumerate(STEPS):
            try:
                self.query_one(f"#step-{key}").display = (i == self._step)
            except Exception:
                pass
        key, label = STEPS[self._step]
        try:
            self.query_one("#heading", Static).update(
                Text(f"Step {self._step + 1} of {len(STEPS)} · {label}"))
        except Exception:
            pass
        try:
            self.query_one("#workers").display = (self._step == len(STEPS) - 1)
        except Exception:
            pass
        keys = []
        if self._step > 0:
            keys.append(("Left", "Back"))
        if key in ("mode", "rtype", "scope"):
            if key == "rtype":
                inv = self.app.inventory or Inventory([], [], [])
                if inv.live_types:
                    keys.append(("1-9", "pick"))
            keys.append(("Up/Down", "choose"))
            keys.append(("Right/Enter", "continues"))
        else:
            keys.append(("Enter", "submit"))
        if self._step == len(STEPS) - 1:
            keys.append(("Ctrl+Q", "Quit"))
        try:
            self.query_one("#footer", KeyFooter).set_keys(keys)
        except Exception:
            pass
        self.call_after_refresh(self._focus_current)

    def _focus_current(self) -> None:
        key = STEPS[self._step][0]
        target = {"mode": "#mode", "term": "#term", "title": "#title",
                  "rtype": "#rtype", "scope": "#scope"}[key]
        try:
            self.query_one(target).focus()
        except Exception:
            pass

    def _update_title_from_term(self, raw: str) -> None:
        if not self._follow_title:
            return
        new_def = self._derive_title(raw)
        if new_def is None:
            return
        title_in = self.query_one("#title", Input)
        if title_in.value.strip() == self._prev_title_default or not title_in.value.strip():
            title_in.value = new_def
        self._prev_title_default = new_def
        self._update_title_hint()

    # -- handlers ----------------------------------------------------------
    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        try:
            if event.radio_set.id == "scope":
                self._sync_scope_custom()
        except Exception:
            pass

    def on_key(self, event) -> None:
        """Report-type step: digit keys 1..N pick the Nth report type.

        Only fires on the rtype step; text Inputs (term, title) consume their
        own printable keys before the event bubbles here, and digits on any
        other step are ignored. The pick commits through ChoicePicked so it
        advances by the same path as clicking or pressing Enter.
        """
        if self._step != 3 or event.key not in "123456789":
            return
        inv = self.app.inventory or Inventory([], [], [])
        idx = int(event.key) - 1
        if not inv.live_types or idx >= len(inv.live_types):
            return
        try:
            btns = list(self.query_one("#rtype", RadioSet).query(RadioButton))
        except Exception:
            return
        if idx >= len(btns):
            return
        btn = btns[idx]
        if btn.disabled:
            return
        event.stop()
        event.prevent_default()
        btn.value = True
        self.post_message(ChoicePicked("rtype"))

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "term":
            return
        self._update_title_from_term(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_submit()

    def on_choice_picked(self, event: ChoicePicked) -> None:
        """The user committed a choice: advance immediately - except the scope
        step's "Other", which enables + focuses the custom-names input. Only
        the CURRENT step's RadioSet counts; mount-time pre-selection sets
        ``value`` directly and never posts ChoicePicked, so startup can never
        auto-advance."""
        key = STEPS[self._step][0]
        if event.set_id != key:
            return
        if key == "scope":
            pressed = self.query_one("#scope", RadioSet).pressed_button
            if pressed is not None and pressed.id == "scope-other":
                self._sync_scope_custom()
                try:
                    self.query_one("#scope_custom", Input).focus()
                except Exception:
                    pass
                return
        self.action_submit()

    # -- navigation --------------------------------------------------------
    def action_back(self) -> None:
        if self._step > 0:
            self._apply_step(self._step - 1)
        else:
            self.action_abort()

    def action_arrow_right(self) -> None:
        """RIGHT arrow (priority): commit/advance. Choice steps commit the
        HIGHLIGHTED option through the same R2 machinery Enter/Space use
        (StepRadioSet.action_toggle_button posts ChoicePicked, so an
        idempotent re-commit still advances and mount-time pre-selection can
        never fire it); text steps submit the value."""
        key = STEPS[self._step][0]
        if key in ("mode", "rtype", "scope"):
            try:
                self.query_one(f"#{key}", StepRadioSet).action_toggle_button()
                return
            except Exception:
                pass
        self.action_submit()

    # -- submit --------------------------------------------------------------
    def action_submit(self) -> None:
        idx = self._step
        if idx == 0:
            self._apply_step(1)
            return

        if idx == 1:
            raw = self.query_one("#term", Input).value.strip()
            if raw in sis_select.TERM_CODES:
                self._term, self._term_num = sis_select.TERM_CODES[raw], int(raw)
            elif raw.isdigit():
                self._term, self._term_num = raw, None
            else:
                self._warn("Please answer 1, 2, or a numeric term code.")
                return
            self._update_title_from_term(raw)
            self._apply_step(2)
            return

        if idx == 2:
            self._apply_step(3)
            return

        if idx == 3:
            self._apply_step(4)
            return

        self._finish_setup()

    def _finish_setup(self) -> None:
        self._warn("")
        inv = self.app.inventory or Inventory([], [], [])

        # term validation (sis_select.py:408-417)
        raw = self.query_one("#term", Input).value.strip()
        if raw in sis_select.TERM_CODES:
            term, num = sis_select.TERM_CODES[raw], int(raw)
        elif raw.isdigit():
            term, num = raw, None
        else:
            self._warn("Please answer 1, 2, or a numeric term code.")
            self._apply_step(1)
            self._warn("Please answer 1, 2, or a numeric term code.")
            return

        derived_default = f"Term {num} Report Card" if num else "Report Card"
        title = self.query_one("#title", Input).value.strip() or derived_default

        # mode
        mode_btn = self.query_one("#mode", RadioSet).pressed_button
        mode = MODE_STUDENT if (mode_btn is not None and mode_btn.id == "mode-student") \
            else MODE_CLASS

        # report type
        rl = None
        rv = None
        if inv.live_types:
            btn = self.query_one("#rtype", RadioSet).pressed_button
            if btn is not None:
                hit = form_tools.resolve_report_type(str(btn.label), inv.live_types)
                if hit:
                    rl, rv = hit[0], hit[1]

        # scope
        scope_btn = self.query_one("#scope", RadioSet).pressed_button
        sid = scope_btn.id if scope_btn is not None else None
        if sid in (None, "scope-none"):
            scope = None
        elif sid == "scope-all":
            scope = "all"
        elif sid == "scope-sf":
            scope = list(SCOPE_PRESETS["sf"])
        elif sid == "scope-sfa":
            scope = list(SCOPE_PRESETS["sfa"])
        elif sid == "scope-other":
            text = self.query_one("#scope_custom", Input).value
            names = [n.strip() for n in text.split(",") if n.strip()]
            if not names:
                self._warn("No names entered — answer 1, 2, 3 or 4 again.")
                return
            miss = form_tools.unmatched_names(names, inv.controls)
            if miss:
                self.app.log_line("!! WARNING: no discovered control matches:", miss,
                                  "- they will stay untouched")
            scope = names
        else:
            scope = None

        cfg = self.app.cfg
        cfg.mode = mode
        cfg.term = term
        cfg.title = title
        cfg.report_type_label = rl
        cfg.report_type_value = rv
        cfg.scope = scope

        from tui.screens_classes import ClassScreen
        self.app.switch_screen(ClassScreen())
