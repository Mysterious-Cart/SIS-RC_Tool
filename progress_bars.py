"""Hand-rolled terminal progress bars for the SIS bulk runner (no deps).

Two sequential bars per run: downloads ("html") then PDF conversion ("pdf").
While processing, the console shows ONLY bar lines plus the final summary;
all per-class/per-file detail goes to the log file (sis_bulk.log).

Renderer rules (Windows-terminal safe):
- TTY: one line redrawn in place with \\r, space-padded so a shorter line fully
  overwrites a longer previous one, never wider than the terminal.
- Non-TTY (piped output, Start-Process -WindowStyle Hidden, frozen exe without
  a console): no per-update spam - at most one compact line every
  MIN_NON_TTY_SECONDS (~10 s), plus the final summary lines.
- Glyphs the console codec cannot encode fall back to ASCII (cmd.exe cp850/
  cp437), and every write is best-effort: a dead or closed stdout must never
  kill a run. Dry runs never construct bars (sis_bulk exits before processing).
"""
from __future__ import annotations

import shutil
import sys
import time

MIN_NON_TTY_SECONDS = 10.0

# Unicode -> ASCII fallbacks for consoles that cannot encode them.
_ASCII = {"\u2b07": "v", "\u2713": "OK", "\u26a0": "!", "\u2014": "-",
          "\u2026": "...", "\U0001f4c4": "P"}


def human_bytes(n) -> str:
    """1234567 -> '1.2MB'; bytes stay exact ('8B')."""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024.0 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}GB"


class Bar:
    """One in-place progress line: advance(note) per item, finish(ok, note)."""

    def __init__(self, icon, label, total, width=None, clock=None, out=None):
        self.icon = icon
        self.label = label
        self.total = max(0, int(total))
        self.done = 0
        self._width = width
        self._clock = clock or time.monotonic
        self._out = out                        # injectable stream (selftests)
        self._last_len = 0
        self._t0 = self._last_emit = self._clock()
        self._tty = None
        self.finished = False

    # -- stream helpers ---------------------------------------------------
    def _stream(self):
        return self._out if self._out is not None else sys.stdout

    def _is_tty(self) -> bool:
        if self._tty is None:
            try:
                self._tty = bool(self._stream().isatty())
            except Exception:
                self._tty = False
        return self._tty

    def _write(self, text: str) -> None:
        st = self._stream()
        if st is None:
            return
        enc = getattr(st, "encoding", None) or "utf-8"
        try:
            text.encode(enc)
        except (UnicodeEncodeError, LookupError, ValueError):
            # codec cannot render some glyph -> substitute ASCII equivalents
            text = "".join(_ASCII.get(ch, ch if ord(ch) < 128 else "?")
                           for ch in text)
        try:
            st.write(text)
            st.flush()
        except Exception:
            pass  # a dead console must never kill the run

    def _line(self, note: str = "") -> str:
        width = self._width or max(40, shutil.get_terminal_size((80, 24)).columns - 1)
        text = f"{self.icon} {self.label} {self.done}/{self.total}"
        if note:
            text += f" \u2014 {note}"
        if len(text) > width:
            text = text[:width - 1] + "\u2026"
        return text

    # -- public API --------------------------------------------------------
    def advance(self, note: str = "") -> None:
        if self.finished:
            return
        self.done += 1
        self._render(note)

    def _render(self, note: str = "") -> None:
        line = self._line(note)
        if self._is_tty():
            pad = " " * max(0, self._last_len - len(line))
            self._write("\r" + line + pad)
            self._last_len = len(line)
        else:
            now = self._clock()
            if now - self._last_emit >= MIN_NON_TTY_SECONDS:
                self._write(f"[{now - self._t0:5.1f}s] {line}\n")
                self._last_emit = now

    def finish(self, ok: bool = True, note: str = "") -> None:
        if self.finished:
            return
        self.finished = True
        mark = "\u2713" if ok else "\u26a0"
        line = f"{mark} {self.label} {self.done}/{self.total}"
        if note:
            line += f" \u2014 {note}"
        if self._is_tty():
            self._write("\r" + " " * self._last_len + "\r")
            self._write(line + "\n")
        else:
            self._write(line + "\n")


