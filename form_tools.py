"""Shared form/verification helpers extracted from sis_bulk.py (2026-12-15).

Everything here is either pure or DOM-driven and used by BOTH the interactive
runner and the parallel class scheduler (parallel_runner.py), so it lives in
its own module to keep each file small and import graphs acyclic:

- assessment-scope parsing/application (SIS_ASSESSMENT_SCOPE presets, custom names)
- live #reportType option capture + case-insensitive resolution
- report HTML section cleaning + verification against the LIVE roster
- output naming (combined class file stems) + the shared student-header regex

No console output happens here - callers pass their own log()/note() when a
module needs to report (the runner splits file-detail from console-bars).
"""
from __future__ import annotations

import re
import time

# form fields that are NOT assessment controls (never toggled by the scope logic)
_SKIP_CTRL_IDS = ("classroom", "reportType", "term", "title", "students")
# 'students' added 2026-12-21: the roster multi-select is NOT an assessment control.
# When a scope spec was given, apply_assessment_scope toggled EVERY student option off
# (roster names never match 'summative'/'formative'), so Generate died site-side with
# 'Please fill all required fields' for every class (2026-12-21 live run diagnosis).

SCOPE_PRESETS = {"sf": ["summative", "formative"],
                 "sfa": ["summative", "formative", "attendance"]}


def parse_scope_spec(spec):
    """Scope spec -> None (keep site defaults) | 'all' | [names...]. Raises ValueError."""
    s = (spec or "").strip().lower()
    if not s:
        return None
    if s in ("1", "all"):
        return "all"
    if s in SCOPE_PRESETS:
        return list(SCOPE_PRESETS[s])
    if s == "2":
        return list(SCOPE_PRESETS["sf"])
    if s == "3":
        return list(SCOPE_PRESETS["sfa"])
    if s.startswith("custom:"):
        names = [n.strip() for n in s.split(":", 1)[1].split(",") if n.strip()]
        if not names:
            raise ValueError("'custom:' needs at least one comma-separated name")
        return names
    if s in ("4", "other"):
        raise ValueError("choice 'other' needs names - use custom:<names>")
    raise ValueError(f"unknown scope '{spec}' (want all|sf|sfa|custom:<names>)")


def _term_slug(t):
    return {"21": "term1", "22": "term2"}.get(t, f"term{t}")


def _term_label(t):
    """Display label for a term code: '21' -> 'Term 1', '22' -> 'Term 2'.
    Unknown raw codes fall back to 'Term <code>' (same shape as _term_slug)."""
    return {"21": "Term 1", "22": "Term 2"}.get(str(t), f"Term {t}")


def class_file_stem(label, term):
    """Canonical combined-file stem for one class (2026-12-16 naming):
    '<class code>_<term label>' with the label's space kept - e.g.
    '7A' + term 21 -> '7A_Term 1' (file '7A_Term 1.html', pdf '7A_Term 1.pdf').
    Class-code part keeps the proven filesystem sanitisation."""
    safe = re.sub(r"[^\w.-]+", "_", str(label))
    return f"{safe}_{_term_label(term)}"


# Globs that find generated combined-card HTML in downloads/html: the current
# '<class>_<Term N>' naming plus the legacy 'report_cards_*' prefix (older runs
# left those behind; verify/CLI must keep pairing them). On Windows globbing is
# case-insensitive, so '*Term*.html' also matches legacy lowercase '_term1'.
CARD_HTML_PATTERNS = ("report_cards_*.html", "*Term*.html")


# Per-student card header inside the combined HTML - single source of truth.
# verify_file() counts/compares sections with it and split_cards.py detects the
# per-student boundaries with the very same regex (tag-stripped section text).
STUDENT_HEADER_RE = re.compile(
    r"Student name (.+?) #(\d+) Grade (\S+?) Title (.+?) Report ID")


def clean(chunk):
    t = re.sub(r"<style[\s\S]*?</style>|<script[\s\S]*?</script>", " ", chunk)
    t = re.sub(r"<[^>]+>", " ", t)
    return " ".join(t.split())


