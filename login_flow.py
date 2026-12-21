"""Manual sign-in flow for sis_bulk (credential-free design, 2026-12-16).

The tool NEVER reads, asks for or types SIS credentials. It opens the browser,
the human signs in by hand in that window, and this module detects
authentication by CONTENT markers (#formReportProblem / #formReportCard) or
the '/app/' URL - then the pipeline continues automatically.

Flow:
- reach_form() warms via the site root (the cold '/' -> '/app/home' redirect can
  take 20-50 s). If an authenticated shell is already present (saved-profile
  cookies of a returning user) it logs 'session valid (saved profile)' and the
  pipeline continues with ZERO interaction.
- Otherwise ONE instruction is printed and wait_for_manual_signin() polls every
  ~2 s for up to 5 minutes. Any captcha the site shows is handled by the human
  inside the window; the tool no longer inspects or cares about it.
- On timeout: masked page dump + bulk_login_fail.png screenshot, one failure
  message telling the user to re-run and sign in within the window, False.

Diagnostics kept from the previous sign-in module: dump_login_context (masked
frame/form/input inventory - shows WHAT rendered when sign-in stalls; it logs
only value LENGTHS, never values) and _debug_shot (timestamped screenshots).

All waits pump via page.wait_for_timeout (never time.sleep). Nothing here
imports sis_bulk; callers pass their own log()/say() channels.
"""
from __future__ import annotations

import datetime
import os
import time

import config

AUTH_CONTENT_SELS = ("#formReportProblem", "#formReportCard")

MANUAL_TIMEOUT_S = 300     # human sign-in window: 5 minutes
POLL_MS = 2000             # poll cadence while waiting for the human


def _shot_dir(shot_dir) -> str:
    d = os.path.join(shot_dir or ".", "screenshots")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


# --- diagnostics (masked inventory; the code never sees credential values) ---

_INPUT_DUMP_JS = """() => {
    const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    const out = {forms: [], inputs: [], buttons: []};
    document.querySelectorAll('form').forEach(f => out.forms.push({
        action: f.getAttribute('action') || '', method: (f.method || '').toLowerCase(),
        id: f.id || '', name: f.getAttribute('name') || ''}));
    document.querySelectorAll('input, select, textarea, button').forEach(el => {
        const t = (el.tagName || '').toLowerCase();
        if (t === 'button' || el.type === 'submit') {
            out.buttons.push({id: el.id || '', name: el.name || '', type: el.type || '',
                              visible: vis(el),
                              text: String(el.value || el.textContent || '').trim().slice(0, 40)});
        } else {
            out.inputs.push({tag: t, type: el.type || '', name: el.name || '', id: el.id || '',
                             visible: vis(el), placeholder: el.placeholder || '',
                             value_len: String(el.value || '').length});
        }
    });
    return out;
}"""


def dump_login_context(page, log, phase):
    """Masked inventory of every frame's forms/inputs/buttons at a decision point."""
    try:
        frames = list(page.frames)
    except Exception as e:
        log(f"login diag [{phase}]: frame list failed {e!r:.120}")
        return
    log(f"login diag [{phase}]: {len(frames)} frame(s)")
    for fr in frames:
        try:
            url = str(fr.url)[:90]
        except Exception:
            url = "?"
        try:
            info = fr.evaluate(_INPUT_DUMP_JS) or {}
        except Exception as e:
            log(f"  frame {url}: dump failed {e!r:.100}")
            continue
        log(f"  frame url={url}")
        for f in info.get("forms", []):
            log(f"    form action={f['action']!r} method={f['method']} id={f['id']!r} name={f['name']!r}")
        if any("/auth/login" in (f.get("action") or "") for f in info.get("forms", [])):
            log("    -> /auth/login form action present (expected endpoint)")
        for i in info.get("inputs", []):
            log(f"    input {i['tag']} type={i['type']!r} name={i['name']!r} id={i['id']!r} "
                f"visible={i['visible']} placeholder={i['placeholder']!r} value_len={i['value_len']}")
        for b in info.get("buttons", []):
            log(f"    button id={b['id']!r} name={b['name']!r} type={b['type']!r} "
                f"visible={b['visible']} text={b['text']!r}")


