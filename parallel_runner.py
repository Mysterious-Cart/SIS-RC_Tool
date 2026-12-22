"""Parallel class scheduler for sis_bulk (2026-12-15 continuation #3).

Design constraints (all proven-traffic rules kept):
- ONE persistent authenticated context only (Edge locks its user-data dir);
  workers are EXTRA PAGES inside that context, never a second context.
- Playwright's sync API is single-threaded, so "parallel" is cooperative
  round-robin: every worker is a generator state machine and the scheduler
  advances one step per worker per round. Every wait pumps via
  page.wait_for_timeout - NEVER time.sleep - so all pages' events keep being
  dispatched while any worker waits.
- Per-page route handlers ('**/app/reports/report-card/pre-check*' and
  '.../generate*') replace the old context-wide ctx.route. Capture is done by
  PER-PAGE response listeners (non-blocking) instead of route.fetch()+fulfill:
  a blocking fetch would stall the whole single-threaded scheduler while the
  server generates, serializing the very work we want parallelized. The
  continue_() route keeps an explicit per-page interception boundary and the
  listener captures the identical bytes/status/uid.
- Per-class error isolation: one failing class is recorded + screenshotted and
  the queue keeps flowing to the other workers; dead pages never take another
  class. Labels that no live worker ever reached get a NOT_PROCESSED rec so
  bulk_result.json keeps one entry per target, in TARGET ORDER (schema
  unchanged, incl. the 'pdf' field added later by sis_bulk).
- SIS_PARALLEL=N picks workers (default 3); N=1 (or a single target) runs the
  exact same code path sequentially on the already-authenticated main page.
- 2026-12-16 parallel form-fix: the field set is VERIFIED, not fire-and-forget.
  ONE evaluate sets + READS BACK every field and snapshots #students BEFORE the
  classroom switch (stale baseline). Generate is gated on: all requested values
  landed AND roster populated AND roster FRESH (transitioned from the snapshot,
  or the page already showed this classroom). Bounded retries re-apply the full
  field set with triggers; unresolved classes fail loudly (FIELD_SET_FAILED /
  FAILED_STALE_ROSTER + screenshot) instead of silently generating empty or
  wrong-class output. See process_class for the full gate chain.
- 2026-12-17 loading feedback + student-list self-heal: run_classes takes an
  OPTIONAL stage hook stage(event, detail) ('fanout' / 'worker-ready' /
  'class-start') so the caller can show one in-place status line until work
  visibly starts. When #students stays EMPTY after the bounded retries and
  opts['known_rosters'] carries a roster fetched LIVE at selection time, the
  dropdown is refilled from it (form_tools.heal_students_from_list) and
  generation proceeds ONLY after the in-evaluate read-back confirms; heal
  attempted but unconfirmed -> loud FIELD_SET_FAILED_STUDENTS + screenshot.
  With no known roster every v1.1.2 verdict (incl. EMPTY_ROSTER_SKIP) is
  byte-identical; the stale-roster guard never heals.
- 2026-12-21 manual student fill (site autofill proven unpredictable): no
  autofill wait. Right after the scope re-apply #students is read ONCE; if it
  is already fresh (roster_is_fresh - same rule as the old wait) the live list
  is used, otherwise the dropdown is filled IMMEDIATELY from the roster
  fetched at selection time (form_tools.heal_students_from_list, read-back
  confirmed) and Generate proceeds. Only when NO fetched roster exists does
  the old bounded _wait_roster_fresh loop still run. An unconfirmed manual
  fill is terminal (HEAL_FAIL_STATUS), never an empty selection.
"""
from __future__ import annotations

import os
import re
import time
from collections import deque

import form_tools

# budgets (identical to the proven sequential runner)
ROSTER_POLL_MS = 400        # pump per roster poll (old loop: 500ms x90)
ROSTER_BUDGET_S = 45
GEN_BUDGET_S = 240          # server-side generation can be slow (v3 budget)
POPUP_TAB_SETTLE_S = 2.0    # wait before reading the report tab's DOM content
COOLDOWN_STEPS = 3          # ~1.5s pacing between classes on one worker
COOLDOWN_PUMP_MS = 500
WORKER_SETUP_BUDGET_S = 30  # extra pages: goto + wait for #formReportCard
FIELD_SET_ATTEMPTS = 3      # bounded retries: full field re-set (escalated with
                            # triggers) while verification/gating keeps failing
STALE_GRACE_POLLS = 8       # consecutive stable-but-identical-to-baseline polls
                            # before declaring the AJAX repopulate dead (~3.2s
                            # grace for slow servers; a merely slow AJAX just
                            # costs one extra retry attempt, never a bad card)
RETRY_PUMP_MS = 800         # event pump between failed attempts so site JS can
                            # finish hydrating before the next field re-set

DEFAULT_WORKERS = 3

# 2026-12-21 site-popup recovery: the SIS page can raise an error popup
# (JS alert/confirm or in-page modal) when #students is not filled - most
# visible during the parallel run, where one stalled class used to break the
# whole generate wait. Every dialog is logged + accepted; in-page popups
# detected during the Generate wait are dismissed and the class flow is retried
# from the field-set step up to POPUP_RETRIES extra times. Unrecoverable
# classes get SITE_POPUP_BLOCKED + screenshot; happy path stays byte-identical.
POPUP_RETRIES = 2
POPUP_TEXT_LIMIT = 400
DIALOG_TEXT_LIMIT = 200
SITE_POPUP_STATUS = "SITE_POPUP_BLOCKED"
SITE_POPUP_SELECTORS = (".swal2-popup", ".swal2-container", ".modal.show",
                        ".modal.in", ".bootbox.modal", ".jconfirm",
                        ".alert-danger", '[role="alert"]', ".toast-error")
_STUDENT_POPUP_HINTS = ("student", "roster", "សិស្ស", "select at least",
                        "please select")

