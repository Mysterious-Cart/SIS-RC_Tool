"""CR/LF-aware mirror stream for Bar/StageLine output under Textual."""
from __future__ import annotations

from typing import Callable

from .messages import ConsoleWrite


class ConsoleMirror:
    """Applies Bar/StageLine TTY writes (\\r / \\n) onto two text sinks.

    on_replace(text) = current in-place line (status area);
    on_commit(line) = finished line (log pane).
    """

    def __init__(self, on_replace: Callable[[str], None],
                 on_commit: Callable[[str], None]) -> None:
        self._on_replace = on_replace
        self._on_commit = on_commit
        self._pending = ""
        self._last_displayed = ""

    def _set_replace(self, text: str) -> None:
        # Skip no-op redraws so one update = one on_replace call.
        if text != self._last_displayed:
            self._last_displayed = text
            self._on_replace(text)

    def feed(self, text: str) -> None:
        """Called on the UI thread from ConsoleWrite."""
        for ch in str(text):
            if ch == "\r":
                self._set_replace(self._pending.rstrip())
                self._pending = ""
            elif ch == "\n":
                line = self._pending.rstrip()
                if line:
                    self._on_commit(line)
                self._pending = ""
            else:
                self._pending += ch
        # The characters written after the last '\r' are the live status line.
        rest = self._pending.rstrip()
        if rest:
            self._set_replace(rest)

    def reset(self) -> None:
        self._pending = ""
        self._last_displayed = ""
        self._on_replace("")


class MirrorStream:
    """File-like for Bar(out=) / StageLine(out=).

    isatty() -> True, encoding='utf-8', flush() -> None. write(text) posts
    ConsoleWrite(text) to the app (thread-safe); never touches sys.stdout.
    """

    encoding = "utf-8"

    def __init__(self, post: Callable[[object], None]) -> None:
        self._post = post

    def isatty(self) -> bool:
        return True

    def flush(self) -> None:
        return None

    def write(self, text: str) -> int:
        if text:
            self._post(ConsoleWrite(str(text)))
        return len(text)
