"""BULK runner v3: generate report cards through the site's own UI flow.

Session start (manual, credential-free): open the browser and warm via "/" until the
authenticated app shell appears (slow redirect chain ~20-50s; a saved profile may already
be authed -> zero interaction). Otherwise the HUMAN signs in by hand in that window while
login_flow.py polls for auth by CONTENT - the tool never reads, asks for or types
credentials. Then goto REPORT_CARD_URL and wait for #formReportCard CONTENT (not URL markers).

The SITE is the source of truth - no local roster/inventory files: classes come from
the live #classroom dropdown, each class's students are captured live from #students.
Selection: interactive menu (sis_select) or env SIS_TARGETS/SIS_TERM/SIS_TITLE, plus
report-type (SIS_REPORT_TYPE) and assessment-scope (SIS_ASSESSMENT_SCOPE) questions.
The menu's FIRST question picks the organisation mode (env parity SIS_MODE): 'class' =
one combined file per class; 'student' = also splits each combined file into per-student
cards under ROOT/<class code>/<name>/ via split_cards.py (tokens: printed live-roster
numbers, ids or 'all'; env parity SIS_STUDENTS).

Classes are processed in PARALLEL by parallel_runner: N worker PAGES inside the ONE
authenticated context (never two contexts - Edge locks the user-data dir), cooperative
round-robin over a shared queue, per-class error isolation. SIS_PARALLEL=N picks the
worker count (default 3; N=1 = sequential fallback on the main page).
Per class: jQuery-set classroom/term/title/reportType (v3-proven) -> click
#btnGenerageReportCard via evaluate (site typo kept) -> per-page route + response-listener
capture of /pre-check uid and /generate HTML -> save downloads/html/
<class code>_<Term N>.html (e.g. 7A_Term 1.html) -> verify sections vs the
LIVE roster (#students dropdown). In student mode each combined file is then
split into per-student standalone cards named <grade>_<name>_<id>.html (+ a
sibling .pdf) under ROOT/<class code>/<student name>/ - splitting only adds
copies; the files in downloads/html are never modified.

Console discipline: before processing, one-shot status lines cover the network-
dependent stages between class selection and work visibly starting ('Fetching
classes ...', 'Loading roster <class> ...', 'Starting workers ...'); during
processing the console shows ONLY the two progress bars
(html downloads, then pdf conversion) plus final verdict lines - all per-class/per-file
detail goes to logs/bulk_log.txt, which is APPEND-mode now (fenced per run; the old
'w'-truncate destroyed failure evidence). PDF export runs by default once the session
closes (SIS_NO_PDF=1 skips); frozen exes keep every resource under <exe folder>/
SIS_Export/. SIS_DRY_RUN=1 echoes config and exits before the browser (bars skipped).
"""
import sys, os, json, re, time, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # source-mode import; harmless when frozen
import config
ROOT = str(config.PROJECT_ROOT)   # project folder; exe-aware (see config._project_root)
SCRATCH = os.path.join(ROOT, "logs")                 # run logs/screenshots land here, never in root
os.makedirs(SCRATCH, exist_ok=True)
import browser_session
import sis_select
import form_tools
import login_flow
import parallel_runner
import progress_bars
import split_cards            # student-mode splitter (pure file work; see module docstring)
import sis_pipeline           # shared post-generation finish glue (console + TUI)
from form_tools import (parse_scope_spec, SCOPE_PRESETS, fetch_report_types,
                        resolve_report_type, discover_assessment_controls,
                        dump_form_controls, unmatched_names, apply_assessment_scope,
                        _log_scope_applied)
from playwright.sync_api import sync_playwright

config.EXTRA_LAUNCH_ARGS = list(getattr(config, "EXTRA_LAUNCH_ARGS", [])) + ["--start-maximized"]
HTML_DIR = str(config.HTML_DIR)     # report cards land in downloads/html/
os.makedirs(HTML_DIR, exist_ok=True)
os.makedirs(str(config.PDF_DIR), exist_ok=True)   # PDF exporter writes here
# APPEND mode (was 'w'): earlier runs' evidence must survive. The 13:43 login
# rejection was only diagnosable because a screenshot existed; truncating the log
# destroyed the text trail. Each run is fenced by a RUN separator line.
LOG = open(os.path.join(SCRATCH, "bulk_log.txt"), "a", encoding="utf-8")
LOG.write(f"\n===== RUN {datetime.datetime.now():%Y%m%d-%H%M%S} pid={os.getpid()} "
          f"frozen={bool(getattr(sys, 'frozen', False))} =====\n")
