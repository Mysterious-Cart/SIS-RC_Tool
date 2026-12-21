"""ConnectScreen: open the session, wait for manual sign-in, load inventory."""
from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import LoadingIndicator, RichLog, Static

from progress_bars import StageLine
from tui.messages import (BridgeEvent, EV_DONE, EV_ERROR, EV_FAIL, EV_OK,
                          JOB_CONNECT, JOB_INVENTORY)
from tui.screens_base import KeyFooter, SisScreen


class ConnectScreen(SisScreen):
    BINDINGS = [
        Binding("escape", "abort", "Quit"),
        Binding("r", "retry", "Retry"),
        Binding("ctrl+q", "quit_app", "Quit", show=False),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._failed = False
        self._st = None

    def compose(self):
        yield Static("SIS report-card extractor", id="title")
        yield Static(Text(
            "A browser window is opening. Sign in there by hand; this screen advances "
            "automatically when the report-card form is ready. The tool never reads, "
            "asks for or types credentials."), id="instruction")
        with Horizontal(id="statusrow"):
            yield LoadingIndicator(id="spinner")
            yield Static("", id="status", markup=False)
        yield RichLog(id="log", markup=False, highlight=False, max_lines=2000,
                      auto_scroll=True)
        yield KeyFooter([("Esc", "Quit"), ("R", "Retry")])

    def on_mount(self) -> None:
        self.app.start_connect()

    def _show_spinner(self, on: bool) -> None:
        try:
            self.query_one("#spinner", LoadingIndicator).display = on
        except Exception:
            pass

    def _finish_stage(self, note: str, ok: bool) -> None:
        if self._st is not None:
            self._st.finish(note, ok=ok)
            self._st = None

    def _on_connected(self) -> None:
        if getattr(self.app, "cancel_requested", False):
            self.app.exit(0)
            return
        self._failed = False
        self._st = StageLine("Fetching classes", out=self.stream)
        self._st.start("reading the live class list ...")
        self.app.start_inventory()

    def _on_connect_failed(self, reason: str) -> None:
        if getattr(self.app, "cancel_requested", False):
            self.app.exit(0)
            return
        self._failed = True
        self._show_spinner(False)
        self.set_status("Sign-in was not detected in time. Press r to retry or esc to quit.")

    def _on_inventory(self, inv) -> None:
        n = len(inv.classes) if inv is not None else 0
        self._finish_stage(f"{n} class(es)" if n else "no options found", ok=bool(n))
        self.app.inventory = inv
        if n:
            self._show_spinner(False)
            from tui.screens_setup import SetupScreen
            self.app.switch_screen(SetupScreen())
        else:
            self._failed = True
            self._show_spinner(False)
            self.set_status("No classes found on the live form. "
                            "Press r to retry or esc to quit.")

    def handle_bridge_event(self, msg: BridgeEvent) -> None:
        if super().handle_bridge_event(msg):
            return
        if msg.job == JOB_CONNECT:
            if msg.name in (EV_OK, EV_FAIL):
                if msg.name == EV_OK:
                    self._on_connected()
                else:
                    self._on_connect_failed(str(msg.payload or "timeout"))
            elif msg.name == EV_DONE:
                payload = msg.payload
                ok = bool(payload[0]) if isinstance(payload, (tuple, list)) and payload \
                    else bool(payload)
                reason = str(payload[1]) if isinstance(payload, (tuple, list)) \
                    and len(payload) > 1 else "timeout"
                if ok:
                    self._on_connected()
                else:
                    self._on_connect_failed(reason)
            elif msg.name == EV_ERROR:
                self._failed = True
                self._show_spinner(False)
                self.set_status(f"Could not start the browser session: {msg.payload}. "
                                "Press r to retry or esc to quit.")
        elif msg.job == JOB_INVENTORY:
            if msg.name == EV_DONE:
                self._on_inventory(msg.payload)
            elif msg.name == EV_ERROR:
                self._finish_stage("inventory failed", ok=False)
                self._failed = True
                self._show_spinner(False)
                self.set_status(f"Inventory failed: {msg.payload}. "
                                "Press r to retry or esc to quit.")

    def action_retry(self) -> None:
        if not self._failed:
            return
        self._failed = False
        self.set_status("Retrying ...")
        self._show_spinner(True)
        try:
            self.app.bridge.reset_cancel()
        except Exception:
            pass
        self.app.cancel_requested = False
        self.app.start_connect()