def strip_roster_name_prefix(t):
    """Strip a leading '[<sid>] ' dropdown-label prefix from a roster name text.

    read_student_rows returns the full option label (e.g. '[102234] Athireach Pen')
    while card headers carry only the name; verification compares clean names.
    Live roster rows stay raw for selection/menu consumers."""
    if not t:
        return t
    return re.sub(r"^\[\d+\]\s*", "", str(t))


def verify_file(path, live_ids, live_names, title):
    """Verify a saved card against the LIVE roster captured from the site.

    Returns (sections, ids_ok, names_ok, title_ok); names_ok is None when the
    site's #students options carry no usable name text to compare against.
    """
    html = open(path, encoding="utf-8", errors="replace").read()
    sections = [clean(p) for p in re.split(r"page-break", html)[:-1]]
    doc_ids, names_ok, title_ok = set(), None, True
    n_hdr = 0
    for s in sections:
        m = STUDENT_HEADER_RE.search(s)
        if not m:
            # DETAILED cards span many pages per student: only the first page
            # carries STUDENT_HEADER_RE, the rest are continuation fragments.
            continue
        n_hdr += 1
        doc_ids.add(m.group(2))
        if m.group(4).strip() != title:
            title_ok = False
        if live_names:
            rn = live_names.get(m.group(2))
            # CASE-FIX 2026-12-15: compare case-insensitively on BOTH sides.
            # The proven code lowercased only the card side, so any roster name
            # with uppercase ("Sok Dara") could never match -> names_ok=False
            # for every class (frozen 20:32 run: 24/24 CHECK despite matching
            # ids/titles/sections). Real content mismatches still fail.
            if rn is None or " ".join(m.group(1).lower().split()) != " ".join(rn.lower().split()):
                names_ok = False
            elif names_ok is None:
                names_ok = True
    if live_names and n_hdr < len(live_ids):
        # A roster student has no header anywhere in the saved card.
        names_ok = False
    ids_ok = doc_ids == set(live_ids)
    return len(sections), ids_ok, names_ok, title_ok


# --- report card type (B): live-form driven choices -------------------------
def fetch_report_types(page):
    """[(label, value)] from the LIVE #reportType select; [] when the select is absent."""
    try:
        opts = page.eval_on_selector_all(
            "#reportType option",
            "els => els.map(e => [e.textContent.trim(), e.value])")
    except Exception:
        return []
    return [(t or v, v) for t, v in opts if (t or v)]


def resolve_report_type(spec, live):
    """Match a choice against live options case-insensitively by LABEL (exact first,
    then substring either way), falling back to the raw option value. -> (label, value)|None."""
    s = (spec or "").strip().lower()
    if not s or not live:
        return None
    for lab, val in live:
        if lab.strip().lower() == s:
            return lab, val
    for lab, val in live:
        ll = lab.strip().lower()
        if ll and (s in ll or ll in s):
            return lab, val
    for lab, val in live:
        if (val or "").strip().lower() == s:
            return lab, val
    return None


# --- assessment scope (C): discovery + application --------------------------
def discover_assessment_controls(page, log=None):
    """Runtime dump of assessment-type controls inside #formReportCard: every checkbox,
    radio and select (minus known non-assessment fields) with label/name/value/state."""
    js = """(skip) => {
        const form = document.querySelector('#formReportCard');
        if (!form) return null;
        const skipSet = new Set(skip);
        const labelOf = (el) => {
            if (el.id) { try { const l = form.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return l.textContent.trim(); } catch (e) {} }
            let p = el.closest && el.closest('label'); if (p) return p.textContent.trim();
            let sib = el.nextElementSibling;
            if (sib && sib.textContent && sib.textContent.trim()) return sib.textContent.trim().slice(0, 60);
            return '';
        };
        const vis = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
        const out = [];
        form.querySelectorAll('input[type=checkbox], input[type=radio]').forEach(el => {
            if (skipSet.has(el.name) || skipSet.has(el.id)) return;
            out.push({kind: el.type, name: el.name || '', value: el.value || '',
                      label: labelOf(el), checked: !!el.checked, visible: vis(el)});
        });
        form.querySelectorAll('select').forEach(el => {
            if (skipSet.has(el.id) || skipSet.has(el.name)) return;
            out.push({kind: 'select', name: el.id || el.name || '', value: el.value || '',
                      label: labelOf(el), multiple: !!(el.multiple || el.size > 1), visible: vis(el),
                      options: Array.from(el.options).map(o => ({value: o.value, label: o.textContent.trim(), selected: !!o.selected}))});
        });
        return out;
    }"""
    try:
        return page.evaluate(js, list(_SKIP_CTRL_IDS)) or []
    except Exception as e:
        if log:
            log("!! assessment-control discovery failed:", repr(e)[:160])
        return []


