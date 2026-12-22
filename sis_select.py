"""Class/term selection driven by the LIVE site dropdowns (source of truth).

No local roster data is stored or required: class labels are read from the
#classroom select at runtime, and user input ('9', '9A,10C', '687', 'all')
is matched case-insensitively against labels, classroom ids or grades.

2026-12-16 additions:
- interactive_menu asks FIRST how to organise the output (class = usual,
  student = per-student split files) and returns a 5-tuple
  (mode, targets, term, title, students).
- fetch_roster() captures one class's LIVE #students options the same way
  parallel_runner does while generating (site = source of truth; there is no
  local inventory file), print_rosters()/resolve_students() present the
  numbered per-class lists and turn tokens ('all', roster numbers, student
  ids) into {label: [(sid, name)]} selections. SIS_MODE / SIS_STUDENTS give
  scripted runs env parity with the two questions.

2026-12-17 additions (loading feedback + student-list self-heal):
- fetch_roster() gained the hydration gate: the #classroom field set is
  read-back VERIFIED (form_tools.CLASSROOM_SET_JS), #students must actually
  gain option children, and an empty/stale roster triggers bounded retries
  with escalated triggers (mirrors parallel_runner's proven pattern). On
  exhaustion it fails LOUDLY with the named FIELD_SET_FAILED_STUDENTS status
  + screenshot instead of returning [] silently.
- choose_students() shows one StageLine per class ('Loading roster <label>
  ...', plain sequential lines when stdout is not a TTY) and aborts loudly
  (SystemExit 6) if any selected class's roster never loaded - it never
  proceeds with an empty selection.
- rosters_out={} lets callers keep the full per-class rosters fetched here,
  so the generation stage can self-heal #students from them when the site's
  change-handler hydration never fires on the form page.
"""
from __future__ import annotations

import os
import re
import time

import form_tools          # shared hydration-gate + self-heal helpers (2026-12-17)
import progress_bars       # StageLine status lines (2026-12-17 loading feedback)


def read_line(prompt, default=None, secret=False):
    """One line of input; empty answer takes the default; EOF aborts cleanly."""
    tip = f" [{default}]" if default else ""
    try:
        if secret:
            import getpass
            val = getpass.getpass(f"{prompt}{tip}: ")
        else:
            val = input(f"{prompt}{tip}: ")
    except (EOFError, KeyboardInterrupt):
        print("\nNo input - aborting.")
        raise SystemExit(1)
    return (val or "").strip() or (default or "")


def fetch_classes(page, log=None):
    """[(label, cid)] from the live #classroom select; label falls back to cid.

    2026-12-21: options whose VALUE is not a numeric class id (e.g. the site's
    'Select Classroom' prompt - value == label, non-empty so it used to pass the
    empty-value filter) are skipped LOUDLY instead of being treated as classes;
    a menu 'all' answer used to fan out to them and burn retry/self-heal cycles
    on FIELD_SET_FAILED_STUDENTS for a target that can never be filled.
    """
    opts = page.eval_on_selector_all(
        "#classroom option",
        "els => els.map(e => [e.value, e.textContent.trim()])")
    out = []
    skipped = []
    for v, t in opts:
        if not v:
            continue
        if not str(v).strip().isdigit():
            skipped.append(f"{t or v}={v}")
            continue
        out.append((t or v, str(v)))
    if skipped:
        msg = "fetch_classes: skipped non-class option(s): " + ", ".join(skipped)
        if log:
            log(msg)
        else:
            print(msg)
    return out


def grade_of(label):
    m = re.match(r"(\d+)", label)
    return int(m.group(1)) if m else 999


def resolve(spec, live):
    """Parse a selection string against the live class list -> [(label, cid)].

    Tokens: 'all', exact label (case-insensitive), classroom id, or grade
    number ('9' -> every class whose label starts with 9). Raises ValueError.
    """
    by_key = {}
    for lab, cid in live:
        by_key.setdefault(lab.lower(), (lab, cid))
        by_key.setdefault(cid, (lab, cid))
    picked = []
    for tok in re.split(r"[,\s]+", spec):
        t = tok.strip().lower()
        if not t:
            continue
        if t == "all":
            picked += live
            continue
        hit = by_key.get(t)
        if hit:
            picked.append(hit)
            continue
        if t.isdigit():
            g = [(lab, cid) for lab, cid in live if grade_of(lab) == int(t)]
            if not g:
                raise ValueError(f"'{tok}' matches no class, grade or classroom id")
            picked += g
            continue
        raise ValueError(f"'{tok}' is not a class label, classroom id or grade")
    seen, out = set(), []
    for lab, cid in picked:
        if cid not in seen:
            seen.add(cid)
            out.append((lab, cid))
    return out