# In-page popup detector JS: first VISIBLE selector hit with non-empty text.
# Visibility rule = el.offsetParent !== null plus an explicit fixed-position
# rect fallback (Bootstrap .modal is position:fixed, where offsetParent is
# null by spec even while visible). Never changes the page, never clicks.
SITE_POPUP_JS = """/*SIS-POPUP-V1*/ (sels) => {
    const visible = (el) => {
        if (!el) return false;
        if (el.offsetParent !== null) return true;
        try {
            const cs = window.getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return cs.position === 'fixed' && cs.display !== 'none'
                   && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
        } catch (e) { return false; }
    };
    for (const s of sels) {
        let els = [];
        try { els = Array.from(document.querySelectorAll(s)); } catch (e) { continue; }
        for (const el of els) {
            const t = ((el.innerText || el.textContent || '') + '').trim();
            if (!t) continue;
            if (!visible(el)) continue;
            return {selector: s, text: t.slice(0, 400)};
        }
    }
    return null;
}"""

# Best-effort dismiss of an in-page popup: click its confirm/close control.
DISMISS_POPUP_JS = """/*SIS-POPUPDISMISS-V1*/ () => {
    const sels = ['.swal2-confirm', '.modal.show .btn-primary',
                  '.modal.show .btn-close', 'button[data-bs-dismiss]'];
    for (const s of sels) {
        let el = null;
        try { el = document.querySelector(s); } catch (e) { continue; }
        if (!el) continue;
        try { el.click(); return s; } catch (e) {}
    }
    return null;
}"""


def format_dialog_entry(dtype, message, limit=DIALOG_TEXT_LIMIT):
    """'alert', 'msg...' -> 'alert: msg...' (whitespace collapsed, msg capped)."""
    kind = " ".join(str(dtype or "").split()) or "dialog"
    msg = " ".join(str(message or "").split())
    return f"{kind}: {msg[:limit]}"


def dialog_message(entry):
    """Message part of a cap['dialogs'] entry ('alert: msg' -> 'msg')."""
    s = str(entry or "")
    return s.split(": ", 1)[1] if ": " in s else s


def popup_looks_student_related(text):
    """Heuristic: does popup/dialog text read like the empty-#students error?

    Exact site wording is unknown (2026-12-21 report); this annotates the
    record/log only. Every popup takes the same retry + heal path regardless,
    so an unrecognised wording can never disable recovery.
    """
    t = " ".join(str(text or "").lower().split())
    return any(tok in t for tok in _STUDENT_POPUP_HINTS) if t else False


def read_site_popup(page):
    """First visible in-page error popup -> {'selector', 'text'} or None.

    Offline-testable via a fake page; never raises.
    """
    try:
        res = page.evaluate(SITE_POPUP_JS, list(SITE_POPUP_SELECTORS))
    except Exception:
        return None
    if not isinstance(res, dict):
        return None
    text = " ".join(str(res.get("text") or "").split())
    selector = str(res.get("selector") or "")
    if not text or not selector:
        return None
    return {"selector": selector, "text": text[:POPUP_TEXT_LIMIT]}


def dismiss_site_popup(page):
    """Best-effort click on the popup confirm/close control; never raises."""
    try:
        return page.evaluate(DISMISS_POPUP_JS)
    except Exception:
        return None


# Marker-tagged field-set evaluate (2026-12-16 form-fix). ONE round-trip:
# snapshot the pre-change state (#classroom value + #students rows = stale
# baseline for reused pages), set every field through the site's own jQuery
# (v3-proven calls, unchanged), then READ BACK every value. escalate=True also
# re-fires change events on #reportType/title so late-binding handlers still
# see the values on retry attempts.
FIELD_SET_JS = """/*SIS-FORMFIX-V2*/ (a) => {
    const [cid, term, title, rtype, escalate] = a;
    const $j = window.jQuery;
    if (!$j) return 'no jquery';
    const rowsOf = () => Array.from(document.querySelectorAll('#students option'))
        .map(e => [e.value || '', (e.textContent || '').trim()])
        .filter(r => r[0]);
    const before_classroom = $j('#classroom').length ? ($j('#classroom').val() || '') : '';
    const before_roster = rowsOf();
    $j('#classroom').val(cid).trigger('change');
    if (rtype && $j('#reportType').length) $j('#reportType').val(rtype);
    $j('#term').val(term).trigger('change');
    $j('#formReportCard input[name=title]').val(title);
    if (escalate && $j('#reportType').length) $j('#reportType').trigger('change');
    if (escalate) $j('#formReportCard input[name=title]').trigger('change');
    const v = s => $j(s).length ? $j(s).val() : null;
    return {before_classroom: String(before_classroom), before_roster: before_roster,
            classroom: v('#classroom'), term: v('#term'),
            title: v('#formReportCard input[name=title]'), rtype: v('#reportType')};}"""


def _field_mismatches(cid, opts, res):
    """Field-set read-back vs requested values -> ['field: want X got Y', ...].

    Pure + module-level so the offline harness can exercise it directly. An
    absent control reads back as '' (or None -> ''), which counts as a mismatch
    whenever a value was requested for it - e.g. an unknown classroom id or a
    missing #reportType can no longer pass silently the way v3 did.
    """
    want = [("classroom", str(cid)), ("term", str(opts.get("term"))),
            ("title", str(opts.get("title")))]
    if opts.get("rtype"):
        want.append(("rtype", str(opts["rtype"])))
    mm = []
    for k, w in want:
        g = res.get(k)
        gs = "" if g is None else str(g)
        if gs != w:
            mm.append(f"{k}: want {w!r} got {gs!r}")
    return mm


def roster_is_fresh(rows, baseline, cid):
    """2026-12-21 manual-fill policy: is the #students list ALREADY usable?

    Pure + module-level so the offline harness can exercise it directly. Uses
    the EXACT freshness rule of _wait_roster_fresh, just evaluated once with
    no waiting: non-empty AND (the page was already on this classroom before
    the switch, OR the baseline had no rows, OR the rows differ from the
    pre-switch snapshot). baseline = (before_classroom, before_roster) or None.
    """
    if not rows:
        return False
    base_classroom, base_rows = baseline if baseline else ("", ())
    if base_classroom == str(cid):
        return True                      # already on this classroom: exempt
    if not base_rows:
        return True                      # nothing to compare against
    return tuple(map(tuple, rows)) != tuple(map(tuple, base_rows))


