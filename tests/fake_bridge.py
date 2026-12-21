"""Offline stand-in for tui.bridge.BrowserBridge used by pilot tests."""
from __future__ import annotations

import threading


class FakeBridge:
    """Same methods as BrowserBridge; records submit(job, fn) calls.

    Tests deliver results themselves via app.post_message(BridgeEvent(...)).
    """

    def __init__(self, post=None):
        self.post = post
        self.submits = []          # [(job, fn)]
        self.jobs = []             # job names in submission order
        self.cancel_event = threading.Event()
        self.started = False
        self.stopped = False
        self.cancel_calls = 0

    def start(self) -> None:
        self.started = True

    def submit(self, job, fn) -> None:
        self.submits.append((job, fn))
        self.jobs.append(job)

    def cancel(self) -> None:
        self.cancel_calls += 1
        self.cancel_event.set()

    def reset_cancel(self) -> None:
        self.cancel_event.clear()

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def stop(self) -> None:
        self.stopped = True