def dump_form_controls(page):
    """Diagnostic inventory of EVERY control inside #formReportCard - logged when the
    assessment discovery comes up empty, so the output shows what the form really has."""
    js = """() => {
        const form = document.querySelector('#formReportCard');
        if (!form) return ['no #formReportCard in DOM'];
        return Array.from(form.querySelectorAll('input, select, textarea')).map(el =>
            el.tagName.toLowerCase() + ' type=' + (el.type || '') + ' name=' + (el.name || '') + ' id=' + (el.id || ''));
    }"""
    try:
        return page.evaluate(js) or []
    except Exception:
        return []


def _ctrl_hay(c):
    """Searchable text of a discovered control: label + name + value (+ option labels)."""
    parts = [str(c.get("label") or ""), str(c.get("name") or ""), str(c.get("value") or "")]
    for o in c.get("options") or []:
        parts += [str(o.get("label") or ""), str(o.get("value") or "")]
    return " ".join(parts).lower()


def unmatched_names(names, controls):
    """[n for n in names if no discovered control's label/name/value contains n]."""
    return [n for n in names if not any(str(n).lower() in _ctrl_hay(c) for c in controls)]


def apply_assessment_scope(page, scope):
    """Best-effort toggle of assessment controls per scope ('all' or [names]).

    Checkboxes are clicked (fires the site's own handlers) to exactly the wanted set;
    radio groups take the first wanted option; multi-selects get matching options.
    Single selects and known non-assessment fields are left alone. Never raises.
    """
    js = """(a) => {
        const [scope, skip] = a;
        const form = document.querySelector('#formReportCard');
        if (!form) return {error: 'no #formReportCard in DOM'};
        const skipSet = new Set(skip);
        const wanted = scope === 'all' ? null : scope.map(s => String(s).toLowerCase());
        const labelOf = (el) => {
            if (el.id) { try { const l = form.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return l.textContent.trim(); } catch (e) {} }
            let p = el.closest && el.closest('label'); if (p) return p.textContent.trim();
            let sib = el.nextElementSibling;
            if (sib && sib.textContent && sib.textContent.trim()) return sib.textContent.trim().slice(0, 60);
            return '';
        };
        const hay = (el) => ((labelOf(el) || '') + ' ' + (el.name || '') + ' ' + (el.value || '')).toLowerCase();
        const nameHits = {};
        if (wanted) wanted.forEach(w => { nameHits[w] = false; });
        const note = (t) => { if (wanted) wanted.forEach(w => { if (t.includes(w)) nameHits[w] = true; }); };
        const out = {checked: [], unchecked: [], selected: [], kept: []};
        form.querySelectorAll('input[type=checkbox]').forEach(el => {
            if (skipSet.has(el.name) || skipSet.has(el.id)) return;
            const t = hay(el); note(t);
            const lab = labelOf(el) || el.name || el.value || '(unnamed checkbox)';
            const want = wanted ? wanted.some(w => t.includes(w)) : true;
            if (el.checked === want) { out.kept.push(lab); return; }
            try { el.click(); } catch (e) { el.checked = want; }
            (want ? out.checked : out.unchecked).push(lab);
        });
        const groups = {};
        form.querySelectorAll('input[type=radio]').forEach(el => {
            if (skipSet.has(el.name)) return;
            note(hay(el));
            (groups[el.name] = groups[el.name] || []).push(el);
        });
        Object.keys(groups).forEach(g => {
            const els = groups[g];
            if (!wanted) { out.kept.push('radio group ' + g + ' (site default kept)'); return; }
            const hit = els.find(el => wanted.some(w => hay(el).includes(w)));
            if (hit && !hit.checked) {
                try { hit.click(); } catch (e) { hit.checked = true; }
                out.selected.push('radio ' + g + ' = ' + (labelOf(hit) || hit.value));
            }
        });
        form.querySelectorAll('select').forEach(el => {
            if (skipSet.has(el.id) || skipSet.has(el.name)) return;
            const multi = !!(el.multiple || el.size > 1);
            Array.from(el.options).forEach(o => note(((o.textContent || '') + ' ' + o.value).toLowerCase()));
            if (!multi) { out.kept.push('select ' + (el.id || el.name) + ' (site default kept)'); return; }
            let changed = false;
            Array.from(el.options).forEach(o => {
                const t = ((o.textContent || '') + ' ' + o.value).toLowerCase();
                const want = wanted ? wanted.some(w => t.includes(w)) : true;
                if (o.selected === want) return;
                o.selected = want; changed = true;
                out.selected.push('select ' + (el.id || el.name) + ' option "' + (o.textContent.trim() || o.value) + '" ' + (want ? 'ON' : 'off'));
            });
            if (changed && window.jQuery) { try { window.jQuery(el).trigger('change'); } catch (e) {} }
        });
        out.nameHits = nameHits;
        return out;
    }"""
    try:
        return page.evaluate(js, [scope, list(_SKIP_CTRL_IDS)]) or {}
    except Exception as e:
        return {"error": repr(e)[:160]}


