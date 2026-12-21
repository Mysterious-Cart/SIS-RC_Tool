"""Single dedicated Playwright thread + FIFO job queue for the TUI.

Playwright's sync API and the persistent context are bound to the thread that
created them, so ALL browser work runs on one daemon thread owned by the
bridge; the UI thread only submits callables and consumes Textual messages.
"""
from __future__ import annotations

import queue
import threading
from typing import Callable

from tui import adapters
from tui.messages import (BridgeEvent, EV_DONE, EV_ERROR, JOB_CONNECT)

_STOP = object()


class BrowserBridge:
    """One dedicated daemon thread owns sync_playwright() and every Page object."""

    def __init__(self, post: Callable[[object], None]) -> None:
        self._post = post              # app.post_message (thread-safe)
        self._q: "queue.Queue" = queue.Queue()
        self.cancel_event = threading.Event()
        self._thread = None
        self._session = None

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="sis-browser",
                                        daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                session = adapters.open_session(pw)
                self._session = session
                while True:
                    item = self._q.get()
                    if item is _STOP:
                        adapters.close_session(session)
                        break
                    job, fn = item
                    try:
                        result = fn(session)
                        self._post(BridgeEvent(job, EV_DONE, result))
                    except Exception as e:
                        self._post(BridgeEvent(job, EV_ERROR, repr(e)[:300]))
        except Exception as e:
            self._post(BridgeEvent(JOB_CONNECT, EV_ERROR, repr(e)[:300]))

    def submit(self, job: str, fn: Callable[[adapters.Session], object]) -> None:
        self._q.put((job, fn))

    def cancel(self) -> None:
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        self.cancel_event.clear()

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def stop(self) -> None:
        self._q.put(_STOP)
        t = self._thread
        if t is not None:
            t.join(timeout=5)
        if t is None or not t.is_alive():
            s = self._session
            if s is not None:
                adapters.close_session(s)
            self._session = None
