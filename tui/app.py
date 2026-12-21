"""ExtractApp + run_tui(): the Textual application entry point."""
from __future__ import annotations

import datetime
import os
import sys

from textual.app import App
from textual.binding import Binding

from tui import adapters
from tui.bridge import BrowserBridge
from tui.messages import (BridgeEvent, ConsoleWrite, JOB_CONNECT, JOB_INVENTORY)
from tui.screens_classes import ClassScreen  # noqa: F401
from tui.screens_connect import ConnectScreen
from tui.screens_run import RunScreen
from tui.screens_setup import SetupScreen  # noqa: F401
from tui.screens_students import StudentScreen  # noqa: F401
from tui.state import RunConfig
from tui.widgets_badges import CSS_TEXT


class ExtractApp(App[int]):
    CSS = CSS_TEXT
    BINDINGS = [Binding("ctrl+c", "quit_guard", "Quit", show=False, priority=True)]

    def __init__(self, bridge=None, log_file=None, log_path=None) -> None:
        super().__init__()
        self.bridge = bridge if bridge is not None else BrowserBridge(self.post_message)
        self.inventory = None
        self.cfg = RunConfig()
        self.rosters: dict = {}
        self.roster_rows: dict = {}
        self.cancel_requested = False
        self.result_path = None
        self.log_path = log_path or os.path.join(adapters.SCRATCH, "bulk_log.txt")
        self._log_file = log_file
        self._owns_log = False

    # -- lifecycle ----------------------------------------------------------
    def on_mount(self) -> None:
        if self.result_path is None:
            self.result_path = os.path.join(adapters.SCRATCH, "bulk_result.json")
        self.bridge.start()
        self.push_screen(ConnectScreen())

    def on_unmount(self) -> None:
        try:
            self.bridge.stop()
        except Exception:
            pass
        if self._owns_log and self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

    # -- log helpers ---------------------------------------------------------
    def write_log_file(self, line: str) -> None:
        try:
            if self._log_file is None:
                os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
                self._log_file = open(self.log_path, "a", encoding="utf-8")
                self._owns_log = True
            self._log_file.write(line + "\n")
            self._log_file.flush()
        except Exception:
            pass

    def log_line(self, *a) -> None:
        """UI-thread log() detail channel: LOG file + dim RichLog line."""
        line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] " \
            + " ".join(str(x) for x in a)
        self.write_log_file(line)
        scr = self.screen
        if hasattr(scr, "append_detail"):
            scr.append_detail(line)

    def say_line(self, *a) -> None:
        """UI-thread say(): screen emit() (log pane + LOG file)."""
        line = " ".join(str(x) for x in a)
        scr = self.screen
        if hasattr(scr, "emit"):
            scr.emit(line)
        else:
            self.write_log_file(line)

    def make_log(self, job: str):
        """Thread-safe log() callable for bridge-thread job functions."""
        def _log(*a):
            line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] " \
                + " ".join(str(x) for x in a)
            self.post_message(BridgeEvent(job, "log", line))
        return _log

    def make_say(self, job: str):
        """Thread-safe say() callable for bridge-thread job functions."""
        def _say(*a):
            self.post_message(BridgeEvent(job, "say", " ".join(str(x) for x in a)))
        return _say

    def make_log_say(self, job: str):
        return self.make_log(job), self.make_say(job)

    # -- job submission ------------------------------------------------------
    def start_connect(self) -> None:
        self.cancel_requested = False
        log, say = self.make_log_say(JOB_CONNECT)
        self.bridge.submit(
            JOB_CONNECT,
            lambda s: adapters.job_connect(s, log, say, adapters.SCRATCH,
                                           self.bridge.cancelled))

    def start_inventory(self) -> None:
        log = self.make_log(JOB_INVENTORY)
        self.bridge.submit(JOB_INVENTORY, lambda s: adapters.job_inventory(s, log))

    def start_roster(self, label, cid, screen) -> None:
        screen.submit_roster_job(label, cid)

    def start_run(self) -> None:
        self.cancel_requested = False
        try:
            self.bridge.reset_cancel()
        except Exception:
            pass
        self.switch_screen(RunScreen())

    # -- shared state --------------------------------------------------------
    def set_roster_state(self, cid, state) -> None:
        self.rosters[str(cid)] = state
        scr = self.screen
        if hasattr(scr, "refresh_rosters"):
            try:
                scr.refresh_rosters()
            except Exception:
                pass

    # -- message plumbing ----------------------------------------------------
    def on_console_write(self, msg: ConsoleWrite) -> None:
        scr = self.screen
        if hasattr(scr, "handle_console_write"):
            scr.handle_console_write(msg.text)

    def on_bridge_event(self, msg: BridgeEvent) -> None:
        scr = self.screen
        if hasattr(scr, "handle_bridge_event"):
            scr.handle_bridge_event(msg)

    def action_quit_guard(self) -> None:
        scr = self.screen
        if hasattr(scr, "action_cancel_or_quit") and not getattr(scr, "finished", True):
            scr.action_cancel_or_quit()
        else:
            self.exit(0)


def run_tui() -> int:
    log_file = None
    try:
        main_mod = sys.modules.get("__main__")
        lf = getattr(main_mod, "LOG", None) if main_mod is not None else None
        if lf is not None and not getattr(lf, "closed", False):
            log_file = lf
    except Exception:
        log_file = None
    app = ExtractApp(log_file=log_file)
    app.run()
    return int(app.return_code or 0)