def _debug_shot(page, shot_dir, log, reason):
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(_shot_dir(shot_dir), f"login_debug_{ts}.png")
    try:
        page.screenshot(path=path)
        log(f"login diag: screenshot saved -> {path} ({reason})")
    except Exception as e:
        log(f"!! login diag screenshot failed ({reason}): {e!r:.100}")


# --- auth polling --------------------------------------------------------------

def _authed_content(page):
    """Auth detection by CONTENT, never URL alone."""
    try:
        return any(page.query_selector(s) for s in AUTH_CONTENT_SELS)
    except Exception:
        return False


def _is_authed(page):
    """Content markers OR the /app/ URL marker (never raises)."""
    try:
        return _authed_content(page) or "/app/" in page.url
    except Exception:
        return False


def _stopped(should_stop):
    """Optional predicate check; a broken predicate must never break the poll."""
    if should_stop is None:
        return False
    try:
        return bool(should_stop())
    except Exception:
        return False


def _poll_authed(page, seconds, why, log, should_stop=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _stopped(should_stop):
            return False
        if _is_authed(page):
            log(f"authenticated via {why} -> url={page.url}")
            return True
        page.wait_for_timeout(POLL_MS)
    return False


# --- main flows ------------------------------------------------------------------

def wait_for_manual_signin(page, log, say, shot_dir=None, timeout_s=MANUAL_TIMEOUT_S,
                           should_stop=None):
    """Wait for the HUMAN to sign in inside the opened window. Credential-free.

    Returns True as soon as an authenticated shell is detected (content
    markers or '/app/' URL). On timeout: masked dump + bulk_login_fail.png
    screenshot, one retry message, False.
    """
    if _stopped(should_stop):
        return False
    if _is_authed(page):
        log("session valid (saved profile) - no sign-in needed")
        return True

    dump_login_context(page, log, "awaiting-manual-signin")
    say("\n  >> Please sign in manually in the opened Edge window.")
    say(f"     Waiting up to {timeout_s // 60} minutes for you to finish ...")
    log(f">> manual sign-in: polling every {POLL_MS} ms (up to {timeout_s}s)")

    if _poll_authed(page, timeout_s, "manual sign-in", log, should_stop=should_stop):
        return True
    if _stopped(should_stop):
        return False

    log(f"SIGN-IN TIMEOUT: no authenticated shell after {timeout_s}s (url={page.url})")
    try:
        path = os.path.join(shot_dir or ".", "bulk_login_fail.png")
        page.screenshot(path=path)
        log(f"sign-in timeout screenshot saved -> {path}")
    except Exception as e:
        log(f"!! sign-in timeout screenshot failed: {e!r:.100}")
    dump_login_context(page, log, "manual-signin-timeout")
    say("\n  >> Sign-in was not detected in time. Please re-run the tool and")
    say("     complete the sign-in in the window as soon as it opens.")
    return False


def reach_form(page, log, say, shot_dir=None, tag="", should_stop=None):
    """Warm session via root, manual sign-in if needed, then wait for #formReportCard."""
    for cycle in (1, 2):
        if _stopped(should_stop):
            return False
        page.goto(config.LOGIN_PAGE_URL, wait_until="domcontentloaded", timeout=120_000)
        authed = False
        for _ in range(25):  # up to ~50s: root -> /app/home redirect is slow when cold
            if _stopped(should_stop):
                return False
            page.wait_for_timeout(2000)
            if _is_authed(page):  # CONTENT markers, not URL alone
                authed = True
                break
        log(f"{tag}cycle {cycle}: root settle authed={authed} url={page.url}")
        if not authed and not wait_for_manual_signin(page, log, say, shot_dir,
                                                     should_stop=should_stop):
            if _stopped(should_stop):
                return False
            continue
        page.goto(config.REPORT_CARD_URL, wait_until="domcontentloaded", timeout=120_000)
        for _ in range(15):  # up to ~30s for the form content
            if _stopped(should_stop):
                return False
            page.wait_for_timeout(2000)
            if page.query_selector("#formReportCard"):
                log(f"{tag}report-card form ready (url={page.url})")
                return True
        log(f"{tag}cycle {cycle}: no #formReportCard (url={page.url})")
        try:
            page.screenshot(path=os.path.join(shot_dir or ".", f"bulk_no_form{tag}.png"))
        except Exception:
            pass
    return False
