"""Shared Playwright session helpers.

Every run reuses ONE persistent browser profile (config.PROFILE_DIR) for the
selected channel (env SIS_BROWSER: msedge default | chrome | bundled), so the
logged-in session carries across runs without credentials ever touching files.
Never run two commands at once against the same profile: Edge/Chrome lock their
user-data dir and the second launch fails.
"""
from __future__ import annotations

from playwright.sync_api import BrowserContext, Page

import config


def open_context(playwright, headless: bool) -> BrowserContext:
    """Launch the persistent Edge context backed by this project's profile dir."""
    return playwright.chromium.launch_persistent_context(
        user_data_dir=str(config.PROFILE_DIR),
        channel=config.BROWSER_CHANNEL,
        headless=headless,
        viewport=config.VIEWPORT,
        args=config.EXTRA_LAUNCH_ARGS,
    )


def close_context(context: BrowserContext) -> None:
    """Best-effort close; a dead browser must not mask the real result."""
    try:
        context.close()
    except Exception:  # noqa: S110, BLE001 - best-effort shutdown must never mask results
        pass


def is_authenticated_url(url: str) -> bool:
    """True when a URL looks like a signed-in app page (no logout bounce)."""
    return config.AUTHED_URL_MARKER in url and config.LOGOUT_MARKER not in url


def goto_and_settle(page: Page, url: str) -> None:
    """Navigate and give XHR-driven widgets a moment to render."""
    page.goto(url, wait_until="domcontentloaded", timeout=config.NAVIGATION_TIMEOUT_MS)
    page.wait_for_timeout(config.SETTLE_WAIT_MS)


def profile_lock_hint() -> str:
    """Extra advice shown when Edge refuses to start."""
    return (
        "If Edge refused to start because the profile is busy, close any other "
        f"window using {config.PROFILE_DIR} and retry."
    )