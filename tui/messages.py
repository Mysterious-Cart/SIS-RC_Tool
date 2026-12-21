"""Textual Message classes + job/event name constants for the TUI."""
from __future__ import annotations

from textual.message import Message

JOB_CONNECT = "connect"
JOB_INVENTORY = "inventory"
JOB_ROSTER = "roster"
JOB_RUN = "run"
JOB_FINISH = "finish"

EV_OK = "ok"
EV_FAIL = "fail"
EV_ERROR = "error"
EV_STAGE = "stage"
EV_CLASS_DONE = "class_done"
EV_DONE = "done"


class ConsoleWrite(Message):
    """Raw text written by a Bar/StageLine out= stream."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


class BridgeEvent(Message):
    """Job outcome/event from the browser thread."""

    def __init__(self, job: str, name: str, payload: object = None) -> None:
        super().__init__()
        self.job = job
        self.name = name
        self.payload = payload
