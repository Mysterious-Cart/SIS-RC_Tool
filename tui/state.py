"""Plain data models shared by the TUI screens."""
from __future__ import annotations

from dataclasses import dataclass, field

MODE_CLASS = "class"
MODE_STUDENT = "student"

STATUS_PENDING = "pending"
STATUS_LOADED = "loaded"
STATUS_HEALED = "healed"
STATUS_FAILED = "failed"


@dataclass
class Inventory:
    classes: list[tuple[str, str]]        # [(label, cid)] as sis_select.fetch_classes
    live_types: list[tuple[str, str]]     # [(label, value)] as form_tools.fetch_report_types
    controls: list[dict]                  # as form_tools.discover_assessment_controls


@dataclass
class RunConfig:
    mode: str = MODE_CLASS
    term: str = "21"
    title: str = "Term 1 Report Card"
    report_type_label: str | None = None
    report_type_value: str | None = None
    scope: object = None                  # None | "all" | list[str]
    targets: list[tuple[str, str]] = field(default_factory=list)
    students: dict[str, list[tuple[str, str]]] | None = None
    known_rosters: dict = field(default_factory=dict)   # cid AND label -> [[sid, name], ...]
    workers: int = 0                      # 0 = not computed yet


@dataclass
class RosterState:
    status: str = STATUS_PENDING
    count: int = 0
    healed: bool = False