TERM_CODES = {"1": "21", "2": "22"}


# --- student-mode helpers (2026-12-16) ----------------------------------------
# The roster comes from the LIVE #students dropdown (site = source of truth;
# there is no local inventory file). fetch_roster() mirrors the capture
# parallel_runner does while generating: jQuery-set #classroom so the site's
# own change handler repopulates #students, then poll until stable across two
# consecutive reads. Wait loops pump events via page.wait_for_timeout (never
# time.sleep) - a raw sleep would starve the AJAX handlers.

ROSTER_POLL_MS = 400    # same cadence as the generation-time capture
ROSTER_BUDGET_S = 45    # attempt-1 wait; only burns time when a class stays empty
RETRY_BUDGET_S = 10     # per escalated retry (bounded: form_tools.ROSTER_SET_ATTEMPTS)
RETRY_PUMP_MS = 800     # event pump between attempts so site JS can finish hydrating


def fetch_roster(page, cid, log=None, shot_dir=None, on_wait=None, on_retry=None):
    """LIVE roster [(sid, name_text)] for ONE class. Returns [] on failure.

    2026-12-17 hydration gate (mirrors parallel_runner's proven v1.1.2 pattern
    via shared form_tools helpers): the class field set goes through
    CLASSROOM_SET_JS with an in-evaluate READ-BACK, #students must actually
    gain option children, and an empty/unverified state triggers bounded
    retries with escalated triggers. On exhaustion it fails LOUDLY with the
    named FIELD_SET_FAILED_STUDENTS status + screenshot instead of returning
    [] silently - choose_students decides what that means (it aborts; never
    an empty selection).

    on_wait()/on_retry(): optional no-arg feedback hooks (the caller's stage
    line); they can never break the flow.
    """
    cid = str(cid)
    attempts = max(1, int(form_tools.ROSTER_SET_ATTEMPTS))
    # Stale-roster guard (2026-12-17): on a reused page #students may still show
    # the PREVIOUS class's list. Snapshot before switching and only count rows
    # that differ from it as freshly populated (same rule as parallel_runner's
    # _wait_roster_fresh; baseline=None when the page already shows this cid or
    # started empty - identical rows are then legitimate).
    try:
        before_classroom = str(page.eval_on_selector(
            "#classroom", "el => String(el.value || '')"))
    except Exception:
        before_classroom = ""
    baseline = (None if before_classroom == cid
                else form_tools.read_student_rows(page))
    for attempt in range(1, attempts + 1):
        escalate = attempt > 1
        try:
            res = page.evaluate(form_tools.CLASSROOM_SET_JS, [cid, escalate])
        except Exception as e:
            if log:
                log(f"!! roster: setting #classroom={cid} failed: {e!r:.140}")
            res = None
        verified = isinstance(res, dict) and str(res.get("classroom") or "") == cid
        if not verified and log:
            if isinstance(res, dict):
                why = f"read-back mismatch (want {cid!r} got {res.get('classroom')!r})"
            else:
                why = f"evaluate returned {str(res)[:80]!r}"
            log(f"!! roster {cid}: class-field not verified - attempt "
                f"{attempt}/{attempts} ({why})")
        budget = ROSTER_BUDGET_S if attempt == 1 else RETRY_BUDGET_S
        rows = form_tools.wait_students_populated(
            page, budget, poll_ms=ROSTER_POLL_MS, on_wait=on_wait, baseline=baseline)
        if rows and verified:
            return [(v, t) for v, t in rows]
        if rows and log:
            log(f"!! roster {cid}: #students populated but the class-field read-back "
                f"did not confirm it - attempt {attempt}/{attempts}")
        if attempt < attempts:
            if log:
                log(f"!! roster {cid}: empty/unverified after attempt {attempt}/{attempts}"
                    f" - retrying in {RETRY_PUMP_MS}ms with escalated triggers")
            if on_retry:
                try:
                    on_retry()
                except Exception:
                    pass
            page.wait_for_timeout(RETRY_PUMP_MS)
    shot = ""
    if shot_dir:
        shot = os.path.join(shot_dir, f"roster_fail_{cid}.png")
        try:
            page.screenshot(path=shot)
        except Exception:
            shot = ""
    if log:
        log(f"!! {form_tools.HEAL_FAIL_STATUS} roster {cid}: #students never populated "
            f"after {attempts} attempts" + (f" (screenshot: {shot})" if shot else "")
            + " - not proceeding with an empty selection")
    return []