def parse_parallel(spec, n_targets, log=None):
    """SIS_PARALLEL value -> worker count in [1, max(1, n_targets)]. Never raises."""
    s = str(spec or "").strip()
    n = DEFAULT_WORKERS
    if s:
        try:
            n = int(s)
        except ValueError:
            if log:
                log(f"!! SIS_PARALLEL={s!r} is not an integer - using default {DEFAULT_WORKERS}")
            n = DEFAULT_WORKERS
        if n < 1:
            if log:
                log(f"!! SIS_PARALLEL={n} < 1 - clamped to 1 (sequential fallback)")
            n = 1
    n = max(1, min(n, max(1, int(n_targets))))
    if log:
        extra = ""
        if n_targets and n < max(1, int(n_targets)):
            extra = f" [capped by {n_targets} target(s)]"
        log(f"parallel workers = {n}" + (" (sequential fallback)" if n == 1 else "") + extra)
    return n


def _fire_stage(stage, event, detail=""):
    """Best-effort stage-hook call ('fanout'/'worker-ready'/'class-start').
    A broken or absent hook must NEVER kill a run - the hook is pure console
    feedback (2026-12-17 loading status lines)."""
    if not stage:
        return
    try:
        stage(event, detail)
    except Exception:
        pass


def verdict_ok(ids_ok, names_ok, title_ok, secs, n_roster):
    """OK gate: ids_ok proves full roster coverage; detailed multi-page cards
    emit many page-break sections per student, so sections may exceed n_roster."""
    return ids_ok and names_ok is not False and title_ok and secs >= n_roster