LOG.flush()

def log(*a):
    """Detail channel: FILE ONLY. During processing the console shows bars only."""
    line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a)
    LOG.write(line + "\n"); LOG.flush()

def say(*a):
    """Console + file: banner, prompts, FATALs and final verdict lines."""
    line = " ".join(str(x) for x in a)
    print(line, flush=True); LOG.write(line + "\n"); LOG.flush()

log("bulk v3 started pid=", os.getpid())

def _exc(t, v, tb):
    import traceback
    try: log("UNCAUGHT:\n" + "".join(traceback.format_exception(t, v, tb))); say("UNCAUGHT exception - full traceback in logs/bulk_log.txt")
    except Exception: pass
sys.excepthook = _exc


def _mode_from_env(warn=print):
    """SIS_MODE env -> 'class' (default) | 'student'; invalid values warn + fall back.

    Scripted parity with the menu's first question (sis_select.interactive_menu)."""
    raw = os.environ.get("SIS_MODE", "").strip().lower()
    if raw in ("", "1", "class"):
        return "class"
    if raw in ("2", "student"):
        return "student"
    warn(f"WARNING: SIS_MODE={raw!r} not recognised (want class|student) - using 'class'")
    return "class"


# Selection inputs (env overrides; without SIS_TARGETS an interactive menu runs
# once the report-card form is live):
#   SIS_TARGETS  = "9A,10C" | "9" (whole grade) | "687" (classroom id) | "all"
#   SIS_TERM     = "21" (Term 1) / "22" (Term 2) / raw term code
#   SIS_TITLE    = report title string printed on the cards
#   SIS_REPORT_TYPE      = "detailed" | "basic" | "overall" | exact live option label/value
#   SIS_ASSESSMENT_SCOPE = "all" | "sf" (summative+formative) | "sfa" (+attendance)
#                          | "custom:<names,comma-separated>"
#   SIS_PARALLEL  = worker pages inside the ONE authenticated context (default 3; 1 = sequential)
#   SIS_MODE      = "class" (default; combined per-class file) | "student"
#                   (also splits each combined file into per-student cards)
#   SIS_STUDENTS  = student-mode tokens: per-class roster numbers, student ids
#                   or 'all' (comma/space separated). Unset -> the tool prints
#                   the live rosters and prompts interactively.
# Scope parsing / report-type resolution / verification helpers live in form_tools.py
# (imported above) - single source of truth shared with parallel_runner.py.
TERM_DEFAULT = "21"    # Term 1 [2026-08-03 / 2026-12-19]; 22 = Term 2
TITLE_DEFAULT = "Term 1 Report Card"


def resolve_term_title():
    """SIS_TERM/SIS_TITLE env resolution ('1'->'21', '2'->'22' menu parity; raw site
    codes pass through). Single source of truth shared by the dry-run block and the
    SIS_TARGETS scripted branch in run_console. 2026-12-21: the scripted branch used
    to assign nothing - TERM/TITLE are function-local (the menu branch tuple-unpacks
    them), so every env-driven LIVE run died with UnboundLocalError at build_opts;
    the dry-run gate could never catch it because it exits before that line."""
    raw_term = os.environ.get("SIS_TERM", "").strip()
    term = sis_select.TERM_CODES.get(raw_term, raw_term) or TERM_DEFAULT
    title = os.environ.get("SIS_TITLE", "").strip() or TITLE_DEFAULT
    return term, title


TERM, TITLE = resolve_term_title()
REPORT_TYPE_DEFAULT = "basic"   # legacy site default, used when the choice is skipped/empty