def print_rosters(targets, rosters, out=print):
    """Grouped, numbered roster view the student tokens refer to - exactly the
    spec shape: '7A (23):' then one '  1. NAME (id)' line per student."""
    out("\nStudents per class (live #students roster - numbering restarts per class):")
    for label, _cid in targets:
        rows = rosters.get(label) or []
        out(f"\n{label} ({len(rows)}):")
        for i, (sid, name) in enumerate(rows, 1):
            out(f"  {i}. {name or '(no name text)'} ({sid})")


def resolve_students(spec, targets, rosters):
    """Turn a token string into {label: [(sid, name)]} for the selected classes.

    Tokens (comma/space separated), per the printed roster view:
    - 'all'          -> every student of every selected class;
    - a number n     -> the n-th student of EVERY selected class that has at
                       least n students (the numbering restarts per class);
    - a student id   -> that student in whichever selected class lists it.
    A digit token that no class holds positionally falls back to an id match.
    Duplicate selections collapse (first wins). Returns (selection, unmatched)
    where unmatched lists tokens that resolved nowhere.
    """
    toks = [t for t in re.split(r"[,\s]+", (spec or "").strip()) if t]
    rows_by_label = {label: list(rosters.get(label) or []) for label, _cid in targets}
    sel = {label: [] for label in rows_by_label}
    seen = {label: set() for label in rows_by_label}
    sid_labels = {}
    for label, rows in rows_by_label.items():
        for sid, _n in rows:
            sid_labels.setdefault(sid, []).append(label)

    def add(label, row):
        if row[0] not in seen[label]:
            seen[label].add(row[0])
            sel[label].append(row)

    hit = set()
    for t in toks:
        if t.lower() == "all":
            hit.add(t)
            for label, rows in rows_by_label.items():
                for row in rows:
                    add(label, row)
            continue
        applied = False
        if t.isdigit():
            n = int(t)
            for label, rows in rows_by_label.items():
                if 1 <= n <= len(rows):
                    add(label, rows[n - 1])
                    applied = True
            if applied:
                hit.add(t)
                continue
        labs = sid_labels.get(t)
        if labs:
            for label in labs:
                row = next(r for r in rows_by_label[label] if r[0] == t)
                add(label, row)
            hit.add(t)
    unmatched = [t for t in toks if t not in hit]
    return sel, unmatched


def choose_students(page, targets, log=None, out=print, shot_dir=None, rosters_out=None):
    """Full student-mode selection: capture the LIVE rosters of the chosen
    classes, print them grouped + numbered, resolve the tokens.

    Tokens come from env SIS_STUDENTS when set (scripted parity - warns on
    unmatched/empty and proceeds instead of prompting), otherwise an
    interactive prompt loops until something resolves. Returns {label: [(sid,
    name)]} - possibly with empty lists for classes whose tokens matched
    nobody (warned, never fatal: the combined files are produced regardless).

    2026-12-17 loading feedback + hard gate: one StageLine per class
    ('Loading roster <label> ...'); if ANY selected class's roster never
    loaded after the bounded retries, fails LOUDLY with FIELD_SET_FAILED_STUDENTS
    (+ screenshot) and aborts (SystemExit 6) - never proceeds with an empty
    selection. rosters_out={} (optional) receives the FULL per-class rosters
    keyed by cid AND label for the generation stage's self-heal.
    """
    rosters = {}
    failed = []
    for label, cid in targets:
        st = progress_bars.StageLine(f"Loading roster {label}")
        st.start("setting #classroom + waiting for the site to populate #students ...")

        def _retry_hook(_st=st):
            _st.renote("retrying - re-applying the class field with escalated triggers ...")

        rows = fetch_roster(page, cid, log=log, shot_dir=shot_dir,
                            on_wait=st.tick, on_retry=_retry_hook)
        if rows:
            st.finish(f"{len(rows)} student(s)", ok=True)
        else:
            st.finish("EMPTY after retries - FIELD_SET_FAILED_STUDENTS", ok=False)
            failed.append(label)
        rosters[label] = rows
        if rosters_out is not None:
            rosters_out[str(cid)] = [list(r) for r in rows]
            rosters_out[label] = [list(r) for r in rows]
    if failed:
        msg = (f"FATAL: FIELD_SET_FAILED_STUDENTS - roster never loaded for: "
               f"{', '.join(failed)} after {form_tools.ROSTER_SET_ATTEMPTS} attempts "
               f"(screenshot(s) in logs/) - not proceeding with an empty selection")
        out(msg)
        if log:
            log(msg)
        raise SystemExit(6)
    print_rosters(targets, rosters, out=out)

    spec = os.environ.get("SIS_STUDENTS", "").strip()
    interactive = not spec
    while True:
        if interactive:
            raw = read_line("Students (per-class numbers, ids, or 'all')")
            if not raw:
                print("  Please enter something (e.g. 1,3 or 103401 or all).")
                continue
        else:
            raw = spec
        sel, unmatched = resolve_students(raw, targets, rosters)
        if unmatched:
            msg = f"token(s) matched no student in the selected classes: {unmatched}"
            out("  !! " + msg)
            if log:
                log(msg)
            if interactive:
                print("  Try again (numbers are per class, ids are global, 'all' = everyone).")
                continue
        total = sum(len(v) for v in sel.values())
        if total == 0:
            if interactive:
                print("  Nothing selected - try again.")
                continue
            out("  !! SIS_STUDENTS selected no students - combined files only, no splits")
            if log:
                log("SIS_STUDENTS selected no students - skipping the split stage")
        else:
            n_cls = sum(1 for v in sel.values() if v)
            out(f"Selected {total} student card(s) across {n_cls} class(es).")
        return sel


