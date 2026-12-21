"""Shared Screen plumbing: mirror + log pane + status line."""
from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import RichLog, Static

import form_tools
import progress_bars
from tui import adapters as _adapters
from tui.console_mirror import ConsoleMirror, MirrorStream
from tui.messages import (BridgeEvent, ConsoleWrite, EV_DONE, JOB_ROSTER,  # noqa: F401
                          JOB_RUN)
from tui.state import RosterState, STATUS_FAILED, STATUS_HEALED, STATUS_LOADED, STATUS_PENDING
from tui.widgets_badges import ACCENT, log_text


class KeyFooter(Static):
    """Identical styled footer bar on every screen; contextual keys only."""

    def __init__(self, keys=()):
        super().__init__(id="footer", classes="footer-bar", markup=False)
        self._keys = []
        self.set_keys(keys)

    def set_keys(self, keys) -> None:
        self._keys = [(str(k), str(v)) for k, v in keys]
        t = Text()
        for i, (key, label) in enumerate(self._keys):
            if i:
                t.append("   ", style="dim")
            t.append(key, style=f"bold {ACCENT}")
            t.append(" " + label, style="dim")
        self.update(t)

    @property
    def keys(self):
        return list(self._keys)


class SisScreen(Screen):
    STATUS_ID = "#status"
    LOG_ID = "#log"

    BINDINGS = [Binding("ctrl+q", "quit_app", "Quit", show=False)]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._mirror = None
        self._roster_stage = None
        self._roster_label = ""
        self._roster_cid = ""

    # -- mirror plumbing ---------------------------------------------------
    @property
    def stream(self) -> MirrorStream:
        return MirrorStream(post=self.app.post_message)

    def make_mirror(self) -> ConsoleMirror:
        return ConsoleMirror(self.set_status, self.append_log)

    def handle_console_write(self, text: str) -> None:
        if self._mirror is None:
            self._mirror = self.make_mirror()
        self._mirror.feed(text)

    def set_status(self, text: str) -> None:
        try:
            w = self.query_one(self.STATUS_ID, Static)
            w.update(Text(text) if text else Text(""))
        except Exception:
            pass

    def append_log(self, line: str) -> None:
        try:
            logw = self.query_one(self.LOG_ID, RichLog)
            logw.write(log_text(line))
        except Exception:
            pass

    def append_detail(self, line: str) -> None:
        """log() detail line: dim unless a heal/fail token matches."""
        t = log_text(line)
        if not t.spans and not t.style:
            t = Text(line, style="dim")
        try:
            logw = self.query_one(self.LOG_ID, RichLog)
            logw.write(t)
        except Exception:
            pass

    def emit_styled(self, line: str, style: str) -> None:
        try:
            logw = self.query_one(self.LOG_ID, RichLog)
            logw.write(Text(line, style=style))
        except Exception:
            pass
        try:
            self.app.write_log_file(line)
        except Exception:
            pass

    def emit(self, line: str) -> None:
        """say() equivalent for this screen: log pane + LOG file."""
        self.append_log(line)
        try:
            self.app.write_log_file(line)
        except Exception:
            pass

    # -- bridge events -----------------------------------------------------
    def handle_bridge_event(self, msg: BridgeEvent) -> bool:
        """Handle log/say streamed from the bridge thread; True if consumed."""
        if msg.name == "log":
            line = str(msg.payload or "")
            self.append_detail(line)
            try:
                self.app.write_log_file(line)
            except Exception:
                pass
            return True
        if msg.name == "say":
            self.emit(str(msg.payload or ""))
            return True
        return False

    # -- roster job helpers -------------------------------------------------
    def submit_roster_job(self, label: str, cid: str) -> None:
        st = _adapters_stage(f"Loading roster {label}", self.stream)
        st.start("setting the class and waiting for the student list ...")
        self._roster_stage = st
        self._roster_label, self._roster_cid = label, str(cid)

        def _on_wait():
            try:
                st.tick()
            except Exception:
                pass

        def _on_retry():
            try:
                st.renote("retrying - re-applying the class field with escalated triggers ...")
            except Exception:
                pass

        log = self.app.make_log(JOB_ROSTER)
        cid_str = str(cid)
        self.app.bridge.submit(
            JOB_ROSTER,
            lambda s: _adapters.job_roster(s, cid_str, log, _adapters.SCRATCH, _on_wait, _on_retry))

    def apply_roster_done(self, payload) -> tuple[str, str]:
        """Apply a successful JOB_ROSTER payload to app state + stage line."""
        st = self._roster_stage
        label, cid = self._roster_label, str(self._roster_cid)
        if isinstance(payload, tuple) and len(payload) == 2:
            rows, healed = payload
        else:
            rows, healed = payload, False
        rows = list(rows or [])
        if rows:
            if st is not None:
                st.finish(f"{len(rows)} student(s)", ok=True)
            status = STATUS_HEALED if healed else STATUS_LOADED
            self.app.set_roster_state(cid, RosterState(status=status, count=len(rows),
                                                       healed=bool(healed)))
            self.app.roster_rows[cid] = [tuple(r) for r in rows]
            self.app.cfg.known_rosters[cid] = [list(r) for r in rows]
            self.app.cfg.known_rosters[label] = [list(r) for r in rows]
        else:
            if st is not None:
                st.finish("EMPTY after retries - FIELD_SET_FAILED_STUDENTS", ok=False)
            self.app.set_roster_state(cid, RosterState(status=STATUS_FAILED, count=0,
                                                       healed=False))
            self.emit(f"!! {form_tools.HEAL_FAIL_STATUS} roster {cid}: #students never populated "
                      f"(screenshot: logs/roster_fail_{cid}.png)")
        return label, cid

    def apply_roster_error(self, payload) -> tuple[str, str]:
        st = self._roster_stage
        label, cid = self._roster_label, str(self._roster_cid)
        if st is not None:
            st.finish("roster failed", ok=False)
        self.app.set_roster_state(cid, RosterState(status=STATUS_FAILED, count=0,
                                                   healed=False))
        self.emit(f"!! {form_tools.HEAL_FAIL_STATUS} roster {cid}: roster job failed: "
                  f"{str(payload)[:200]}")
        return label, cid

    # -- roster state hooks -------------------------------------------------
    def refresh_rosters(self) -> None:
        """Called by the app when app.rosters changes while this screen is active."""
        return None

    # -- actions -------------------------------------------------------------
    def action_quit_app(self) -> None:
        self.app.exit(0)

    def action_abort(self) -> None:
        """Escape handler for pre-run screens: bridge.cancel(); app.exit(0)."""
        try:
            self.app.cancel_requested = True
            self.app.bridge.cancel()
        except Exception:
            pass
        self.app.exit(0)


def _adapters_stage(label, stream):
    return progress_bars.StageLine(label, out=stream)