if os.environ.get("SIS_DRY_RUN"):
    say("DRY RUN root     =", ROOT)
    say("DRY RUN term     =", TERM, "| title =", TITLE)
    say("DRY RUN targets  =", os.environ.get("SIS_TARGETS", "<interactive menu>"))
    mode_dry = _mode_from_env(say)
    say("DRY RUN mode     =", mode_dry, "(menu question 1; env SIS_MODE)")
    if mode_dry == "student":
        stu = os.environ.get("SIS_STUDENTS", "").strip()
        say("DRY RUN students =", f"'{stu}' (per-class numbers / ids / all)" if stu
            else "<interactive roster prompt at runtime>")
    rt = os.environ.get("SIS_REPORT_TYPE", "").strip()
    say("DRY RUN rtype    =", f"'{rt}' (mapped to a live #reportType option at runtime)" if rt
        else "<interactive question; empty answer = basic>")
    sc = os.environ.get("SIS_ASSESSMENT_SCOPE", "").strip()
    if sc:
        try:
            say("DRY RUN assess   =", f"'{sc}' -> resolved {parse_scope_spec(sc)!r}")
        except ValueError as e:
            say("DRY RUN assess   =", f"'{sc}' -> INVALID ({e})")
    else:
        say("DRY RUN assess   =", "<interactive question; empty answer keeps site defaults>")
    par = os.environ.get("SIS_PARALLEL", "").strip()
    try:
        wv = int(par) if par else parallel_runner.DEFAULT_WORKERS
        wnote = ""
        if wv < 1:   # same clamp parse_parallel() applies at runtime
            wnote = f" ({wv} clamped to 1 = sequential fallback)"
            wv = 1
    except ValueError:
        wv, wnote = parallel_runner.DEFAULT_WORKERS, f" (invalid '{par}' ignored)"
    say("DRY RUN parallel =", f"{wv} worker page(s) in ONE context; 1 = sequential fallback{wnote}")
    say("DRY RUN pdf      =", "SKIP (SIS_NO_PDF set)" if os.environ.get("SIS_NO_PDF") else "on (default)")
    say("DRY RUN bars     = SKIPPED in dry mode (this run exits before browser/processing)")
    sys.exit(0)


