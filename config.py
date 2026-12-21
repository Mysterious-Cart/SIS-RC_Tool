"""Project-wide constants for sis-report-cards.

Everything the tools touch is derived from PROJECT_ROOT (the folder this file
lives in), so the whole directory can be moved or copied freely. Site-specific
URLs live here too, keeping the runner modules generic.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# --- browser selection (env: SIS_BROWSER) -------------------------------------
# "msedge" (default; zero setup on Windows) | "chrome" (system Google Chrome) |
# "bundled" (Playwright's own Chromium; one-time `playwright install chromium`).
# Each channel keeps its OWN profile dir so logged-in sessions never mix.
_raw = os.environ.get("SIS_BROWSER", "msedge").strip().lower()
BROWSER_NAME = {"edge": "msedge", "browser": "msedge",
                "bundled": "chromium", "playwright": "chromium"}.get(_raw, _raw)
BROWSER_CHANNEL = None if BROWSER_NAME == "chromium" else BROWSER_NAME

# --- directories (all inside the project folder, so it stays movable) -------
def _project_root() -> Path:
    """Source mode: this file's folder. Frozen (PyInstaller exe): a self-contained
    output tree — every run resource (downloads, logs, profile) lives under
    <exe folder>/SIS_Export/, created on demand."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent
    return Path(sys.executable).resolve().parent / "SIS_Export"


PROJECT_ROOT = _project_root()
PROFILE_DIR = PROJECT_ROOT / ("profile" if BROWSER_NAME == "msedge" else f"profile-{BROWSER_NAME}")
DOWNLOADS_DIR = PROJECT_ROOT / "downloads"    # export root; html/ + pdf/ subfolders inside
HTML_DIR = DOWNLOADS_DIR / "html"             # generated report-card HTML files
PDF_DIR = DOWNLOADS_DIR / "pdf"               # exported PDFs (same stem as the HTML)
# Both subfolders are created on demand by sis_bulk.py / html_to_pdf.py (never at import).

# --- site endpoints ----------------------------------------------------------
BASE_URL = "https://sis.paragonisc.edu.kh"
LOGIN_PAGE_URL = BASE_URL + "/"               # cold load redirects to /app/home (~20-50 s)
REPORT_CARD_URL = BASE_URL + "/app/reports/report-card"
AUTHED_URL_MARKER = "/app/"        # signed-in app URLs contain this marker
LOGOUT_MARKER = "/auth/logout"     # unauthenticated requests bounce here

# --- browser settings (channel itself selected above via SIS_BROWSER) --------
VIEWPORT = {"width": 1440, "height": 900}
EXTRA_LAUNCH_ARGS = ["--no-first-run", "--no-default-browser-check"]
NAVIGATION_TIMEOUT_MS = 60_000
SETTLE_WAIT_MS = 2_500             # let XHR-driven widgets populate after load