def interactive_menu(live, page=None, shot_dir=None, rosters_out=None):
    """Console menu (used when SIS_TARGETS is unset).

    2026-12-16: the FIRST question picks the organisation mode - class (the
    usual combined files; empty answer) or student (per-student split cards).
    In student mode the chosen classes' LIVE rosters are captured, printed
    grouped + numbered and the tokens resolved right here (page must be the
    live report-card form page).

    2026-12-17: shot_dir/rosters_out pass through to choose_students (stage
    lines + the generation stage's self-heal source).

    Returns (mode, targets, term, title, students); students is None in class
    mode, else {label: [(sid, name)]} of the selected students per class.
    """
    print("\nOrganise output by:")
    print("  1) class   - one combined file per class (the usual)")
    print("  2) student - split each class into per-student card files")
    mode = None
    while True:
        raw = read_line("Organise (1=class, 2=student)", default="1").lower()
        if raw in ("1", "class", ""):
            mode = "class"
            break
        if raw in ("2", "student"):
            mode = "student"
            break
        print("  Please answer 1 (class) or 2 (student).")

    grades = {}
    for lab, _ in live:
        grades.setdefault(grade_of(lab), []).append(lab)
    print("\nClasses on site (live):")
    for g in sorted(grades):
        print(f"  Grade {g:<2}: " + ", ".join(sorted(grades[g])))
    print("\nAnswer with a grade ('9'), classes ('9A,10C'), ids ('687') or 'all'.")
    while True:
        raw = read_line("Selection")
        if not raw:
            print("  Please enter something (e.g. 9 or 9A,10C).")
            continue
        try:
            targets = resolve(raw, live)
            break
        except ValueError as e:
            print(f"  {e} - try again.")

    students = None
    if mode == "student":
        if page is None:
            print("  !! no live form page - student selection skipped "
                  "(combined class files only)")
        else:
            students = choose_students(page, targets, shot_dir=shot_dir,
                                       rosters_out=rosters_out)

    print("\nTerm: 1 = Term 1, 2 = Term 2 (or type the site's raw term code).")
    while True:
        raw = read_line("Term", default="1")
        if raw in TERM_CODES:
            term, num = TERM_CODES[raw], int(raw)
            break
        if raw.isdigit():
            term, num = raw, None
            break
        print("  Please answer 1, 2, or a numeric term code.")

    default_title = f"Term {num} Report Card" if num else "Report Card"
    title = read_line("Title", default=default_title)

    print("\nWill generate:")
    for lab, cid in targets:
        print(f"  - {lab} (id {cid})")
    n_sel = sum(len(v) for v in (students or {}).values())
    print(f"  organise   = {mode}" + (f" ({n_sel} student card(s) selected)"
                                       if students is not None else ""))
    print(f"  term code '{term}' | title '{title}'")
    if read_line("Proceed? [Y/n]", default="Y").lower() in ("n", "no"):
        print("Aborted.")
        raise SystemExit(0)
    return mode, targets, term, title, students
