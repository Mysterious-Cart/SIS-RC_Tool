"""RunScreen: step headline, upcoming steps, collapsible log, summary card."""
from __future__ import annotations

import os

from rich.text import Text
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import RadioSet, RichLog, Static

import form_tools
import progress_bars
import sis_pipeline
from tui import adapters
from tui.messages import (BridgeEvent, EV_CLASS_DONE, EV_DONE, EV_ERROR,
                          EV_STAGE, JOB_FINISH, JOB_ROSTER, JOB_RUN)
from tui.screens_base import KeyFooter, SisScreen
# R3: reuse the wizard's radio-choice commit machinery for the end-of-run
# "What next?" choice (ChoicePicked is posted ONLY by user-action hooks).
from tui.screens_setup import (ChoicePicked, SetupScreen, StepRadioButton,  # noqa: F401
                                StepRadioSet)
from tui.state import (MODE_STUDENT, RosterState, STATUS_FAILED, STATUS_HEALED,
                       STATUS_LOADED, STATUS_PENDING)
from tui.widgets_badges import ACCENT, AMBER

STEPS = (
    "Prepare rosters",
    "Generate report cards",
    "Split cards and export PDFs",
)


class RunScreen(SisScreen):
    # R3: on the FINISHED screen Left does nothing and Right commits the
    # highlighted What-next? option. Priority bindings because the choice
    # RadioSet natively binds right -> next option / left -> previous option;
    # both actions no-op while a run is ACTIVE (Esc stays Cancel there).
    BINDINGS = [
        Binding("escape", "cancel_or_quit", "Cancel / Quit"),
        Binding("l", "toggle_log", "Log", show=False),
        Binding("ctrl+q", "cancel_or_quit", "Quit", show=False),
        Binding("left", "next_left", show=False, priority=True),
        Binding("right", "next_commit", show=False, priority=True),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.finished = False
        self.results = {}
        self.saved_paths = []
        self.healed_labels = []
        self.run_width = 60
        self.wstate = {"ready": 0}
        self.st_workers = None
        self.html_bar = None
        self._stream = None
        self._queue = []
        self._started_workers = False
        self._log_visible = False
        self._current_step = 1

    def compose(self):
        yield Static("", id="title")
        yield Static("", id="step", markup=False)
        yield Static("", id="upcoming", markup=False)
        yield Static("", id="selfheal", markup=False)
        yield Static("", id="status", markup=False)
        yield Static("Press l to show the log", id="log-hint", markup=False)
        yield RichLog(id="log", markup=False, highlight=False, max_lines=2000,
                      auto_scroll=True)
        yield Static("", id="summary", classes="card", markup=False)
        # R3: end-of-run choice, shown on EVERY terminal path (Done /
        # Cancelled / Failed). Styled like the wizard's radio choices.
        with Vertical(id="next-wrap", classes="step"):
            yield Static("What next?", id="next-label", classes="label")
            with StepRadioSet(id="next"):
                yield StepRadioButton("Extract again", id="next-again")
                yield StepRadioButton("Exit", id="next-exit")
        yield KeyFooter([("Esc", "Cancel")])

    def on_mount(self) -> None:
        try:
            self.run_width = max(40, min(78, self.app.size.width - 6))
        except Exception:
            self.run_width = 60
        self._stream = self.stream
        cfg = self.app.cfg
        self.query_one("#title", Static).update(Text(
            f"Running: {len(cfg.targets)} class(es) · {cfg.mode} mode · term {cfg.term} "
            f"· title '{cfg.title}'"))
        logw = self.query_one("#log", RichLog)
        logw.add_class("collapsed")
        self._log_visible = False
        self._set_log_hint()
        self._set_footer(False)
        self.query_one("#summary", Static).display = False
        self.query_one("#next-wrap").display = False
        self._update_aggregate()
        self._set_step(1, "Loading rosters")
        self._queue = [
            (label, str(cid)) for label, cid in cfg.targets
            if (self.app.rosters.get(str(cid)) or RosterState()).status
            not in (STATUS_LOADED, STATUS_HEALED)
        ]
        self._start_next_roster()

    # -- run-screen chrome ---------------------------------------------------
    def _set_footer(self, finished: bool) -> None:
        try:
            # R3: the finished screen offers the What-next? choice, not a bare
            # "Esc Quit"; Esc there is the same as choosing Exit.
            keys = ([("Up/Down", "choose"), ("Right/Enter", "select"),
                     ("Esc", "Exit")] if finished else [("Esc", "Cancel")])
            self.query_one("#footer", KeyFooter).set_keys(keys)
        except Exception:
            pass

    def _show_next_choice(self) -> None:
        """Every terminal path (Done / Cancelled card / Failed card) shows the
        two-option choice here; the app neither exits nor waits silently."""
        try:
            self.query_one("#next-wrap").display = True
            self.call_after_refresh(self._focus_next_choice)
        except Exception:
            pass

    def _focus_next_choice(self) -> None:
        try:
            self.query_one("#next", RadioSet).focus()
        except Exception:
            pass

    def _set_step(self, idx: int, action: str, label: str = "") -> None:
        idx = max(1, min(len(STEPS), int(idx)))
        self._current_step = idx
        line = (f"{action} {label} ... step {idx} of {len(STEPS)}" if label
                else f"{action} ... step {idx} of {len(STEPS)}")
        try:
            self.query_one("#step", Static).update(Text(line))
        except Exception:
            pass
        upcoming = STEPS[idx:]
        t = Text(style="dim")
        if upcoming:
            t.append("Up next:")
            for s in upcoming:
                t.append(f"\n  · {s}")
        try:
            self.query_one("#upcoming", Static).update(t)
        except Exception:
            pass

    def _set_log_hint(self) -> None:
        try:
            self.query_one("#log-hint", Static).update(Text(
                "Press l to hide the log" if self._log_visible
                else "Press l to show the log"))
        except Exception:
            pass

    def refresh_rosters(self) -> None:
        self._update_aggregate()

    def _update_aggregate(self) -> None:
        """One aggregated self-heal status line on the Run screen."""
        counts = {STATUS_PENDING: 0, STATUS_LOADED: 0,
                  STATUS_HEALED: 0, STATUS_FAILED: 0}
        try:
            targets = self.app.cfg.targets
        except Exception:
            targets = []
        for _label, cid in targets:
            rs = self.app.rosters.get(str(cid)) or RosterState()
            key = rs.status if rs.status in counts else STATUS_PENDING
            counts[key] += 1
        styles = {
            STATUS_LOADED: "bold green",
            STATUS_HEALED: f"bold {AMBER}",
            STATUS_FAILED: "bold red",
            STATUS_PENDING: "dim",
        }
        t = Text()
        t.append("Rosters: ")
        for i, status in enumerate((STATUS_LOADED, STATUS_HEALED,
                                    STATUS_FAILED, STATUS_PENDING)):
            if i:
                t.append(" · ", style="dim")
            t.append(f"{status} {counts[status]}", style=styles[status])
        try:
            self.query_one("#selfheal", Static).update(t)
        except Exception:
            pass

    def _show_summary(self, text: Text) -> None:
        try:
            w = self.query_one("#summary", Static)
            w.update(text)
            w.display = True
        except Exception:
            pass

    def _files_path(self) -> str:
        return getattr(adapters, "DOWNLOADS_DIR", adapters.HTML_DIR)

    def _summary_card(self, title: str, *, n_ok: int, n_total: int,
                      pdf_ok: int, pdf_total: int,
                      split_ok: int, split_total: int,
                      extra=(), footer_line: str | None = None) -> Text:
        t = Text()
        t.append(title, style=f"bold {ACCENT}")
        t.append("\n")
        rows = (
            f"Classes OK {n_ok}/{n_total}",
            f"PDFs exported {pdf_ok}/{pdf_total}",
            f"Student cards split {split_ok}/{split_total}",
            f"Files in: {self._files_path()}",
        )
        for row in rows:
            t.append(row)
            t.append("\n")
        for line, style in extra:
            t.append(line, style=style)
            t.append("\n")
        if footer_line:
            t.append(footer_line, style="dim")
        return t

    def _split_counts(self, summary) -> tuple[int, int, int, int]:
        """Return (split_ok, split_total, pdf_ok, pdf_total) for the card."""
        summary = summary if isinstance(summary, dict) else {}
        cfg = self.app.cfg
        targets = list(cfg.targets)
        split_records = summary.get("split_records") or {}
        split_ok = sum(1 for recs in split_records.values()
                       for s in recs if isinstance(s, dict)
                       and s.get("status") == "OK")
        if cfg.mode == MODE_STUDENT and cfg.students:
            split_total = sum(len(cfg.students.get(label) or [])
                              for label, _cid in targets)
        else:
            split_total = sum(len(recs) for recs in split_records.values())
        pdf_ran = bool(summary.get("pdf_ran"))
        pdf_fail = int(summary.get("pdf_fail") or 0)
        if pdf_ran:
            pdf_total = len(self.saved_paths) + split_ok
            pdf_ok = max(0, pdf_total - pdf_fail)
        else:
            pdf_total, pdf_ok = 0, 0
        return split_ok, split_total, pdf_ok, pdf_total

    def action_toggle_log(self) -> None:
        try:
            logw = self.query_one("#log", RichLog)
            self._log_visible = not self._log_visible
            if self._log_visible:
                logw.remove_class("collapsed")
                try:
                    logw.scroll_end(animate=False)
                except Exception:
                    pass
            else:
                logw.add_class("collapsed")
            self._set_log_hint()
        except Exception:
            pass

    # -- roster prefetch (class mode) ----------------------------------------
    def _start_next_roster(self) -> None:
        if self._queue:
            label, cid = self._queue.pop(0)
            self._set_step(1, "Loading roster", label)
            self.app.start_roster(label, cid, self)
        else:
            self._start_workers_job()

    def _start_workers_job(self) -> None:
        if self._started_workers:
            return
        self._started_workers = True
        self._set_step(2, "Generating")
        cfg = self.app.cfg
        targets = cfg.targets
        self.st_workers = progress_bars.StageLine("Starting workers", out=self._stream)
        self.wstate = {"ready": 0}
        self.html_bar = progress_bars.Bar("\u2b07", "html", len(targets),
                                          out=self._stream, width=self.run_width)

        def _stage(event, detail=""):
            self.app.post_message(BridgeEvent(JOB_RUN, EV_STAGE, (event, detail)))

        def _on_done(label, rec):
            self.app.post_message(BridgeEvent(JOB_RUN, EV_CLASS_DONE, (label, rec)))

        log, say = self.app.make_log_say(JOB_RUN)
        self.app.bridge.submit(
            JOB_RUN,
            lambda s: adapters.job_run(s, cfg, log, say, _stage, _on_done,
                                       self.app.bridge.cancelled, adapters.SCRATCH))

    # -- event handlers -------------------------------------------------------
    def handle_bridge_event(self, msg: BridgeEvent) -> None:
        if super().handle_bridge_event(msg):
            return
        if msg.name == EV_DONE:
            if msg.job == JOB_ROSTER:
                self.apply_roster_done(msg.payload)
                self._start_next_roster()
            elif msg.job == JOB_RUN:
                self._on_run_done(msg.payload)
            elif msg.job == JOB_FINISH:
                self._on_finish_done(msg.payload)
        elif msg.name == EV_ERROR:
            if msg.job == JOB_ROSTER:
                self.apply_roster_error(msg.payload)
                self._start_next_roster()
            elif msg.job in (JOB_RUN, JOB_FINISH):
                self._on_job_error(msg.job, msg.payload)
        elif msg.name == EV_STAGE and msg.job == JOB_RUN:
            self._on_stage(msg.payload)
        elif msg.name == EV_CLASS_DONE and msg.job == JOB_RUN:
            self._on_class_done(msg.payload)

    def _on_stage(self, payload) -> None:
        event, detail = (payload if isinstance(payload, (tuple, list)) and len(payload) >= 2
                         else (payload, ""))
        try:
            if event == "fanout":
                self.st_workers.start(f"{detail} - bringing pages to the form ...")
            elif event == "worker-ready":
                self.wstate["ready"] += 1
                self.st_workers.renote(f"{self.wstate['ready']} extra page(s) ready; waiting "
                                       f"for the first class ...")
            elif event == "class-start":
                self._set_step(2, "Generating", str(detail))
                if not self.st_workers.finished:
                    self.st_workers.finish(f"first class {detail} - generating", ok=True)
        except Exception:
            pass  # status feedback must never kill the run

    def _on_class_done(self, payload) -> None:
        label, rec = payload
        if self.html_bar is not None:
            self.html_bar.advance(note=sis_pipeline.bar_note(label, rec))
        if rec.get("healed"):
            cid = str(rec.get("cid") or "")
            if cid:
                self.app.set_roster_state(cid, RosterState(status=STATUS_HEALED, count=0,
                                                           healed=True))
            self.healed_labels.append(str(label))
            self.emit(f"\u25b2 {label} — student list healed from the selection-time roster "
                      f"({form_tools.NOT_AUTOLOADED_TOKEN})")
        status = str(rec.get("status") or "")
        if status and status != "OK":
            self.append_detail(f"\u2717 {label} — {status}")

    def _on_run_done(self, payload) -> None:
        if isinstance(payload, (tuple, list)) and len(payload) == 2:
            results, saved_paths = payload
        else:
            results, saved_paths = payload, []
        self.results = results or {}
        self.saved_paths = list(saved_paths or [])
        cfg = self.app.cfg
        targets = cfg.targets
        if self.st_workers is not None and not self.st_workers.finished:
            self.st_workers.finish("workers finished", ok=True)
        n_ok_html = sum(1 for v in self.results.values() if v.get("status") == "OK")
        if self.html_bar is not None:
            self.html_bar.finish(
                ok=(n_ok_html == len(targets)),
                note=f"{n_ok_html}/{len(targets)} verified" if n_ok_html != len(targets) else "")

        if getattr(self.app, "cancel_requested", False) or self.app.bridge.cancelled():
            self._cancel_epilogue()
            return

        self._set_step(3, "Exporting files")
        log, say = self.app.make_log_say(JOB_FINISH)
        self.app.bridge.submit(
            JOB_FINISH,
            lambda s: adapters.job_finish(
                targets, self.results, self.saved_paths, cfg, log, say,
                lambda n: progress_bars.Bar("\U0001f4c4", "pdf", n,
                                            out=self._stream, width=self.run_width),
                self.app.bridge.cancelled))

    def _verdict(self) -> str:
        targets = self.app.cfg.targets
        n_ok = sum(1 for v in self.results.values() if v.get("status") == "OK")
        return f"BULK_RESULT: {'ALL OK' if n_ok == len(targets) else 'CHECK FAILURES'}"

    def _cancel_summary_text(self) -> str:
        targets = self.app.cfg.targets
        n_not = sum(1 for v in self.results.values() if v.get("status") == "NOT_PROCESSED")
        n_done = len(targets) - n_not
        return (f"Cancelled by user — {n_done} class(es) completed, {n_not} not processed; "
                f"no split/PDF this run")

    def _cancel_epilogue(self) -> None:
        cfg = self.app.cfg
        targets = cfg.targets
        path = getattr(self.app, "result_path", None) \
            or os.path.join(adapters.SCRATCH, "bulk_result.json")
        sis_pipeline.cancel_epilogue(targets, self.results, self.app.log_line,
                                     self.app.say_line, path)
        for label, cid in targets:
            rec = self.results.get(label) or {}
            if rec.get("status") == "NOT_PROCESSED":
                self.app.set_roster_state(str(cid),
                                          RosterState(status=STATUS_PENDING, count=0))
        n_ok = sum(1 for v in self.results.values() if v.get("status") == "OK")
        t = self._summary_card(
            self._cancel_summary_text(),
            n_ok=n_ok, n_total=len(targets),
            pdf_ok=0, pdf_total=0, split_ok=0, split_total=0,
            footer_line=self._verdict())
        self._show_summary(t)
        self._set_step(self._current_step, "Cancelled")
        self._set_footer(True)
        self.finished = True
        self._show_next_choice()

    def _on_finish_done(self, summary) -> None:
        cfg = self.app.cfg
        targets = cfg.targets
        if isinstance(summary, dict) and summary.get("cancelled"):
            n_ok = int(summary.get("n_ok", sum(
                1 for v in self.results.values() if v.get("status") == "OK")))
            n_total = int(summary.get("n_targets", len(targets)))
            n_not = sum(1 for v in self.results.values()
                        if v.get("status") == "NOT_PROCESSED")
            n_done = len(targets) - n_not
            title = (f"Cancelled by user — {n_done} class(es) completed, "
                     f"{n_not} not processed; no split/PDF this run")
            t = self._summary_card(
                title, n_ok=n_ok, n_total=n_total,
                pdf_ok=0, pdf_total=0, split_ok=0, split_total=0,
                footer_line=self._verdict())
            self._show_summary(t)
            self._set_step(self._current_step, "Cancelled")
            self._set_footer(True)
            self.finished = True
            self._show_next_choice()
            return
        n_ok = (summary.get("n_ok") if isinstance(summary, dict) else None)
        if n_ok is None:
            n_ok = sum(1 for v in self.results.values() if v.get("status") == "OK")
        n_total = (summary.get("n_targets") if isinstance(summary, dict) else None)
        if n_total is None:
            n_total = len(targets)
        split_ok, split_total, pdf_ok, pdf_total = self._split_counts(summary)
        extra = []
        if self.healed_labels:
            extra.append((f"\u25b2 healed roster: "
                          f"{', '.join(sorted(set(self.healed_labels)))}", AMBER))
        t = self._summary_card(
            "Done", n_ok=int(n_ok), n_total=int(n_total),
            pdf_ok=pdf_ok, pdf_total=pdf_total,
            split_ok=split_ok, split_total=split_total, extra=extra)
        self._show_summary(t)
        self._set_step(3, "Finished")
        self._set_footer(True)
        self.finished = True
        self._show_next_choice()

    def _on_job_error(self, job: str, payload) -> None:
        self.emit_styled(f"FATAL: {job} failed: {payload}", "red")
        self._show_summary(Text("Failed — see log"))
        self._set_footer(True)
        self.finished = True
        self._show_next_choice()

    # -- actions --------------------------------------------------------------
    def action_cancel_or_quit(self) -> None:
        if not self.finished:
            if not getattr(self.app, "cancel_requested", False):
                self.app.cancel_requested = True
                self.app.bridge.cancel()
                self.emit_styled("Cancellation requested — finishing the class in flight; "
                                 "no new classes will start.", AMBER)
            return
        self.app.exit(0)

    def action_next_left(self) -> None:
        """Left arrow does nothing on the finished screen (R3 spec); it is
        equally inert during an active run, where arrows have no function."""

    def action_next_commit(self) -> None:
        """Right arrow commits the highlighted What-next? option - exactly
        what Enter/Space do - but only once the run has finished."""
        if not self.finished:
            return
        try:
            self.query_one("#next", RadioSet).action_toggle_button()
        except Exception:
            pass

    def on_choice_picked(self, event: ChoicePicked) -> None:
        """The user committed a What-next? option (Enter/Space/click on the
        RadioSet, or Right via action_next_commit). The mount-time highlight
        of "Extract again" sets no value and posts nothing, so it can never
        auto-commit; an idempotent re-click still commits (R2 machinery)."""
        if event.set_id != "next":
            return
        pressed = self.query_one("#next", RadioSet).pressed_button
        if pressed is None:
            return
        if pressed.id == "next-again":
            # fresh wizard, DEFAULT values: a NEW SetupScreen composes them
            # from scratch - the previous run's answers are never carried in.
            self.app.switch_screen(SetupScreen())
        elif pressed.id == "next-exit":
            self.app.exit(0)
