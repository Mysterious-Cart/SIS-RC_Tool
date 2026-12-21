"""Badge texts, cell-fitting, colours and app CSS for the SIS TUI.

Rules: always build rich.text.Text objects (never markup strings) - Khmer names
and class tags containing '[' must render literally. Size columns with
fit_cells (rich.cells.cell_len, not len).
"""
from __future__ import annotations

from rich.cells import cell_len
from rich.text import Text

import form_tools

ACCENT = "#4472C4"
AMBER = "#d19a00"
BADGE_STYLE = {"pending": "dim", "loaded": "bold green",
               "healed": f"bold {AMBER}", "failed": "bold red"}
BADGE_GLYPH = {"pending": "\u00b7", "loaded": "\u2713",
               "healed": "\u25b2", "failed": "\u2717"}
HEAL_TOKENS = (form_tools.NOT_AUTOLOADED_TOKEN,)           # amber lines in the log pane
FAIL_TOKENS = (form_tools.HEAL_FAIL_STATUS, "EMPTY_ROSTER_SKIP",
               "FAILED_STALE_ROSTER", "FAILED", "ERROR")  # red lines


def badge(status: str, count: int = 0, extra: str = "") -> Text:
    """Coloured badge Text, e.g. '✓ loaded 23' / '▲ healed' / '✗ failed'."""
    glyph = BADGE_GLYPH.get(status, "\u00b7")
    style = BADGE_STYLE.get(status, "dim")
    txt = f"{glyph} {status}"
    if count and status in ("loaded", "healed"):
        txt += f" {count}"
    if extra:
        txt += f" {extra}"
    return Text(txt, style=style)


def class_prompt(label: str, status: str, count: int = 0) -> Text:
    """Class label followed by its roster badge (order fixed: label first)."""
    t = Text()
    t.append(str(label))
    t.append(" ")
    t.append(badge(status, count))
    return t


def fit_cells(text: str, width: int) -> str:
    """Truncate text to at most `width` terminal cells (ellipsis '…')."""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    ell = "\u2026"
    if width <= cell_len(ell):
        return ell
    budget = width - cell_len(ell)
    out = []
    used = 0
    for ch in text:
        w = cell_len(ch)
        if used + w > budget:
            break
        out.append(ch)
        used += w
    return "".join(out) + ell


def student_prompt(index: int, name: str | None, sid: str, width: int = 48) -> Text:
    """'1. NAME (sid)' fitted to width cells, literal Text (no markup)."""
    nm = name if name else "(no name text)"
    raw = f"{index}. {nm} ({sid})"
    return Text(fit_cells(raw, width))


def log_text(line: str) -> Text:
    """Text(line) with amber/red style when a token matches, else plain."""
    if any(tok in line for tok in HEAL_TOKENS):
        return Text(line, style=AMBER)
    if any(tok in line for tok in FAIL_TOKENS):
        return Text(line, style="red")
    return Text(line)


CSS_TEXT = """
Screen {
    layout: vertical;
    background: $surface;
    color: $text;
    padding: 0 1;
}
Static#title {
    height: 1;
    text-style: bold;
    color: $text;
    margin: 0 0 1 0;
}
Static#heading {
    height: auto;
    text-style: bold;
    color: #4472C4;
    margin: 0 0 1 0;
}
.label {
    height: 1;
    color: $text;
    margin: 1 0 0 0;
}
.hint {
    height: auto;
    color: $text-muted;
    margin: 0 0 1 0;
}
.step {
    height: auto;
}
#instruction {
    height: auto;
    margin: 0 0 1 0;
    color: $text;
}
#statusrow {
    height: 1;
}
#status {
    height: auto;
    color: $text;
}
#step {
    height: auto;
    text-style: bold;
    color: #4472C4;
    margin: 0 0 1 0;
}
#upcoming {
    height: auto;
    color: $text-muted;
    margin: 0 0 1 0;
}
#selfheal {
    height: auto;
    color: $text-muted;
    margin: 0 0 1 0;
}
#log {
    height: 1fr;
    margin: 1 0 0 0;
    border-top: solid $panel;
    background: $background;
}
#log.collapsed {
    height: 0;
    margin: 0;
    padding: 0;
    border: none;
}
#log-hint {
    height: 1;
    color: $text-muted;
    margin: 0 0 1 0;
}
#summary {
    height: auto;
    margin: 1 0 0 0;
    padding: 1 2;
    border: round #4472C4;
    background: $panel;
    color: $text;
}
#next-wrap {
    height: auto;
    margin: 1 0 0 0;
}
#warn {
    color: $warning;
    height: auto;
    margin: 0 0 1 0;
}
#hint {
    height: auto;
    color: $text-muted;
}
#rtype {
    height: auto;
}
#scope {
    height: auto;
}
#workers {
    height: auto;
    color: $text-muted;
    margin: 0 0 1 0;
}
SelectionList {
    height: 1fr;
    background: $surface;
}
RadioSet {
    height: auto;
    margin: 0 0 1 0;
}
Input {
    margin: 0 0 1 0;
}
Input:focus {
    border: tall #4472C4;
}
RichLog {
    height: 1fr;
    background: $background;
}
ConnectScreen #log {
    height: 14;
}
StudentScreen #log {
    height: 6;
}
LoadingIndicator {
    height: 1;
    width: 3;
    color: #4472C4;
}
#footer {
    height: 1;
    color: $text-muted;
    background: $panel;
    padding: 0 1;
    margin: 1 0 0 0;
}
"""