def _log_scope_applied(res, log):
    """Log one apply_assessment_scope result compactly; never raises."""
    if res.get("error"):
        log("!! assessment scope apply error:", res["error"])
        return
    missed = [n for n, hit in (res.get("nameHits") or {}).items() if not hit]
    if missed:
        log("!! WARNING: wanted names matched no control:", missed)
    acts = {k: res.get(k) for k in ("checked", "unchecked", "selected") if res.get(k)}
    log("assessment scope applied:", acts or "no changes (state already matched)",
        f"| kept as-is: {len(res.get('kept') or [])}")


# --- student-list hydration gate + self-heal (2026-12-17) --------------------
# Shared by sis_select.fetch_roster (selection time) and parallel_runner's
# per-class gate chain (generation time). Rules mirror the proven v1.1.2
# form-fix: set through the site's own jQuery, VERIFY by read-back, bounded
# retries with escalated triggers - and when the site's change-handler
# hydration never fires, refill #students directly from a roster list the
# tool already fetched LIVE this run, then read back to confirm. Never
# proceed silently with an empty selection; every failure is named loudly.

ROSTER_SET_ATTEMPTS = 3          # bounded retries (twin of parallel_runner.FIELD_SET_ATTEMPTS)
NOT_AUTOLOADED_TOKEN = "STUDENT_LIST_NOT_AUTOLOADED"
HEAL_FAIL_STATUS = "FIELD_SET_FAILED_STUDENTS"

# Set #classroom through the site's own jQuery and READ BACK the value in the
# same evaluate (v1.1.2 read-back style). escalate=True re-fires change - both
# through jQuery and natively - so late-binding handlers still see it. The
# v3-proven first-attempt call ($j('#classroom').val(cid).trigger('change'))
# is kept verbatim as the opening move.
CLASSROOM_SET_JS = """/*SIS-CLASSROOMSET-V1*/ (a) => {
    const [cid, escalate] = a;
    const $j = window.jQuery;
    if (!$j) return 'no jquery';
    $j('#classroom').val(String(cid));
    $j('#classroom').trigger('change');
    if (escalate) {
        try { $j('#classroom').trigger('change'); } catch (e) {}
        const el = document.querySelector('#classroom');
        if (el) { try { el.dispatchEvent(new Event('change', {bubbles: true})); } catch (e) {} }
    }
    const v = $j('#classroom').length ? ($j('#classroom').val() || '') : '';
    return {classroom: String(v)};
}"""

# Fill #students DIRECTLY from a locally known roster list. Works with or
# without jQuery (native change-event fallback); reads back what landed and
# only reports ok when every option is confirmed present.
STUDENT_FILL_JS = """/*SIS-STUDENTFILL-V1*/ (a) => {
    const [rows] = a;                     // [[sid, name], ...] fetched live by the tool
    const sel = document.querySelector('#students');
    if (!sel) return {ok: false, why: 'no #students element in DOM'};
    const before = sel.options.length;
    sel.innerHTML = '';
    rows.forEach(r => {
        const o = document.createElement('option');
        o.value = String(r[0]);
        o.textContent = String(r[1] == null ? '' : r[1]);
        sel.appendChild(o);
    });
    if (window.jQuery) { try { window.jQuery(sel).trigger('change'); } catch (e) {} }
    else { try { sel.dispatchEvent(new Event('change', {bubbles: true})); } catch (e) {} }
    const back = Array.from(sel.options).map(o => [o.value, (o.textContent || '').trim()]);
    const ok = back.length === rows.length &&
               back.every((r, i) => r[0] === String(rows[i][0]));
    return {ok: ok, before: before, filled: back.length, readback: back};
}"""