def route_mode(argv=None) -> str:
    """'tui' | 'plain'. argv flag first, then scripted/offline guards, then stdout isatty."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--plain" in argv:
        return "plain"
    if "--tui" in argv:
        return "tui"
    if os.environ.get("SIS_DRY_RUN"):
        return "plain"                       # dry-run gates rely on the console output + exit 0
    if os.environ.get("SIS_TARGETS", "").strip():
        return "plain"                       # env-scripted runs stay untouched
    try:
        interactive = bool(sys.stdout.isatty())
    except Exception:
        interactive = False
    return "tui" if interactive else "plain"


def choose_report_type(live_types):
    """Resolve the #reportType value: SIS_REPORT_TYPE env wins, else an interactive
    detailed/basic/overall question. Returns the option VALUE, or None = keep site default."""
    if not live_types:
        log("!! no #reportType options on the live form - keeping the site default")
        return None
    spec = os.environ.get("SIS_REPORT_TYPE", "").strip()
    labels = [lab for lab, _ in live_types]
    if spec:
        hit = resolve_report_type(spec, live_types)
        if not hit:
            say("FATAL: SIS_REPORT_TYPE", repr(spec), "matches no live option:", labels)
            sys.exit(6)
        log("report type from env:", repr(spec), "->", hit[0], "| value", repr(hit[1]))
        return hit[1]
    log("live #reportType options:", [f"{lab}={val}" for lab, val in live_types])
    print("\nReport card type (the site's live options):")
    for i, (lab, _v) in enumerate(live_types, 1):
        print(f"  {i}) {lab}")
    while True:
        raw = sis_select.read_line("Type detailed / basic / overall (empty = basic)", default="basic")
        if not raw:
            hit = resolve_report_type(REPORT_TYPE_DEFAULT, live_types)
            if hit:
                log("report type: empty answer -> default 'basic' matched", hit[0], "| value", repr(hit[1]))
                return hit[1]
            log("!! WARNING: no basic-like option among the live labels - keeping site default")
            return None
        hit = resolve_report_type(raw, live_types)
        if hit:
            log("report type:", repr(raw), "->", hit[0], "| value", repr(hit[1]))
            return hit[1]
        print(f"  '{raw}' matches no option - live options are: {labels} (try again)")


def choose_assessment_scope(controls):
    """Resolve SIS_ASSESSMENT_SCOPE env or the interactive 4-choice question.

    Returns 'all' | [names...] | None (keep site defaults). Never fails the run.
    """
    spec = os.environ.get("SIS_ASSESSMENT_SCOPE", "").strip()
    if spec:
        try:
            scope = parse_scope_spec(spec)
        except ValueError as e:
            log("!! WARNING: SIS_ASSESSMENT_SCOPE invalid:", e, "- proceeding with SITE DEFAULTS")
            return None
        log("assessment scope from env:", repr(spec), "->", repr(scope))
        return scope
    print("\nAssessment types to include:")
    print("  1) All (include all)")
    print("  2) Summative/Formative only")
    print("  3) Summative/Formative And Attendance")
    print("  4) Other - type the field names you want, comma-separated")
    while True:
        raw = sis_select.read_line("Choice (1-4; empty = keep site defaults)")
        if not raw:
            log("assessment scope: empty answer - keeping site defaults")
            return None
        if raw in ("1", "all"):
            return "all"
        if raw in ("2", "sf"):
            return list(SCOPE_PRESETS["sf"])
        if raw in ("3", "sfa"):
            return list(SCOPE_PRESETS["sfa"])
        if raw in ("4", "other"):
            names = [n.strip() for n in sis_select.read_line("Field names (comma-separated)").split(",") if n.strip()]
            if not names:
                print("  No names entered - answer 1, 2, 3 or 4 again.")
                continue
            miss = unmatched_names(names, controls)
            if miss:
                log("!! WARNING: no discovered control matches:", miss, "- they will stay untouched")
            return names
        print("  Please answer 1, 2, 3 or 4.")


def run_console() -> int:
    print("=" * 62)
    print(" SIS report-card automation")
    print(f" Project root : {ROOT}")
    print(f" Browser      : {config.BROWSER_NAME} (profile: {config.PROFILE_DIR.name})")
    print(f" Downloads    : {config.DOWNLOADS_DIR}  (html/ + pdf/)")
    print("=" * 62)
    if getattr(sys, "frozen", False):
        print(" Frozen mode  : all resources live under SIS_Export/ next to this exe")

    results = {}
    saved_paths = []           # HTML files saved this run -> feed the PDF export step
    with sync_playwright() as p:
        ctx = browser_session.open_context(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        if not login_flow.reach_form(page, log, say, shot_dir=SCRATCH):
            say("FATAL: could not reach the report-card form (manual sign-in timed out?)")
            sys.exit(4)

        # --- selection stage: the LIVE #classroom dropdown is the source of truth.
        # 2026-12-17 loading feedback: every network-dependent stage between class
        # selection and work visibly starting gets ONE StageLine ('Fetching classes
        # ...', 'Loading roster <label> ...', 'Starting workers ...'); plain
        # sequential lines when stdout is not a TTY. Selection logic unchanged. ---
        KNOWN_ROSTERS = {}     # selection-time rosters -> generation-stage self-heal source
        st_classes = progress_bars.StageLine("Fetching classes")
        st_classes.start("reading the live #classroom dropdown ...")
        live_classes = sis_select.fetch_classes(page, log=log)
        st_classes.finish(f"{len(live_classes)} class(es)" if live_classes else "no options found",
                          ok=bool(live_classes))
        if not live_classes:
            say("FATAL: no #classroom options on the live form"); sys.exit(6)
        log(f"live classes ({len(live_classes)}):", [f"{l}={c}" for l, c in live_classes][:8], "...")
        spec = os.environ.get("SIS_TARGETS", "").strip()
        STUDENTS = None
        if spec:
            try:
                TARGETS = sis_select.resolve(spec, live_classes)
            except ValueError as e:
                say("FATAL: SIS_TARGETS:", e); sys.exit(6)
            MODE = _mode_from_env(say)
            TERM, TITLE = resolve_term_title()  # scripted runs must not rely on menu locals
            log("targets from env:", TARGETS, "| mode", MODE, "| term", TERM, "| title", TITLE)
            if MODE == "student":
                STUDENTS = sis_select.choose_students(page, TARGETS, log=log, shot_dir=SCRATCH,
                                                      rosters_out=KNOWN_ROSTERS)
                n_sel = sum(len(v) for v in (STUDENTS or {}).values())
                say(f"Student selection: {n_sel} card(s) across {len(TARGETS)} class(es)")
        else:
            MODE, TARGETS, TERM, TITLE, STUDENTS = sis_select.interactive_menu(
                live_classes, page, shot_dir=SCRATCH, rosters_out=KNOWN_ROSTERS)
            log("targets from menu:", TARGETS, "| mode", MODE, "| term", TERM, "| title", TITLE,
                "| selected students:", sum(len(v) for v in (STUDENTS or {}).values()) if STUDENTS else 0)

        # --- report card type (request B): live #reportType options + choice resolution
        live_types = fetch_report_types(page)
        REPORT_TYPE_VALUE = choose_report_type(live_types)

        # --- assessment scope (request C): discovery first, then choice + application
        controls = discover_assessment_controls(page, log=log)
        if not controls:
            log("!! WARNING: no assessment-type controls discovered inside #formReportCard -")
            log("   proceeding with SITE DEFAULTS. Full control inventory of the form:")
            for d in dump_form_controls(page):
                log("   ctrl:", d)
            SCOPE = None
        else:
            log(f"discovered {len(controls)} assessment control(s):",
                [(c.get("kind"), (c.get("name") or c.get("label") or "")[:40]) for c in controls][:15])
            SCOPE = choose_assessment_scope(controls)
            if SCOPE is None:
                log("assessment scope: keeping site defaults")
            else:
                _log_scope_applied(apply_assessment_scope(page, SCOPE), log)

        # --- parallel class processing (req 2): N worker PAGES inside this ONE
        # authenticated context (never a second context - Edge locks the user-data
        # dir); cooperative round-robin; per-class error isolation; results come
        # back re-ordered to TARGET order with one rec per target. ------------------
        n_workers = parallel_runner.parse_parallel(os.environ.get("SIS_PARALLEL", ""),
                                                   len(TARGETS), log)
        html_bar = progress_bars.Bar("\u2b07", "html", len(TARGETS))

        opts = sis_pipeline.build_opts(TERM, TITLE, REPORT_TYPE_VALUE, SCOPE, n_workers,
                                       KNOWN_ROSTERS, HTML_DIR, SCRATCH,
                                       config.REPORT_CARD_URL)

        # 'Starting workers ...' stage line: covers worker-page setup until the
        # first class visibly starts generating; then the html bar takes over.
        st_workers = progress_bars.StageLine("Starting workers")
        wstate = {"ready": 0}

        def _stage_hook(event, detail=""):
            try:
                if event == "fanout":
                    st_workers.start(f"{detail} - bringing pages to the form ...")
                elif event == "worker-ready":
                    wstate["ready"] += 1
                    st_workers.renote(f"{wstate['ready']} extra page(s) ready; waiting for "
                                      f"the first class ...")
                elif event == "class-start" and not st_workers.finished:
                    st_workers.finish(f"first class {detail} - generating", ok=True)
            except Exception:
                pass  # status feedback must never kill the run

        results, saved_paths = parallel_runner.run_classes(
            ctx, page, TARGETS, opts, log, say=say, stage=_stage_hook,
            on_done=lambda label, rec: html_bar.advance(note=sis_pipeline.bar_note(label, rec)))
        if not st_workers.finished:          # safety net (e.g. every worker died)
            st_workers.finish("workers finished", ok=True)
        n_ok_html = sum(1 for v in results.values() if v.get("status") == "OK")
        html_bar.finish(ok=(n_ok_html == len(TARGETS)),
                        note=f"{n_ok_html}/{len(TARGETS)} verified" if n_ok_html != len(TARGETS) else "")

        for pg in list(ctx.pages):
            if pg != page:
                try: pg.close()
                except Exception: pass
        browser_session.close_context(ctx)

    sis_pipeline.finish_run(
        TARGETS, results, saved_paths, mode=MODE, students=STUDENTS,
        html_dir=HTML_DIR, root=ROOT, log=log, say=say,
        no_pdf=bool(os.environ.get("SIS_NO_PDF")),
        pdf_bar_factory=lambda n: progress_bars.Bar("\U0001f4c4", "pdf", n))
    LOG.close()


if __name__ == "__main__":
    if route_mode() == "tui":
        if not sys.stdout.isatty():
            print("--tui needs an interactive console (stdout is not a TTY); use --plain", file=sys.stderr)
            sys.exit(2)
        try:
            import tui.app                      # lazy: --plain never imports Textual
        except Exception as e:
            print(f"--tui could not load the TUI: {e!r:.200}", file=sys.stderr)
            sys.exit(2)
        sys.exit(tui.app.run_tui())
    run_console()