class _Worker:
    """One page + its share of the class queue, driven as a generator."""

    def __init__(self, idx, page, queue, opts, log, say, on_done, stage=None, should_stop=None):
        self.idx = idx
        self.page = page
        self.queue = queue            # shared deque of (label, cid)
        self.opts = opts              # term/title/rtype/scope/html_dir/shot_dir
        self.log = log
        self.say = say
        self.on_done = on_done        # callback(label, rec) -> bar advance etc.
        self.stage = stage            # optional (event, detail) status hook
        self.should_stop = should_stop  # optional predicate -> True = stop taking classes
        self.results = {}             # label -> rec (scheduler re-orders at end)
        self.saved_paths = []
        self.dead = False
        self.cap = {"uid": None, "gen": None, "body": None, "n": 0,
                    "pre_resps": [], "gen_resps": [], "dialogs": []}
        self.popups = []
        self.popup_download = False   # popup raised a download -> fail this class
        try:
            page.on("popup", self._on_popup)
        except Exception:
            pass
        try:  # 2026-12-21 JS alert/confirm handler: record + accept (never raise)
            page.on("dialog", self._on_dialog)
        except Exception as e:
            self.log(f"!! worker {idx}: dialog listener install failed {e!r:.140}")
        try:  # PER-PAGE routes (old code used ctx.route - deliberately replaced)
            page.route("**/app/reports/report-card/pre-check*", self._on_route)
            page.route("**/app/reports/report-card/generate*", self._on_route)
        except Exception as e:
            self.log(f"!! worker {idx}: route install failed {e!r:.140}")
        try:  # non-blocking capture: response listeners fire during wait pumps
            page.on("response", self._on_response)
        except Exception as e:
            self.log(f"!! worker {idx}: response listener install failed {e!r:.140}")

    # -- routing (same capture semantics as the proven ctx.route handler, but
    # non-blocking: requests continue normally; listeners ONLY stash Response
    # objects and _drain_caps reads bodies from the worker's own poll loop -
    # never nested sync calls inside a callback) --------------------------------
    def _on_route(self, route):
        try:
            route.continue_()
        except Exception as e:
            self.log(f"  [w{self.idx}] route continue failed: {e!r:.120}")

    def _on_response(self, resp):
        try:
            url = resp.url or ""
            if "/pre-check" in url:
                self.cap["pre_resps"].append(resp)
            elif "/generate" in url:
                self.cap["gen_resps"].append(resp)
        except Exception as e:
            self.log(f"  [w{self.idx}] response filter error: {e!r:.120}")

    # -- popup-tab capture (report_card.js opens generate via a.target=_blank;
    # the generate response lands on the POPUP page, not the worker page) ----
    def _on_popup(self, pg):
        """Register a popup page and attach its own capture listeners.

        The listener only STASHES the Response object (no nested sync call
        inside the callback); _drain_caps reads the body from the wait loop.
        Never raises.
        """
        try:
            self.popups.append(pg)
            try:
                pg.on("response", self._on_popup_response)
            except Exception as e:
                self.log(f"  [w{self.idx}] !! popup response listener install failed: {e!r:.120}")
            try:
                pg.on("download", self._on_popup_download)
            except Exception as e:
                self.log(f"  [w{self.idx}] !! popup download listener install failed: {e!r:.120}")
        except Exception as e:
            try:
                self.log(f"  [w{self.idx}] !! popup handler error: {e!r:.120}")
            except Exception:
                pass

    def _on_popup_response(self, resp):
        try:
            url = resp.url or ""
            if "/app/reports/report-card/generate" not in url:
                return
            status = getattr(resp, "status", None)
            headers = getattr(resp, "headers", None) or {}
            ctype = str(headers.get("content-type", "") or "")
            if status != 200 or "text/html" not in ctype.lower():
                return
            self.cap["gen_resps"].append(resp)
        except Exception as e:
            self.log(f"  [w{self.idx}] popup response filter error: {e!r:.120}")

    def _on_popup_download(self, download):
        """A popup download cannot be consumed as HTML: log loudly + flag."""
        try:
            self.popup_download = True
            self.log(f"  [w{self.idx}] !! popup_download_detected: popup page "
                     f"triggered a download instead of rendering HTML")
        except Exception:
            pass

    def _on_dialog(self, dialog):
        """Record + accept a JS alert/confirm so it can never freeze a worker.

        Playwright's default auto-dismisses dialogs, which can silently kill a
        generate; accepting keeps the site's own flow moving (a confirm may
        gate the request). Every dialog is logged + kept in cap['dialogs'] for
        the recovery loop. Never raises.
        """
        dtype = "dialog"
        try:
            dtype = str(getattr(dialog, "type", "") or "dialog")
            msg = str(getattr(dialog, "message", "") or "")
            entry = format_dialog_entry(dtype, msg)
            self.cap.setdefault("dialogs", []).append(entry)
            self.log(f"  [w{self.idx}] !! SITE_DIALOG {entry}")
        except Exception:
            pass
        try:
            if dtype == "beforeunload":
                dialog.dismiss()
            else:
                dialog.accept()
        except Exception:
            pass

    def _drain_caps(self):
        """Consume stashed responses into cap['uid'] / cap['gen'] / cap['body']."""
        while self.cap["pre_resps"]:
            resp = self.cap["pre_resps"].pop(0)
            self.cap["n"] += 1
            try:
                body = resp.body()
                raw = body.decode("utf-8", "replace").strip()
                m = re.search(r"[0-9a-f]{13}", raw)
                self.cap["uid"] = m.group(0) if m else raw[:80]
                self.log(f"  [w{self.idx}] pre-check #{self.cap['n']}: "
                         f"HTTP {resp.status} uid={self.cap['uid']!r}")
            except Exception as e:
                self.log(f"  [w{self.idx}] !! pre-check body unreadable: {e!r:.140}")
        while self.cap["gen_resps"]:
            resp = self.cap["gen_resps"].pop(0)
            self.cap["n"] += 1
            try:
                body = resp.body()
                self.cap["gen"] = f"{resp.status} {len(body)}B {resp.headers.get('content-type', '')}"
                self.cap["body"] = body
                self.log(f"  [w{self.idx}] generate #{self.cap['n']}: {self.cap['gen']}")
            except Exception as e:
                self.log(f"  [w{self.idx}] !! generate body unreadable: {e!r:.140}")

    # -- setup (extra pages only; the main page is already on the form) ------
    def setup(self):
        """Generator: bring this worker's page to the report-card form. False if dead."""
        opts = self.opts
        self.page.goto(opts["report_card_url"], wait_until="domcontentloaded", timeout=120_000)
        deadline = time.monotonic() + WORKER_SETUP_BUDGET_S
        while time.monotonic() < deadline:
            try:
                if self.page.query_selector("#formReportCard"):
                    self.log(f"  [w{self.idx}] worker page ready (url={self.page.url})")
                    _fire_stage(self.stage, "worker-ready", str(self.idx))
                    return True
            except Exception:
                pass
            self.page.wait_for_timeout(1000)
            yield None
        self.log(f"!! worker {self.idx}: no #formReportCard within {WORKER_SETUP_BUDGET_S}s "
                 f"(url={self.page.url}) - worker marked dead")
        try:
            self.page.screenshot(path=os.path.join(opts["shot_dir"], f"bulk_worker{self.idx}_no_form.png"))
        except Exception:
            pass
        self.dead = True
        return False

    # -- per-class pipeline (proven sequential body + 2026-12-16 form-fix gates) --
    # Gate chain: ONE evaluate sets + READS BACK every field and snapshots
    # #classroom/#students BEFORE the switch; a read-back mismatch or a frozen
    # (stale) roster re-applies the FULL field set with escalated triggers,
    # bounded by FIELD_SET_ATTEMPTS; Generate is clicked only on a verified
    # state - otherwise loud failure + screenshot, never an empty or
    # wrong-class card. The baseline snapshot is taken on the FIRST attempt
    # only and reused across retries: after attempt 1 the select already shows
    # cid, so a per-attempt baseline would read "page already on this
    # classroom" and wrongly bless a frozen previous-class roster.
    def _fail_shot(self, label, prefix):
        try:
            self.page.screenshot(path=os.path.join(self.opts["shot_dir"],
                                                   f"{prefix}_{label}.png"))
        except Exception:
            pass

    def _popup_blocked(self, label, rec, popup_text, cause=None):
        """Terminal SITE_POPUP_BLOCKED verdict: record text + screenshot."""
        txt = str(popup_text or "")[:POPUP_TEXT_LIMIT]
        rec["status"] = SITE_POPUP_STATUS
        rec["popup"] = txt
        if cause:
            rec["popup_cause"] = cause
        self.log(f"  [w{self.idx}] !! {label}: {SITE_POPUP_STATUS} - site error popup "
                 f"blocked generation after {POPUP_RETRIES} popup retr"
                 f"{'y' if POPUP_RETRIES == 1 else 'ies'}"
                 f"{' (last failure: ' + str(cause) + ')' if cause else ''}: "
                 f"{txt[:200]!r}")
        self._fail_shot(label, "bulk_popup")

    def _wait_roster_fresh(self, label, baseline, cid):
        """Generator: poll #students until populated + stable + FRESH.

        Returns (kind, rows) with kind in {'fresh', 'stale', 'empty'}:
        - fresh: non-empty, identical across two consecutive polls, and NOT a
          frozen copy of the pre-switch baseline (a page that already showed
          this classroom is exempt - its repopulate can legitimately return
          identical rows).
        - stale: stable rows still equal the baseline snapshot after
          STALE_GRACE_POLLS consecutive polls -> the AJAX repopulate never
          fired (late handler binding / dropped response). Caller retries.
        - empty: ROSTER_BUDGET_S exhausted with nothing listed.
        """
        page = self.page
        log = self.log
        base_classroom, base_rows = baseline if baseline else ("", ())
        already_there = base_classroom == str(cid)
        deadline = time.monotonic() + ROSTER_BUDGET_S
        rows, last, stale_streak = [], None, 0
        while time.monotonic() < deadline:
            page.wait_for_timeout(ROSTER_POLL_MS)
            yield None
            try:
                rows = [o for o in page.eval_on_selector_all(
                    "#students option", "els => els.map(e => [e.value, e.textContent.trim()])") if o[0]]
            except Exception as e:
                log(f"  [w{self.idx}] !! roster read failed: {e!r:.140}")
                break
            if rows and rows == last:                      # stable across polls
                frozen = ((not already_there) and base_rows
                          and tuple(map(tuple, rows)) == base_rows)
                if frozen:
                    stale_streak += 1
                    if stale_streak >= STALE_GRACE_POLLS:
                        log(f"  [w{self.idx}] !! {label}: #students frozen at the pre-switch "
                            f"snapshot (classroom {base_classroom!r} -> {cid}) for "
                            f"{stale_streak} polls - AJAX repopulate never fired")
                        return "stale", rows
                    continue
                log(f"  [w{self.idx}] {label}: roster live + stable ({len(rows)} rows, "
                    f"{'already on classroom' if already_there else 'transitioned from baseline'})")
                return "fresh", rows
            stale_streak = 0
            last = rows
        if not rows:
            return "empty", rows
        log(f"  [w{self.idx}] !! {label}: roster never stabilised within {ROSTER_BUDGET_S}s - "
            f"using last read ({len(rows)} rows)")
        return "fresh", rows

    def process_class(self, label, cid, rec):
        opts = self.opts
        page = self.page
        log = self.log
        self.cap.update(uid=None, gen=None, body=None, n=0,
                        pre_resps=[], gen_resps=[], dialogs=[])
        self.popup_download = False
        log(f"=== [w{self.idx}] CLASS {label} (id {cid}) ===")
        _fire_stage(self.stage, "class-start", label)

        # ONE bounded retry loop covers both failure kinds: field read-back
        # mismatch and roster empty/stale. Every retry re-applies the FULL
        # field set, escalated with extra triggers so late-binding handlers
        # (and controls the site resets) still see the values.
        # 2026-12-21: the whole block runs inside a bounded site-popup retry -
        # a JS dialog or in-page error popup (e.g. #students not filled) marks
        # the attempt failed, dismisses it, and restarts from the field set up
        # to POPUP_RETRIES extra times; still blocked -> SITE_POPUP_BLOCKED.
        baseline = None        # (pre-switch classroom, pre-switch rows); attempt 1 only
        live_rows = []
        popup_text = None      # last site popup/dialog message seen for this class
        for popup_round in range(0, POPUP_RETRIES + 1):
            if popup_round:
                log(f"  [w{self.idx}] {label}: popup recovery retry "
                    f"{popup_round}/{POPUP_RETRIES} - re-applying field set (escalated)")
                self.cap.update(uid=None, gen=None, body=None, n=0,
                                pre_resps=[], gen_resps=[])
                page.wait_for_timeout(RETRY_PUMP_MS)
                yield None
            dialogs_at_start = len(self.cap.get("dialogs") or [])
            live_rows = []
            popup_round_text = None
            terminal = None     # (status, options, log_line, shot_prefix)

            for attempt in range(1, FIELD_SET_ATTEMPTS + 1):
                escalate = attempt > 1 or popup_round > 0
                # v3-proven jQuery calls unchanged; read-back happens in the SAME
                # evaluate, which also snapshots #students BEFORE the switch.
                res = page.evaluate(FIELD_SET_JS,
                                    [cid, opts["term"], opts["title"], opts["rtype"], escalate])
                yield None
                if len(self.cap.get("dialogs") or []) > dialogs_at_start:
                    popup_round_text = dialog_message(self.cap["dialogs"][-1])
                    log(f"  [w{self.idx}] !! {label}: SITE_POPUP during field set: "
                        f"{popup_round_text[:DIALOG_TEXT_LIMIT]}")
                    break
                if not isinstance(res, dict):
                    mm = [f"field-set evaluate returned {res!r} (expected read-back dict)"]
                    log(f"  [w{self.idx}] !! {label}: {mm[0]}")
                else:
                    if baseline is None:
                        baseline = (str(res.get("before_classroom") or ""),
                                    tuple(map(tuple, res.get("before_roster") or [])))
                    mm = _field_mismatches(cid, opts, res)
                    log(f"  [w{self.idx}] fields set (attempt {attempt}/{FIELD_SET_ATTEMPTS}"
                        f"{', escalated triggers' if escalate else ''}): "
                        f"classroom={res.get('classroom')!r} term={res.get('term')!r} "
                        f"title={res.get('title')!r} rtype={res.get('rtype')!r}"
                        + (f" | MISMATCH vs requested: {mm}" if mm else " | read-back OK"))
                if mm:
                    if attempt < FIELD_SET_ATTEMPTS:
                        log(f"  [w{self.idx}] re-applying full field set after {RETRY_PUMP_MS}ms pump")
                        page.wait_for_timeout(RETRY_PUMP_MS)
                        yield None
                        continue
                    terminal = ("FIELD_SET_FAILED", 0,
                                f"  [w{self.idx}] !! {label}: form fields never verified "
                                f"after {FIELD_SET_ATTEMPTS} attempts - NOT generating",
                                "bulk_fieldset")
                    break

                # assessment scope re-applied per class (idempotent): classroom-change
                # events can reset control state between classes.
                if opts.get("scope") is not None:
                    ares = form_tools.apply_assessment_scope(page, opts["scope"])
                    if ares.get("checked") or ares.get("unchecked") or ares.get("selected"):
                        log(f"  [w{self.idx}] scope re-applied after field set: "
                            f"{ {k: v for k, v in ares.items() if k in ('checked', 'unchecked', 'selected') and v} }")
                    elif ares.get("error"):
                        log(f"  [w{self.idx}] !! scope re-apply error: {ares['error']}")
                yield None
                if len(self.cap.get("dialogs") or []) > dialogs_at_start:
                    popup_round_text = dialog_message(self.cap["dialogs"][-1])
                    log(f"  [w{self.idx}] !! {label}: SITE_POPUP during scope re-apply: "
                        f"{popup_round_text[:DIALOG_TEXT_LIMIT]}")
                    break

                # 2026-12-21 manual-fill policy (site autofill is unpredictable):
                # NEVER wait here. Read #students ONCE, right now. Already fresh
                # -> use the live list. Not fresh (empty, or frozen at the
                # previous class's snapshot) -> fill the dropdown IMMEDIATELY from
                # the roster fetched LIVE at selection time (opts['known_rosters'])
                # and proceed only after the in-evaluate read-back confirms every
                # option. The old bounded autofill wait runs ONLY when there is
                # no fetched roster to fill with (step 5 fallback).
                known = opts.get("known_rosters") or {}
                heal_rows = [list(r) for r in (known.get(str(cid)) or known.get(label) or [])]
                rows_now = form_tools.read_student_rows(page)
                if roster_is_fresh(rows_now, baseline, cid):
                    kind, rows = "fresh", rows_now
                    log(f"  [w{self.idx}] {label}: #students already filled "
                        f"({len(rows)} rows) - using the live list")
                elif heal_rows:
                    log(f"  [w{self.idx}] !! {label}: STUDENT_LIST_NOT_AUTOLOADED - #students "
                        f"not filled after field set; filling manually from the roster "
                        f"fetched at selection time ({len(heal_rows)} students) - "
                        f"not waiting for autofill")
                    healed = form_tools.heal_students_from_list(
                        page, heal_rows, log=lambda m: log(f"  [w{self.idx}] {m}"))
                    yield None
                    if healed:
                        kind, rows = "fresh", heal_rows
                        rec["healed"] = True
                        log(f"  [w{self.idx}] {label}: manual fill CONFIRMED by read-back - "
                            f"generating with the fetched roster")
                    else:
                        kind, rows = "empty", []
                else:
                    kind, rows = yield from self._wait_roster_fresh(label, baseline, cid)
                if len(self.cap.get("dialogs") or []) > dialogs_at_start:
                    popup_round_text = dialog_message(self.cap["dialogs"][-1])
                    log(f"  [w{self.idx}] !! {label}: SITE_POPUP during roster wait: "
                        f"{popup_round_text[:DIALOG_TEXT_LIMIT]}")
                    break
                if kind == "fresh":
                    live_rows = rows
                    break
                log(f"  [w{self.idx}] !! {label}: roster {kind} after field-set attempt "
                    f"{attempt}/{FIELD_SET_ATTEMPTS}")
                if attempt < FIELD_SET_ATTEMPTS:
                    page.wait_for_timeout(RETRY_PUMP_MS)
                    yield None
                    continue
                if kind == "stale":
                    terminal = ("FAILED_STALE_ROSTER", len(rows),
                                f"  [w{self.idx}] !! {label}: #students never refreshed from the "
                                f"pre-switch snapshot - NOT generating (wrong-class risk)",
                                "bulk_stale")
                    break
                # kind == "empty" on the LAST attempt. 2026-12-21 manual-fill
                # policy: a fetched roster (if the caller supplied one) was
                # ALREADY tried above in this attempt - never heal twice. An
                # unconfirmed manual fill is terminal (loud
                # FIELD_SET_FAILED_STUDENTS + screenshot, never an empty
                # selection); with no fetched roster the v1.1.2
                # EMPTY_ROSTER_SKIP verdict stands unchanged.
                if heal_rows:
                    terminal = (form_tools.HEAL_FAIL_STATUS, 0,
                                f"  [w{self.idx}] !! {label}: FIELD_SET_FAILED_STUDENTS - "
                                f"manual fill from the fetched roster NOT confirmed - "
                                f"NOT generating (never an empty selection)",
                                "bulk_students")
                    break
                terminal = ("EMPTY_ROSTER_SKIP", 0,
                            f"  [w{self.idx}] !! no students listed for this class after "
                            f"{FIELD_SET_ATTEMPTS} attempts - NOT generating",
                            None)
                break

            if popup_round_text is not None:
                popup_text = popup_round_text
                rec["popup_text"] = popup_text
                if popup_looks_student_related(popup_text):
                    rec["popup_student_related"] = True
                log(f"  [w{self.idx}] !! {label}: site popup/dialog appeared - "
                    f"treating this attempt as failed")
                if popup_round < POPUP_RETRIES:
                    continue
                return self._popup_blocked(label, rec, popup_text, cause="popup")

            if terminal is not None:
                status, n_opts, msg, prefix = terminal
                if popup_text is not None:
                    if popup_round < POPUP_RETRIES:
                        continue
                    return self._popup_blocked(label, rec, popup_text, cause=status)
                rec["status"] = status
                rec["options"] = n_opts
                log(msg)
                if prefix:
                    self._fail_shot(label, prefix)
                return

            # 2026-12-21 popup recovery: after any popup, never click Generate
            # with an empty #students list - re-read the DOM and heal from the
            # roster fetched LIVE at selection time when possible.
            if popup_text is not None:
                rows_now = form_tools.read_student_rows(page)
                if not rows_now:
                    known = opts.get("known_rosters") or {}
                    heal_rows = [list(r) for r in (known.get(str(cid)) or known.get(label) or [])]
                    if heal_rows:
                        log(f"  [w{self.idx}] !! {label}: #students empty after popup - "
                            f"healing from the roster fetched at selection time "
                            f"({len(heal_rows)} students) before clicking Generate again")
                        healed = form_tools.heal_students_from_list(
                            page, heal_rows, log=lambda m: log(f"  [w{self.idx}] {m}"))
                        yield None
                        if healed:
                            live_rows = heal_rows
                            rec["healed"] = True
                            log(f"  [w{self.idx}] {label}: popup-recovery heal CONFIRMED by "
                                f"read-back - generating with the fetched roster")
                        else:
                            log(f"  [w{self.idx}] !! {label}: popup-recovery heal NOT confirmed")
                        rows_now = form_tools.read_student_rows(page)
                if not rows_now:
                    log(f"  [w{self.idx}] !! {label}: #students still empty after popup - "
                        f"NOT clicking Generate (never an empty selection)")
                    if popup_round < POPUP_RETRIES:
                        continue
                    return self._popup_blocked(label, rec, popup_text, cause="empty_students")
                if not live_rows:
                    live_rows = rows_now

            live_roster = dict(live_rows)
            live_names = {v: form_tools.strip_roster_name_prefix(t)
                          for v, t in live_roster.items() if t and not t.isdigit()}
            rec["options"] = len(live_roster)
            log(f"  [w{self.idx}] live roster: {len(live_roster)} students | name-text={len(live_names)} "
                f"| sample={list(live_roster.items())[:2]}")

            # 2026-12-21 baseline: a permanently visible alert-like element on
            # the SIS form page must never count as a NEW error popup. Snapshot
            # whatever is already showing before clicking Generate (and try to
            # dismiss it); the wait loop ignores a popup with this exact text.
            pre_popup = read_site_popup(page)
            pre_text = pre_popup.get("text") if pre_popup else None
            if pre_popup:
                log(f"  [w{self.idx}] (pre-existing popup before Generate: "
                    f"{pre_text[:POPUP_TEXT_LIMIT]})")
                try:
                    dismiss_site_popup(page)
                except Exception:
                    pass

            page.evaluate("() => document.getElementById('btnGenerageReportCard').click()")
            log(f"  [w{self.idx}] clicked Generate (evaluate)")
            deadline = time.monotonic() + GEN_BUDGET_S
            gen_popup = None
            gen_tab_seen = {}
            while time.monotonic() < deadline:
                self._drain_caps()           # read stashed response bodies HERE,
                # 2026-12-21: a site error popup/dialog during the wait marks
                # this attempt failed; dismiss in-page popups and recover.
                popup = read_site_popup(page)
                if popup and pre_text is not None and popup.get("text") == pre_text:
                    popup = None         # same pre-click alert, not a NEW popup
                new_dialogs = (self.cap.get("dialogs") or [])[dialogs_at_start:]
                if popup or new_dialogs:
                    gen_popup = popup["text"] if popup else dialog_message(new_dialogs[-1])
                    log(f"  [w{self.idx}] !! SITE_POPUP during generate: "
                        f"{gen_popup[:POPUP_TEXT_LIMIT]}")
                    if popup:
                        try:
                            dismiss_site_popup(page)
                        except Exception:
                            pass
                    break
                if self.popup_download:      # popup triggered a download: fail fast
                    break
                if self.cap["gen"]:          # never nested inside a callback
                    break
                # 2026-12-21 popup-tab DOM capture: the generate document opens
                # in a new tab whose navigation races the popup event (response
                # already fired), so read the report HTML from the live tab's
                # DOM once it has settled. content() runs HERE in the pump loop,
                # never in an event callback; a failed/empty read retries next
                # tick until the budget expires.
                # 2026-12-22 cross-class contamination fix: bind the scan to
                # THIS class's pre-check uid (self.cap['uid']). With multiple
                # workers sharing one browser context, a generate tab from an
                # earlier class or another worker must never be read; if the
                # uid is not captured yet, skip the tab scan this tick (the
                # response-listener and download fail-fast paths are untouched).
                uid_now = str(self.cap.get("uid") or "")
                if uid_now:
                    tab_pages = list(self.popups)
                    try:
                        tab_pages.extend(self.page.context.pages)
                    except Exception:
                        pass
                    seen_tabs = set()
                    for pg in tab_pages:
                        if id(pg) in seen_tabs:
                            continue
                        seen_tabs.add(id(pg))
                        pg_url = str(getattr(pg, "url", "") or "")
                        if "/app/reports/report-card/generate" not in pg_url:
                            continue
                        if uid_now not in pg_url:
                            continue      # not THIS class's tab (shared context)
                        try:
                            if pg.is_closed():
                                continue
                        except Exception:
                            pass
                        now = time.monotonic()
                        if id(pg) not in gen_tab_seen:
                            gen_tab_seen[id(pg)] = now
                            continue
                        if now - gen_tab_seen[id(pg)] < POPUP_TAB_SETTLE_S:
                            continue
                        try:
                            html = pg.content()
                        except Exception as e:
                            log(f"  [w{self.idx}] popup generate tab content failed: {e!r:.120}")
                            continue
                        if not html:
                            continue
                        body = html.encode("utf-8")
                        self.cap["n"] += 1
                        self.cap["gen"] = f"popup-tab {len(html)} chars text/html"
                        self.cap["body"] = body
                        log(f"  [w{self.idx}] generate via popup tab: {len(html):,} chars text/html")
                        try:
                            pg.close()
                        except Exception as e:
                            log(f"  [w{self.idx}] popup generate tab close failed: {e!r:.120}")
                        break
                    if self.cap["gen"]:
                        break
                page.wait_for_timeout(400)   # MUST pump events so listeners fire
                yield None
            self._drain_caps()               # final drain (response may land late)
            for pg in self.popups:
                try:
                    pg.close()
                except Exception:
                    pass
            self.popups.clear()

            if self.popup_download:
                rec["status"] = "POPUP_DOWNLOAD_DETECTED"
                log(f"  [w{self.idx}] !! {label}: POPUP_DOWNLOAD_DETECTED - "
                    f"popup page triggered a download instead of HTML; "
                    f"failing this class (no generate HTML response)")
                self._fail_shot(label, "bulk_popup_download")
                return

            if gen_popup is not None:
                popup_text = gen_popup
                rec["popup_text"] = popup_text
                if popup_looks_student_related(popup_text):
                    rec["popup_student_related"] = True
                if popup_round < POPUP_RETRIES:
                    continue
                return self._popup_blocked(label, rec, popup_text, cause="generate_popup")

            if not self.cap["body"]:
                if popup_text is not None:
                    if popup_round < POPUP_RETRIES:
                        continue
                    return self._popup_blocked(label, rec, popup_text,
                                               cause="no_generate_response")
                rec["status"] = "NO_GENERATE_RESPONSE"
                log(f"  [w{self.idx}] !! no generate response within {GEN_BUDGET_S}s")
                try:
                    page.screenshot(path=os.path.join(opts["shot_dir"], f"bulk_nogen_{label}.png"))
                except Exception:
                    pass
                return

            # 2026-12-16 naming: '<class code>_<Term N>.html' (space kept), e.g.
            # '7A_Term 1.html'. Sanitisation lives in form_tools.class_file_stem so
            # verify_pdfs / html_to_pdf pair the same stem everywhere.
            fn = form_tools.class_file_stem(label, opts["term"]) + ".html"
            path = os.path.join(opts["html_dir"], fn)
            with open(path, "wb") as f:
                f.write(self.cap["body"])
            self.saved_paths.append(path)
            secs, ids_ok, names_ok, title_ok = form_tools.verify_file(
                path, set(live_roster), live_names, opts["title"])
            rec.update(file=fn, bytes=len(self.cap["body"]), uid=self.cap["uid"], sections=secs,
                       ids_ok=ids_ok, names_ok=names_ok, title_ok=title_ok,
                       status="OK" if verdict_ok(ids_ok, names_ok, title_ok,
                                                 secs, len(live_roster)) else "CHECK")
            log(f"  [w{self.idx}] saved {fn} ({len(self.cap['body']):,}B) sections={secs}/{len(live_roster)} "
                f"ids_ok={ids_ok} names_ok={names_ok} title_ok={title_ok} -> {rec['status']}")
            return

    # -- driver ---------------------------------------------------------------
    def run(self):
        """Single chained generator: setup (extra pages) THEN drive the queue."""
        if self.idx != 0:
            ok = yield from self.setup()
            if not ok:
                return
        yield from self.drive()

    def drive(self):
        """Generator: pull classes from the shared queue until empty or dead."""
        while not self.dead:          # a page that died stops taking new classes
            if self.should_stop is not None:
                try:
                    if self.should_stop():
                        self.dead = True
                        break
                except Exception:
                    pass          # a broken predicate must never kill the run
            try:
                label, cid = self.queue.popleft()
            except IndexError:
                break
            rec = {"cid": cid, "label": label}
            try:
                yield from self.process_class(label, cid, rec)
            except Exception as e:
                rec["status"] = f"ERROR: {repr(e)[:140]}"
                self.log(f"  [w{self.idx}] !! class {label} error: {e!r:.200}")
                try:
                    self.page.screenshot(path=os.path.join(self.opts["shot_dir"], f"bulk_err_{label}.png"))
                except Exception:
                    pass
            finally:
                self.results[label] = rec
                if self.on_done:
                    try:
                        self.on_done(label, rec)
                    except Exception:
                        pass
            for _ in range(COOLDOWN_STEPS):   # pacing pump (old loop waited 2s)
                try:
                    self.page.wait_for_timeout(COOLDOWN_PUMP_MS)
                except Exception:
                    self.dead = True
                    break
                yield None