class StageLine:
    """Single in-place status line for ONE wait stage (2026-12-17 loading feedback).

    Wraps the network-dependent stages between class selection and the first
    progress bar ('Fetching classes ...', 'Loading roster 7A ...'): start(note)
    shows the waiting line, finish(note, ok) replaces it with a final
    verdict-style line carrying the elapsed seconds.

    Renderer rules mirror Bar, simplified for single-shot stages:
    - TTY: one line redrawn in place with \\r; tick() only advances the spinner
      frame (callers that poll internally may tick between updates).
    - Non-TTY (piped output, hidden Start-Process, dry-run-style redirection):
      NO in-place games - every transition becomes ONE plain sequential line,
      so redirected captures stay readable and never see \\r spam.
    - Pure-ASCII spinner frames encode on every console codec; the final-line
      glyphs go through Bar's _ASCII fallback, and every write is best-effort:
      a dead or closed stdout must never kill a run (Bar rules).
    """

    FRAMES = "/-\\|"          # pure ASCII: encodes on cp850/cp437/utf-8 alike

    def __init__(self, label, out=None, clock=None):
        self.label = str(label)
        self._out = out                        # injectable stream (selftests)
        self._clock = clock or time.monotonic
        self._t0 = self._clock()
        self._note = ""
        self._frame = 0
        self._last_len = 0
        self._tty = None
        self.started = False
        self.finished = False

    # -- stream helpers (Bar rules; Bar itself stays untouched) --------------
    def _stream(self):
        return self._out if self._out is not None else sys.stdout

    def _is_tty(self):
        if self._tty is None:
            try:
                self._tty = bool(self._stream().isatty())
            except Exception:
                self._tty = False
        return self._tty

    def _write(self, text):
        st = self._stream()
        if st is None:
            return
        enc = getattr(st, "encoding", None) or "utf-8"
        try:
            text.encode(enc)
        except (UnicodeEncodeError, LookupError, ValueError):
            text = "".join(_ASCII.get(ch, ch if ord(ch) < 128 else "?")
                           for ch in text)
        try:
            st.write(text)
            st.flush()
        except Exception:
            pass  # a dead console must never kill the run

    def _line(self):
        el = self._clock() - self._t0
        frame = self.FRAMES[self._frame % len(self.FRAMES)]
        text = f"{frame} {self.label}"
        if self._note:
            text += f" - {self._note}"
        return f"{text} ({el:4.1f}s)"

    # -- public API -----------------------------------------------------------
    def start(self, note=""):
        """Show the waiting line (TTY: in place; non-TTY: one plain line)."""
        if self.finished:
            return
        self.started = True
        self._note = str(note)
        line = self._line()
        if self._is_tty():
            self._write("\r" + line)
            self._last_len = len(line)
        else:
            self._write(line + "\n")

    def tick(self):
        """Advance the spinner frame (TTY only; non-TTY ticks are silent)."""
        if not self.started or self.finished or not self._is_tty():
            return
        self._frame += 1
        line = self._line()
        self._write("\r" + line + " " * max(0, self._last_len - len(line)))
        self._last_len = len(line)

    def renote(self, note=""):
        """Update the waiting note WITHOUT finishing: TTY redraws in place,
        non-TTY stays silent (stage transitions are the only plain lines, so
        redirected captures never see per-update spam)."""
        if not self.started or self.finished:
            return
        self._note = str(note)
        if self._is_tty():
            line = self._line()
            self._write("\r" + line + " " * max(0, self._last_len - len(line)))
            self._last_len = len(line)

    def finish(self, note="", ok=True):
        """End the stage: clear the in-place line (TTY) and print the verdict."""
        if self.finished:
            return
        self.finished = True
        mark = "\u2713" if ok else "\u26a0"
        el = self._clock() - self._t0
        final = f"{mark} {self.label}"
        if note:
            final += f" - {note}"
        final += f" ({el:4.1f}s)"
        if self._is_tty():
            self._write("\r" + " " * self._last_len + "\r")
            self._write(final + "\n")
        else:
            self._write(final + "\n")