def read_student_rows(page):
    """[[sid, name], ...] currently listed in #students ([] when absent/unreadable).

    Used for the pre-switch snapshot the stale-roster guard compares against.
    """
    try:
        return [o for o in page.eval_on_selector_all(
            "#students option",
            "els => els.map(e => [e.value, (e.textContent || '').trim()])") if o[0]]
    except Exception:
        return []


def wait_students_populated(page, budget_s, poll_ms=400, on_wait=None, baseline=None):
    """Pump-and-poll #students until non-empty and stable across two reads.

    Returns [[sid, name], ...] ([] on timeout or unreadable element). The
    wait loop pumps via page.wait_for_timeout - NEVER time.sleep - so the
    site's AJAX handlers keep being dispatched (proven rule). on_wait() (if
    given) is called once per poll iteration for caller feedback hooks; it
    can never break the polling.

    baseline (2026-12-17 stale-roster guard): the [[sid, name], ...] rows listed
    BEFORE the class field was switched on a reused page. While the class truly
    changed, rows identical to that snapshot are the PREVIOUS class's list -
    they never count as populated (the AJAX repopulate has not landed yet), and
    if they are still all that is there at budget exhaustion the wait returns []
    instead of blessing a stale roster. Pass baseline=None (or []) when the page
    was already on this classroom or started empty - identical rows are then
    legitimate (mirrors parallel_runner._wait_roster_fresh's already_there rule).
    """
    deadline = time.monotonic() + budget_s
    base = {tuple(r) for r in (baseline or [])}
    rows, last = [], None
    while time.monotonic() < deadline:
        page.wait_for_timeout(poll_ms)
        if on_wait:
            try:
                on_wait()
            except Exception:
                pass
        try:
            rows = [o for o in page.eval_on_selector_all(
                "#students option",
                "els => els.map(e => [e.value, e.textContent.trim()])") if o[0]]
        except Exception:
            break                          # element gone/unreadable -> keep what we had
        if rows and rows == last and tuple(map(tuple, rows)) not in base:
            break
        last = rows
    if base and rows and tuple(map(tuple, rows)) in base:
        return []                          # frozen at the pre-switch snapshot -> stale
    return [(str(v), str(t)) for v, t in rows]


def heal_students_from_list(page, rows, log=None):
    """Self-heal #students from a roster list the tool already fetched LIVE.

    rows: [[sid, name], ...] (sis_select.fetch_roster output / the menu's
    known student list). Logs loudly with the STUDENT_LIST_NOT_AUTOLOADED
    token and returns True ONLY when the in-evaluate read-back confirms every
    option landed. Never raises; never proceeds on an unconfirmed fill.
    """
    rows = [[str(v), str(t)] for v, t in (rows or [])]
    if not rows:
        if log:
            log(f"!! {NOT_AUTOLOADED_TOKEN}: no fetched roster to heal from")
        return False
    try:
        res = page.evaluate(STUDENT_FILL_JS, [rows])
    except Exception as e:
        if log:
            log(f"!! {NOT_AUTOLOADED_TOKEN}: heal evaluate failed: {e!r:.160}")
        return False
    if not isinstance(res, dict) or not res.get("ok"):
        why = res.get("why") if isinstance(res, dict) else None
        if not why:
            why = f"read-back mismatch: {str(res)[:120]}"
        if log:
            log(f"!! {NOT_AUTOLOADED_TOKEN}: fill from fetched roster NOT confirmed "
                f"({why}) - never proceeding with an unverified selection")
        return False
    if log:
        log(f"!! {NOT_AUTOLOADED_TOKEN} - filling from fetched roster: "
            f"{res.get('filled')} option(s) confirmed by read-back (had {res.get('before')})")
    return True