def run_classes(ctx, main_page, targets, opts, log, say=None, on_done=None, stage=None,
                should_stop=None):
    """Process all target classes across N pages of the ONE context.

    Returns (results_in_target_order, saved_paths). opts keys: term, title,
    rtype, scope, html_dir, shot_dir, report_card_url, workers; optional
    known_rosters = {cid_or_label: [[sid, name], ...]} enables the gated
    student-list self-heal. stage = optional hook(event, detail) fed
    'fanout'/'worker-ready'/'class-start' for the caller's loading-status
    line (pure feedback; absent hook = byte-identical v1.1.2 behavior).
    should_stop = optional predicate; when True no NEW class is started (the
    class in flight finishes; remaining targets become NOT_PROCESSED).
    """
    say = say or (lambda *a: None)
    n_workers = max(1, min(int(opts.get("workers", DEFAULT_WORKERS)), len(targets) or 1))
    queue = deque(targets)

    workers = [_Worker(0, main_page, queue, opts, log, say, on_done, stage=stage,
                       should_stop=should_stop)]
    pages = [main_page]
    for i in range(1, n_workers):
        try:
            p = ctx.new_page()
        except Exception as e:
            log(f"!! could not open worker page {i} ({e!r:.120}) - continuing with {len(pages)}")
            break
        pages.append(p)
        workers.append(_Worker(i, p, queue, opts, log, say, on_done, stage=stage,
                               should_stop=should_stop))

    gens = [w.run() for w in workers]   # setup (extra pages) -> drive shared queue
    log(f"fan-out: {len(workers)} worker page(s), {len(targets)} class target(s)")
    _fire_stage(stage, "fanout", f"{len(workers)} page(s) / {len(targets)} class(es)")

    alive = gens
    while alive:
        nxt = []
        for g in alive:
            try:
                next(g)
                nxt.append(g)
            except StopIteration:
                continue
        alive = nxt

    results = {}
    for w in workers:
        results.update(w.results)
    ordered = {}
    for label, cid in targets:                       # deterministic TARGET order
        if label in results:
            ordered[label] = results.pop(label)
    for label, rec in results.items():               # stragglers (dup labels etc.)
        ordered.setdefault(label, rec)
    for label, cid in targets:                       # never-reached -> explicit rec
        if label not in ordered:
            ordered[label] = {"cid": cid, "label": label, "status": "NOT_PROCESSED"}
            log(f"!! [{label}] NOT_PROCESSED (no live worker reached it)")

    saved = []
    for w in workers:
        saved.extend(w.saved_paths)
    seen, out = set(), []
    for p in saved:
        if p not in seen:
            seen.add(p)
            out.append(p)
    for w in workers:                                # close extra pages, keep main
        if w.idx != 0:
            try:
                w.page.close()
            except Exception:
                pass
    return ordered, out
