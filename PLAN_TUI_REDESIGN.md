# PLAN — Textual TUI for the SIS report-card extractor

Status: decision-free build plan. Date: 2026-12-17. Target project: `C:/Users/soeng/Documents/Projects/sis-report-cards`.
Scope: add a Textual TUI front-end selected automatically on an interactive console (or with `--tui`), keep
`--plain` / non-TTY / env-scripted runs byte-for-byte the current console behaviour, and keep extraction,
PDF export and `SIS_Export` layout untouched.

Read this file top-to-bottom. Sections 1–8 are reference; section 11 (ordered steps) is the execution script.
Every prompt loop that the TUI replaces is named in section 1.3 with the exact strings to copy.

---

## 1. Recon summary (grounded in current files)

### 1.1 Entry points and flow

`sis_bulk.py` is a **module-level script**, not a callable pipeline. Importing it executes the console run.

| Stage | Location | What happens |
|---|---|---|
| imports / sys.path | `sis_bulk.py:41-59` | imports config, browser_session, sis_select, form_tools, login_flow, parallel_runner, progress_bars, split_cards, `sync_playwright`; re-exports `parse_scope_spec, SCOPE_PRESETS, fetch_report_types, resolve_report_type, discover_assessment_controls, dump_form_controls, unmatched_names, apply_assessment_scope, _log_scope_applied` |
| launch args | `sis_bulk.py:61` | `config.EXTRA_LAUNCH_ARGS += ["--start-maximized"]` |
| dirs | `sis_bulk.py:62-64` | `HTML_DIR = config.HTML_DIR`, mkdir html/ + pdf/ |
| log file | `sis_bulk.py:68-71` | append-mode `logs/bulk_log.txt`, RUN fence `===== RUN <ts> pid=... frozen=... =====` |
| `log()` / `say()` | `sis_bulk.py:73-81` | `log` = FILE only; `say` = console **and** file, `flush=True` |
| env mode | `sis_bulk.py:92-102` | `_mode_from_env` `SIS_MODE` class/subject … class/student |
| defaults | `sis_bulk.py:121-123` | `TITLE` (env `SIS_TITLE` or "Term 1 Report Card"), `TERM` (env `SIS_TERM` or "21"), `REPORT_TYPE_DEFAULT = "basic"` |
| dry run | `sis_bulk.py:126-159` | prints DRY RUN lines then `sys.exit(0)` **before any browser** |
| report-type prompt | `sis_bulk.py:161-193` | `choose_report_type(live_types)` env-first (`SIS_REPORT_TYPE`) else numbered question |
| scope prompt | `sis_bulk.py:196-235` | `choose_assessment_scope(controls)` env-first (`SIS_ASSESSMENT_SCOPE`) else 1–4 question |
| banner | `sis_bulk.py:238-245` | 62-char rule + project/browser/downloads lines |
| session + login | `sis_bulk.py:249-255` | `with sync_playwright()`, `browser_session.open_context(p, headless=False)`, `login_flow.reach_form(page, log, say, shot_dir=SCRATCH)` → fatal `sys.exit(4)` on False |
| inventory + "Fetching classes" | `sis_bulk.py:262-270` | `KNOWN_ROSTERS = {}`; `StageLine("Fetching classes")` `start("reading the live #classroom dropdown ...")` → `sis_select.fetch_classes(page)` → `finish(f"{n} class(es)", ok=bool)`; `sys.exit(6)` if empty |
| selection | `sis_bulk.py:271-289` | `SIS_TARGETS` env → `sis_select.resolve` + `_mode_from_env` (+ `choose_students` in student mode, `rosters_out=KNOWN_ROSTERS`), **else** `sis_select.interactive_menu(live_classes, page, shot_dir=SCRATCH, rosters_out=KNOWN_ROSTERS)` → `(MODE, TARGETS, TERM, TITLE, STUDENTS)` |
| type + scope resolution | `sis_bulk.py:292-310` | `fetch_report_types`, `choose_report_type`, `discover_assessment_controls`, `choose_assessment_scope`, `apply_assessment_scope` + `_log_scope_applied` |
| generation | `sis_bulk.py:316-358` | `parse_parallel`, `Bar("⬇","html",len(TARGETS))`, `_bar_note` (320-323), `opts` dict (325-331, incl. `known_rosters`), `StageLine("Starting workers")`, `_stage_hook` (338-349), `parallel_runner.run_classes(..., stage=_stage_hook, on_done=html_bar.advance)`, safety `st_workers.finish(...)`, `html_bar.finish(...)` |
| teardown | `sis_bulk.py:360-364` | close extra pages, `browser_session.close_context(ctx)` |
| split | `sis_bulk.py:366-394` | student mode only: `split_cards.split_class` per class, extends `saved_paths`, mutates `rec["student_cards"]` / `rec["split_error"]` |
| PDF export | `sis_bulk.py:396-424` | skipped if env `SIS_NO_PDF`; else `html_to_pdf.export_files(saved_paths, log=log, progress=_pdf_progress)` with `Bar("📄","pdf",n)`; stamps `rec["pdf"]` and `s["pdf_ok"]` |
| results + verdicts | `sis_bulk.py:426-440` | `logs/bulk_result.json` (`ensure_ascii=False, indent=1`), log table, `say` lines `BULK_OK_CLASSES=`, `SPLIT_CARDS=`, `BULK_RESULT:`; `LOG.close()` |

Supporting modules (public surface the TUI must route through):

- `sis_select.py`: `read_line` 43-55, `fetch_classes` 58-68, `grade_of` 71-73, `resolve` 76-110, `TERM_CODES` 113,
  `fetch_roster(page, cid, log=None, shot_dir=None, on_wait=None, on_retry=None)` 130-204 (hydration gate, baseline
  guard, loud `form_tools.HEAL_FAIL_STATUS`), `print_rosters` 207-215, `resolve_students` 218-269,
  `choose_students(page, targets, log=None, out=print, shot_dir=None, rosters_out=None)` 272-349,
  `interactive_menu(live, page=None, shot_dir=None, rosters_out=None)` 352-432.
  `choose_students` writes rosters into `rosters_out` keyed by **cid AND label** (306-308) and aborts with
  `SystemExit(6)` if any roster failed (309-316).
- `parallel_runner.py`: `parse_parallel` 119, `_fire_stage` 143-152, `_Worker` 155, `setup` 233 (fires
  `worker-ready`), `process_class` 324 (fires `class-start` at 331), `run`/`drive` 485-524, `run_classes(ctx,
  main_page, targets, opts, log, say=None, on_done=None, stage=None)` 526-594. Returns
  `(ordered_results, saved_paths)`; labels never reached get `{"status": "NOT_PROCESSED"}` (~575-582).
  Generation-time self-heal marks `rec["healed"] = True` and logs `form_tools.NOT_AUTOLOADED_TOKEN`
  (`STUDENT_LIST_NOT_AUTOLOADED`); exhaustion statuses: `form_tools.HEAL_FAIL_STATUS` (`FIELD_SET_FAILED_STUDENTS`),
  `EMPTY_ROSTER_SKIP`, `FAILED_STALE_ROSTER`.
- `form_tools.py`: `SCOPE_PRESETS` 23, `parse_scope_spec` 27, `fetch_report_types` 122, `resolve_report_type` 133,
  `discover_assessment_controls` 153, `unmatched_names` 213, `apply_assessment_scope` 218, `_log_scope_applied` 291,
  `ROSTER_SET_ATTEMPTS` 313, tokens 314-315, `CLASSROOM_SET_JS` 322, `STUDENT_FILL_JS` 340, `read_student_rows` 361,
  `wait_students_populated` 374, `heal_students_from_list` 416.
- `progress_bars.py`: `Bar(icon, label, total, width=None, clock=None, out=None)` 40-125 (`advance(note)`,
  `finish(ok, note)`), `StageLine(label, out=None, clock=None)` 128-247 (`start(note)`, `tick()`, `renote(note)`,
  `finish(note, ok)`). Both honour `out=` and `stream.isatty()`; TTY writes use `\r` in-place, final lines end `\n`.
- `login_flow.py`: `reach_form(page, log, say, shot_dir=None, tag="")` 176-200; `wait_for_manual_signin` 144-173;
  `_poll_authed` 132-139. Credential-free by design — the tool must never read/ask/type credentials.
- `html_to_pdf.py`: `export_files(files, log=print, progress=None)` 159 (opens its own headless context on the same
  profile — the headed context **must be closed first**; `sesis_bulk.py:396-397`).
- `split_cards.py`: `split_class(html_path, class_label, selected, out_root, log=None)` 144 (pure file work after
  the session closes).
- `browser_session.py`: `open_context(playwright, headless)` 16-24, `close_context` 27-32.
- `config.py`: `_project_root()` 23-30 (source = file dir; frozen = `<exe dir>/SIS_Export`), `PROFILE_DIR` 33,
  `DOWNLOADS_DIR`/`HTML_DIR`/`PDF_DIR` 34-36, URLs 39-44. **Never derive output paths in the TUI — use `config`.**

### 1.2 What blocks a TUI today

1. **No `main()`**: `sis_bulk.py` executes at import. A TUI cannot `import sis_bulk` without running the console flow.
2. **Selection and prompts are interleaved with live Playwright calls**: `interactive_menu` prints and calls
   `input()` mid-session (`sis_select.py:352-432`); `choose_report_type`/`choose_assessment_scope` prompt after login.
3. **No cancel seam**: `run_classes`'s scheduler is `while alive: for g in alive: next(g)` (`parallel_runner.py:557-565`)
   with no stop check; `_Worker.drive` pops the queue unconditionally (`parallel_runner.py:493-524`); `_Worker.dead`
   is only set when a page errors out during the cooldown pump. `login_flow` polling (`_poll_authed` 132-139) likewise
   has no stop check. Minimal additive hooks are specified in section 4.2.
4. **Stdout ownership**: `progress_bars` writes to `sys.stdout` by default. Under Textual, stdout belongs to the app;
   Bar/StageLine must be constructed with `out=` a mirror stream (section 4.4).

### 1.3 Functions the TUI CALLS vs functions it must NOT duplicate

**Call directly through thin adapters (`tui/adapters.py`)** — no re-implementation, no edits to their logic:

- `login_flow.reach_form`, `browser_session.open_context` / `close_context`
- `sis_select.fetch_classes`, `sis_select.resolve` (only if a token path is ever needed; not used by the picker),
  `sis_select.fetch_roster`, `sis_select.grade_of`, `sis_select.TERM_CODES`
- `form_tools.fetch_report_types`, `form_tools.resolve_report_type`, `form_tools.discover_assessment_controls`,
  `form_tools.parse_scope_spec`, `form_tools.SCOPE_PRESETS`, `form_tools.unmatched_names`,
  `form_tools.apply_assessment_scope`, `form_tools._log_scope_applied`,
  `form_tools.NOT_AUTOLOADED_TOKEN` / `form_tools.HEAL_FAIL_STATUS` (for colouring, never as literals)
- `parallel_runner.parse_parallel`, `parallel_runner.run_classes` (with `stage=`, `on_done=`, new `should_stop=`)
- `progress_bars.Bar`, `progress_bars.StageLine`, `progress_bars.human_bytes`
- `split_cards.split_class`, `html_to_pdf.export_files`
- moved pipeline glue (`sis_pipeline.py`, section 1.4): `build_opts`, `bar_note`, `finish_run`

**Do NOT call from the TUI** (console-only prompt loops; the screens replace them):

- `sis_select.interactive_menu`, `sis_select.choose_students`, `sis_select.print_rosters`, `sis_select.read_line`
  (they print/`input()` mid-session; `choose_students` also `SystemExit(6)`s)
- `sis_bulk.choose_report_type`, `sis_bulk.choose_assessment_scope` (prompt loops)
- the `choose_report_type`/`choose_assessment_scope` prompt bodies and their print text (but reuse the *pure*
  helpers backing them and the validation rules described in section 4)

**Must not duplicate** (single source of truth): hydration gate / baseline guard / self-heal
(`form_tools.CLASSROOM_SET_JS`, `STUDENT_FILL_JS`, `wait_students_populated`, `heal_students_from_list`), retry and
status tokens, `run_classes` queue/worker/stale-roster logic, report-type matching, scope application, split
layout, PDF export, verification. The TUI supplies **inputs and a console sink only**.

Strings the TUI reuses verbatim (copy characters exactly):

- `StageLine("Fetching classes")`, `start("reading the live #classroom dropdown ...")`,
  `finish(f"{len(live_classes)} class(es)" if live_classes else "no options found", ok=bool(live_classes))`
  (`sis_bulk.py:263-267`)
- `StageLine(f"Loading roster {label}")`, `start("setting #classroom + waiting for the site to populate #students ...")`,
  `finish(f"{len(rows)} student(s)", ok=True)` / `finish("EMPTY after retries - FIELD_SET_FAILED_STUDENTS", ok=False)`,
  retry note `"retrying - re-applying the class field with escalated triggers ..."` (`sis_select.py:292-303`, 295-296)
- `StageLine("Starting workers")` + the `_stage_hook` mapping (`sis_bulk.py:335-349`): `fanout` →
  `start(f"{detail} - bringing pages to the form ...")`; `worker-ready` → `renote(f"{n} extra page(s) ready; waiting
  for the first class ...")`; `class-start` → `finish(f"first class {detail} - generating", ok=True)`; safety
  `finish("workers finished", ok=True)` (`sis_bulk.py:354-355`)
- `Bar("⬇", "html", len(targets))` / `Bar("📄", "pdf", n)`; note format `bar_note(label, rec)` (`sis_bulk.py:320-323`)

### 1.4 Shared pipeline extraction (one job, two front-ends)

The post-selection finish sequence is identical for plain and TUI; duplicating it would drift. Extract it verbatim
into a new root module `sis_pipeline.py` and call it from both front-ends.

```python
# sis_pipeline.py  (job: generation/export glue shared by sis_bulk console and the TUI)
def build_opts(term, title, rtype, scope, workers, known_rosters, html_dir, shot_dir,
               report_card_url) -> dict          # exact 9 keys of sis_bulk.py:325-331
def bar_note(label, rec) -> str                  # verbatim sis_bulk.py:320-323
def finish_run(targets, results, saved_paths, *, mode, students, html_dir, root, log, say,
               no_pdf=False, pdf_bar_factory=None, export_fn=None, result_path=None) -> dict
    # moves sis_bulk.py:366-440 verbatim:
    #   split loop (366-394)          -> split_cards.split_class, saved_paths.extend, rec["student_cards"]/["split_error"]
    #   pdf branch (398-424)          -> export_fn or html_to_pdf.export_files; progress drives pdf_bar_factory(n)
    #                                    (None factory = no bar; plain passes lambda n: Bar("📄","pdf",n))
    #   pdf/split stamping (411-419)
    #   bulk_result.json (426-427)    -> result_path (default logs/bulk_result.json), ensure_ascii=False, indent=1
    #   log table (428-430)
    #   say verdicts (432-440)        -> BULK_OK_CLASSES=, SPLIT_CARDS=, BULK_RESULT: (skip SPLIT_CARDS when no split_records)
    # returns {"n_ok": int, "n_targets": int, "split_records": dict, "pdf_ran": bool, "pdf_fail": int}
```

Rules: `no_pdf` is computed by the CALLER as `bool(os.environ.get("SIS_NO_PDF"))` (same truthiness as `sis_bulk.py:399`).
`say`/`log` templates must be character-identical to the moved lines (gate in step 3 compares dry-run output and a
verdict-text unit test). `pdf_bar_factory` is called only when `saved_paths` is non-empty and `no_pdf` is False.

---

## 2. Module layout (new `tui/` package + 2 new root modules)

All paths root-relative to `C:/Users/soeng/Documents/Projects/sis-report-cards`.

```
sis_pipeline.py                 # job: shared finish glue (section 1.4)
requirements-tui.txt            # job: exact pins for the TUI stack
tui/__init__.py                 # docstring only (no imports, no side effects)
tui/state.py                    # job: plain data models shared by screens
tui/messages.py                 # job: Textual Message classes + event-name constants
tui/console_mirror.py           # job: CR/LF-aware mirror stream for Bar/StageLine
tui/widgets_badges.py           # job: badge texts, cell-fitting, colours, CSS string
tui/adapters.py                 # job: thin wrappers that CALL existing modules (thread-safe job functions)
tui/bridge.py                   # job: single dedicated Playwright thread + job queue
tui/screens_base.py             # job: shared Screen plumbing (mirror + log pane + status line)
tui/screens_connect.py          # job: sign-in wait screen
tui/screens_setup.py            # job: Setup screen (mode, term, title, report type, scope)
tui/screens_classes.py          # job: Class picker (multi-select + roster badges)
tui/screens_students.py         # job: Student picker (grouped by class + grade filter)
tui/screens_run.py              # job: Run screen (status, bars, log pane, ESC cancel, summary)
tui/app.py                      # job: ExtractApp + run_tui()
tests/__init__.py               # empty
tests/fake_bridge.py            # job: offline stand-in for BrowserBridge used by pilot tests
tests/test_tui.py               # job: pilot tests + unit tests (routing, mirror, badges, hooks)
README.md                       # add a "TUI" section (existing file — edit only after gates pass)
```

No `tui.tcss` file: CSS lives in a Python string (`widgets_badges.CSS_TEXT`) so the frozen onefile needs no data-file
path resolution beyond what `collect_all` already copies (section 7).

### 2.1 Public signatures

`tui/state.py`
```python
MODE_CLASS = "class"; MODE_STUDENT = "student"
STATUS_PENDING = "pending"; STATUS_LOADED = "loaded"; STATUS_HEALED = "healed"; STATUS_FAILED = "failed"

@dataclass
class Inventory:
    classes: list[tuple[str, str]]        # [(label, cid)] as sis_select.fetch_classes
    live_types: list[tuple[str, str]]     # [(label, value)] as form_tools.fetch_report_types
    controls: list[dict]                  # as form_tools.discover_assessment_controls

@dataclass
class RunConfig:
    mode: str = MODE_CLASS
    term: str = "21"
    title: str = "Term 1 Report Card"
    report_type_label: str | None = None
    report_type_value: str | None = None
    scope: object = None                  # None | "all" | list[str]   (shape of sis_bulk.SCOPE)
    targets: list[tuple[str, str]] = field(default_factory=list)
    students: dict[str, list[tuple[str, str]]] | None = None
    known_rosters: dict = field(default_factory=dict)   # cid AND label -> [[sid, name], ...]
    workers: int = 0                      # 0 = not computed yet

@dataclass
class RosterState:
    status: str = STATUS_PENDING
    count: int = 0
    healed: bool = False
```

`tui/messages.py`
```python
JOB_CONNECT = "connect"; JOB_INVENTORY = "inventory"; JOB_ROSTER = "roster"
JOB_RUN = "run"; JOB_FINISH = "finish"
EV_OK = "ok"; EV_FAIL = "fail"; EV_ERROR = "error"
EV_STAGE = "stage"; EV_CLASS_DONE = "class_done"; EV_DONE = "done"

class ConsoleWrite(Message):        # raw text written by a Bar/StageLine out= stream
    def __init__(self, text: str) -> None: ...
class BridgeEvent(Message):         # job outcome/event from the browser thread
    def __init__(self, job: str, name: str, payload: object = None) -> None: ...
```

`tui/console_mirror.py`
```python
class ConsoleMirror:
    """Applies Bar/StageLine TTY writes (\\r / \\n) onto two text sinks.
    on_replace(text) = current in-place line (status area); on_commit(line) = finished line (log pane)."""
    def __init__(self, on_replace: Callable[[str], None], on_commit: Callable[[str], None]) -> None
    def feed(self, text: str) -> None      # called on the UI thread from ConsoleWrite
    def reset(self) -> None
class MirrorStream:
    """File-like for Bar(out=) / StageLine(out=): isatty()->True, encoding='utf-8', flush()->None.
    write(text) posts ConsoleWrite(text) to the app (thread-safe); never touches sys.stdout."""
    def __init__(self, post: Callable[[str], None]) -> None
```
Parsing rule (exact): accumulate into `pending`; on `"\r"` → `on_replace(pending.rstrip())`, `pending=""` (an empty
or all-space result clears the status line); on `"\n"` → `line = pending.rstrip()`; if `line` non-empty call
`on_commit(line)`; `pending=""`. Feed one character at a time; a `\r` followed by `\n` therefore commits nothing twice.

`tui/widgets_badges.py`
```python
AMBER = "#d19a00"
BADGE_STYLE = {"pending": "dim", "loaded": "bold green", "healed": f"bold {AMBER}", "failed": "bold red"}
BADGE_GLYPH = {"pending": "·", "loaded": "✓", "healed": "▲", "failed": "✗"}
HEAL_TOKENS = (form_tools.NOT_AUTOLOADED_TOKEN,)           # amber lines in the log pane
FAIL_TOKENS = (form_tools.HEAL_FAIL_STATUS, "EMPTY_ROSTER_SKIP", "FAILED_STALE_ROSTER", "FAILED", "ERROR")  # red lines
def badge(status: str, count: int = 0, extra: str = "") -> Text      # e.g. "✓ loaded 23" / "▲ healed" / "✗ failed"
def class_prompt(label: str, status: str, count: int = 0) -> Text    # badge followed by class label, order fixed: label first
def fit_cells(text: str, width: int) -> str                          # truncate by rich.cells.cell_len, ellipsis "…"
def student_prompt(index: int, name: str | None, sid: str, width: int = 48) -> Text   # "1. NAME (sid)" fitted
def log_text(line: str) -> Text            # Text(line) with amber/red style when a token matches, else plain
CSS_TEXT: str                              # app-level CSS (layout, heights, colour classes)
```
Rules: **always build `rich.text.Text` objects** (never markup strings) — Khmer names and class tags containing `[`
must render literally. Size columns with `fit_cells` (`cell_len`, not `len`), because Khmer combining marks measure
0 cells (observed: `cell_len("សុខ ដារា") == 5` for 8 codepoints).

`tui/adapters.py` (pure functions; every Playwright call MUST run on the bridge thread)
```python
def open_session(pw) -> Session                                  # browser_session.open_context(pw, headless=False) + pages[0] or new_page
class Session:  ctx; page                                        # dataclass
def job_connect(session, log, say, shot_dir, should_stop) -> tuple[bool, str]   # login_flow.reach_form(...); reason "ok"/"timeout"
def job_inventory(session, log) -> Inventory                     # fetch_classes + fetch_report_types + discover_assessment_controls
def job_roster(session, cid, log, shot_dir, on_wait, on_retry) -> tuple[list, bool]
    # sis_select.fetch_roster(session.page, cid, ...); healed flag = on_retry was called at least once
def setup_defaults(live_types, controls) -> dict                 # env-first defaults (SIS_TERM, SIS_TITLE, SIS_REPORT_TYPE,
    # SIS_ASSESSMENT_SCOPE) resolved with the SAME pure helpers: sis_select.TERM_CODES, form_tools.resolve_report_type,
    # form_tools.parse_scope_spec. Returns {"term","title","report_type_label","report_type_value","scope"}.
def job_run(session, cfg, log, say, stage, on_done, should_stop, shot_dir) -> tuple[dict, list]
    # 1. if not cfg.known_rosters: nothing extra (rosters were prefetched by screens)
    # 2. form_tools.apply_assessment_scope(page, cfg.scope) + form_tools._log_scope_applied(res, log) when scope is not None
    #    (same call + log as sis_bulk.py:307-310; scope None = keep site defaults)
    # 3. workers = parallel_runner.parse_parallel(os.environ.get("SIS_PARALLEL",""), len(cfg.targets), log)
    # 4. opts = sis_pipeline.build_opts(cfg.term, cfg.title, cfg.report_type_value, cfg.scope, workers,
    #                                   cfg.known_rosters, HTML_DIR, shot_dir, config.REPORT_CARD_URL)
    # 5. parallel_runner.run_classes(session.ctx, session.page, cfg.targets, opts, log, say=say,
    #                                on_done=on_done, stage=stage, should_stop=should_stop)
    # 6. close extra pages (same loop as sis_bulk.py:360-363) + browser_session.close_context(session.ctx)
    #    ALWAYS in a finally: (so the PDF exporter can open the profile)
def job_finish(targets, results, saved_paths, cfg, log, say, pdf_bar_factory, should_stop) -> dict
    # sis_pipeline.finish_run(..., mode=cfg.mode, students=cfg.students, html_dir=HTML_DIR, root=ROOT,
    #                         no_pdf=bool(os.environ.get("SIS_NO_PDF")), pdf_bar_factory=pdf_bar_factory)
    # if should_stop(): skip split+pdf, still write bulk_result.json (section 4.3, cancel semantics)
```
`HTML_DIR`, `ROOT`, `SCRATCH` are taken from `config` / the same expressions as `sis_bulk.py:45-46,62` — pass them in
from `tui/app.py` (`HTML_DIR = str(config.HTML_DIR)`, `ROOT = str(config.PROJECT_ROOT)`, `SCRATCH = os.path.join(ROOT,"logs")`).

`tui/bridge.py`
```python
class BrowserBridge:
    """One dedicated daemon thread owns sync_playwright() and every Page object. Jobs run FIFO."""
    def __init__(self, post: Callable[[object], None]) -> None   # post = ExtractApp.post_message (thread-safe)
    def start(self) -> None                    # thread starts; sync_playwright().start() + open_session()
    def submit(self, job: str, fn: Callable[[Session], object]) -> None   # queue.put((job, fn)); results posted as BridgeEvent
    def cancel(self) -> None                   # self.cancel_event.set()
    def reset_cancel(self) -> None             # self.cancel_event.clear()  (called at Run start)
    def cancelled(self) -> bool                # self.cancel_event.is_set() (passed as should_stop)
    def stop(self) -> None                     # put STOP sentinel, join(timeout=5), close context on the thread if still open
```

`tui/screens_base.py`
```python
class SisScreen(Screen):
    STATUS_ID = "#status"; LOG_ID = "#log"
    def make_mirror(self) -> ConsoleMirror         # wires on_replace -> set_status, on_commit -> append_log
    def handle_console_write(self, text: str)      # called by App for every ConsoleWrite
    def set_status(self, text: str) -> None        # writes/clears Static#status
    def append_log(self, line: str) -> None        # RichLog#log .write(log_text(line)); RichLog(markup=False)
    def emit(self, line: str) -> None              # say() equivalent for that screen: append_log + LOG file
    def action_abort(self)                         # escape handler for pre-run screens: bridge.cancel(); app.exit(0)
```

`tui/screens_*.py` (classes `ConnectScreen`, `SetupScreen`, `ClassScreen`, `StudentScreen`, `RunScreen`) and
`tui/app.py`:
```python
class ExtractApp(App[int]):
    def __init__(self, bridge: BrowserBridge | None = None) -> None    # tests inject FakeBridge
    # state: inventory: Inventory|None; cfg: RunConfig; rosters: dict[str, RosterState];
    #        roster_rows: dict[str, list[tuple[str,str]]]; cancel_requested: bool
    def on_mount(self) -> None                 # bridge.start(); push ConnectScreen
    def start_connect(self) -> None            # submit(JOB_CONNECT, ...)
    def start_inventory(self) -> None          # submit(JOB_INVENTORY, ...)
    def start_roster(self, label, cid, screen) -> None   # submit(JOB_ROSTER, ...)
    def start_run(self) -> None                # reset_cancel(); push RunScreen
    def on_console_write(self, msg: ConsoleWrite) -> None    # self.screen.handle_console_write(msg.text)
def run_tui() -> int                           # app = ExtractApp(); app.run(); return int(app.return_code or 0)
def should_use_tui(argv) -> bool               # routing (section 6) — lives in sis_bulk, used by tests
```

---

## 3. Screen-flow map

```
ConnectScreen ──InventoryReady──▶ SetupScreen ──enter──▶ ClassScreen ──enter (class)──────▶ RunScreen
     │                               ▲                        │  │                              ▲
     │ esc (abort)                   │ esc (back)             │  └─enter (student)─▶ StudentScreen ─┘
     ▼                               │                        └──────────────────────────────┘ (enter)
   exit 0                        exit 0                     esc → back
```

Data dependency order (forced, state it in the UI): live form inventory (`live_classes`, `live_types`,
`controls`) is needed to fill Setup and the Class picker, so it is loaded on Connect; rosters are needed by the
Student picker, so in student mode they load on the Student screen; in class mode they load on the Run screen.

### 3.1 ConnectScreen — `tui/screens_connect.py`
- Purpose: open the session, show the manual sign-in instruction, run `reach_form`, then load the live inventory.
- Widgets: `Static(id="title")` ("SIS report-card extractor"), `Static(id="instruction")` (Text: "A browser window
  is opening. Sign in there by hand; this screen advances automatically when the report-card form is ready. The
  tool never reads, asks for or types credentials."), `Static(id="status")` (StageLine mirror; `LoadingIndicator`
  beside it while waiting), `Static(id="status")` text for errors, `Footer`.
- Flow: `on_mount` → `app.start_connect()`. `job_connect` uses `login_flow.reach_form(page, log, say, shot_dir=SCRATCH,
  should_stop=bridge.cancelled)`; `say` from login_flow is routed to `app.screen.emit(...)`. On `BridgeEvent(JOB_CONNECT,
  EV_OK)` → immediately `StageLine("Fetching classes", out=stream).start("reading the live #classroom dropdown ...")`
  and `app.start_inventory()`; on inventory event → `st.finish(f"{n} class(es)" …)` (`sis_bulk.py:263-267` strings) and
  `app.switch_screen(SetupScreen())`. On `EV_FAIL` (timeout): show "Sign-in was not detected in time…" + `r` retry /
  `esc` quit. On failure with `app.cancel_requested`: `app.exit(0)`.
- Bindings: `escape` → abort (cancel connect, exit 0); `r` → retry connect (only after a failure); `ctrl+q` → quit.
- Note: no `Input`/password widgets anywhere in the app (credential-free contract, `login_flow.py:1-24`).

### 3.2 SetupScreen — `tui/screens_setup.py`
- Widgets (ids fixed):
  - `RadioSet(id="mode")`: `RadioButton("class — one combined file per class", id="mode-class")`,
    `RadioButton("student — split each class into per-student card files", id="mode-student")` (default: class).
  - `Input(id="term")` (default from `setup_defaults`: "1" for TERM 21, "2" for 22, else the raw code) with hint
    "Term: 1 = Term 1, 2 = Term 2, or the site's numeric term code".
  - `Input(id="title")` (default `cfg.title`, i.e. env `SIS_TITLE` or "Term 1 Report Card").
  - `RadioSet(id="rtype")` built from `app.inventory.live_types` (one `RadioButton(label)` per live option; values
    mapped via `form_tools.resolve_report_type(label, live_types)`). Preselection = first option matching
    `setup_defaults()["report_type_label"]`. When `live_types` is empty: one disabled `RadioButton("no live
    #reportType options — site default kept")` and `report_type_value = None`. No pressed button = `None`.
  - `RadioSet(id="scope")` in this fixed order: `scope-none "Keep site defaults (default)"`, `scope-all "All (include
    all)"`, `scope-sf "Summative/Formative only"`, `scope-sfa "Summative/Formative And Attendance"`,
    `scope-other "Other — field names, comma-separated"`. Preselection from `setup_defaults()["scope"]`
    (value `None` → `scope-none`, `"all"` → `scope-all`, list equal to `list(SCOPE_PRESETS["sf"])` → `scope-sf`,
    equal to `SCOPE_PRESETS["sfa"]` → `scope-sfa`, other list → `scope-other` with text filled in).
  - `Input(id="scope_custom")` (enabled only when `scope-other` is pressed; hint "comma-separated field names").
  - `Static(id="warn")` (validation warnings), `Static(id="workers")` (read-only: `SIS_PARALLEL` -> workers line
    computed with `parallel_runner.DEFAULT_WORKERS`, same wording as dry-run), `Footer`.
- On submit (`enter` on any widget or the `next` button): validate exactly like the console flow:
  - term: `raw in TERM_CODES` → `(TERM_CODES[raw], int(raw))`; `raw.isdigit()` → `(raw, None)`; else warn and stay
    (`sis_select.py:408-417`).
  - title: `default_title = f"Term {num} Report Card" if num else "Report Card"`; title input default is derived
    from this rule at mount and re-derived on term change **only while** the title field equals the previous default
    (`sis_select.py:419-420`).
  - scope `other`: names = `[n.strip() for n in text.split(",") if n.strip()]`; empty → warn "No names entered —
    answer 1, 2, 3 or 4 again." (`sis_bulk.py:228-229`); else `miss = unmatched_names(names, controls)`; non-empty
    → `log("!! WARNING: no discovered control matches:", miss, "- they will stay untouched")` (`sis_bulk.py:231-233`)
    and continue with `names`.
  - rtype: pressed button label → `form_tools.resolve_report_type(label, live_types)` → `(label, value)`; none → `None`.
  - write `cfg`, then `app.switch_screen(ClassScreen())`.
- Bindings: `enter` → submit; `escape` → abort/exit; `ctrl+q` → quit.

### 3.3 ClassScreen — `tui/screens_classes.py`
- Widgets: `Static(id="title")` ("Select classes — space toggles, enter confirms"), `SelectionList(id="classes")`,
  `Static(id="hint")`, `Footer`. Options built from `app.inventory.classes` sorted by
  `(sis_select.grade_of(label), label)`. One `Selection(prompt=class_prompt(label, status, count), value=cid,
  initial_state=False)` per class; **value = cid**, `class_prompt` shows `label` then the badge
  (`· pending` / `✓ loaded 23` / `▲ healed` / `✗ failed`). When `app.rosters[cid]` is `loaded`/`healed`, also show count.
- Badge refresh: on `app.rosters` change while the screen is active, rebuild (`clear_options()` then `add_options()`
  with `initial_state=(cid in sl.selected)`) and restore `sl.selected` — rebuild keeps badge text in sync without
  losing ticks.
- Roster loading rules: entering the screen does NOT fetch rosters (class mode fetches on Run; student mode on the
  Student screen). A class whose generation-time record gets `healed` is updated in `app.rosters` → badge turns amber
  on any return to this screen (sections 4.3, 5).
- Bindings: `space` → toggle highlighted (SelectionList default); `enter` → confirm; `a` → `sl.select_all()`;
  `n` → `sl.deselect_all()`; `escape` → back to SetupScreen; `ctrl+q` → quit.
- Confirm: `cfg.targets = [(label, cid) for selected cids in screen order]`; empty selection → warn, stay.
  Then `app.switch_screen(StudentScreen())` if `cfg.mode == MODE_STUDENT` else `app.switch_screen(RunScreen())`
  with `app.start_run()` (class mode).

### 3.4 StudentScreen — `tui/screens_students.py`
- Widgets: `Static(id="title")` ("Select students — grouped by class; filter by grade below"), `Input(id="grade-filter",
  placeholder="grade, e.g. 9")`, `SelectionList(id="students")`, `Static(id="status")` (StageLine mirror),
  `Static(id="warn")`, `Footer`.
- On mount: for each target without `app.rosters[cid].status in (LOADED, HEALED)`, load sequentially on the bridge
  thread: create `st = StageLine(f"Loading roster {label}", out=stream)`, `st.start("setting #classroom + waiting for
  the site to populate #students ...")`, `bridge.submit(JOB_ROSTER, ...)` with `on_wait=st.tick`,
  `on_retry` = set a local flag + `st.renote("retrying - re-applying the class field with escalated triggers ...")`.
  On the roster event: `st.finish(f"{len(rows)} student(s)", ok=True)` or
  `st.finish("EMPTY after retries - FIELD_SET_FAILED_STUDENTS", ok=False)`; set badge status `healed` when the retry
  flag fired else `loaded`, or `failed`; store rows and — **in both modes** — `cfg.known_rosters[str(cid)] = rows` and
  `cfg.known_rosters[label] = rows` (same cid-AND-label shape as `sis_select.py:306-308`). On failure, emit an amber
  log line containing `form_tools.HEAL_FAIL_STATUS`, name the screenshot `logs/roster_fail_<cid>.png`
  (`sis_select.py:195`), and continue with the next class (no exception — failures are shown as badges and logged).
- List building: iterate targets in order; for each visible class (grade filter empty or
  `str(sis_select.grade_of(label)) == grade_filter.strip()`): disable header
  `Selection(f"Grade {grade} · {label} ({n})", value=("__h__", label, grade_filter), disabled=True)`, then
  `Selection(student_prompt(i, name, sid, width=48), value=(cid, sid), initial_state=checked_before)`. Grade filter
  change → rebuild from the same `app.roster_rows` (selections outside the filter stay checked — keep them in
  `app.cfg`-pending set).
- Bindings: `space` → toggle; `enter` → confirm; `escape` → back to ClassScreen; `r` → reload rosters of failed
  classes; `ctrl+q` → quit.
- Confirm: **refuse while any selected class has badge `failed`** — warn "roster never loaded for {labels} — press r to
  retry or esc and deselect them" (upholds the hardened "never proceed with an empty selection", `sis_select.py:309-316`).
  Otherwise `cfg.students = {label: [rows in roster order for selected sids]}` (classes with no selected student map
  to `[]`, same shape as `sis_select.choose_students` returns) → `app.switch_screen(RunScreen())`; `app.start_run()`.

### 3.5 RunScreen — `tui/screens_run.py`
- Widgets: `Static(id="title")` ("Running: 12 class(es) · class mode · term 21 · title '…'"), `Static(id="status")`
  (live in-place Bar/StageLine line, cleared when idle), `RichLog(id="log", markup=False, highlight=False,
  max_lines=2000, auto_scroll=True)` (the bottom log pane, `height: 1fr`), `Static(id="summary")`, `Footer`.
- on_mount sequence, all on the bridge thread, one job at a time (bridge FIFO):
  1. (class mode only) for each target whose roster is not yet loaded: same per-class `StageLine` +
     `JOB_ROSTER` pattern as the Student screen (uses the identical strings). Successful rows go to
     `cfg.known_rosters[cid]`/`[label]`; failure → badge `failed` + amber log line with
     `FIELD_SET_FAILED_STUDENTS`. Class mode **does not abort** on roster failure (matches console class mode,
     where the generation-time capture is the authority).
  2. `st_workers = StageLine("Starting workers", out=stream)`; install `stage(event, detail)` with the exact
     `_stage_hook` body from `sis_bulk.py:338-349` (same `wstate` counter, `renote` text, `finish` text).
  3. `html_bar = Bar("⬇", "html", len(cfg.targets), out=stream, width=run_width)`; `on_done` →
     `html_bar.advance(note=sis_pipeline.bar_note(label, rec))`.
  4. `bridge.submit(JOB_RUN, lambda s: adapters.job_run(s, cfg, log, say, stage, on_done, bridge.cancelled, SCRATCH))`.
     `stage`/`on_done` closures post `BridgeEvent(JOB_RUN, EV_STAGE, …)` / `… EV_CLASS_DONE, (label, rec)` to the UI
     thread; the screen drives `st_workers` and `html_bar` **only on the UI thread** (handlers for those events).
  5. On `BridgeEvent(JOB_RUN, EV_DONE, (results, saved_paths))`: safety `st_workers.finish("workers finished", ok=True)`
     if not finished; `html_bar.finish(ok=(n_ok_html == len(targets)), note=f"{n_ok_html}/{len(targets)} verified" if … else "")`
     (identical to `sis_bulk.py:354-358`); if cancelled → skip step 6 and run the cancel epilogue (section 4.3);
     else `bridge.submit(JOB_FINISH, lambda …: adapters.job_finish(…, pdf_bar_factory=lambda n: Bar("📄","pdf",n,out=stream,width=run_width),
     should_stop=bridge.cancelled))`. The PDF bar is created inside the factory when the pipeline reaches it and is
     driven by the pipeline's `progress` callback (post `BridgeEvent(JOB_FINISH, EV_STAGE, ("pdf", note))` → screen
     advances/finishes it).
  6. On `JOB_FINISH, EV_DONE, summary`: write summary static `BULK_OK_CLASSES=…`, `SPLIT_CARDS=…` are already in the
     log via `say`; static shows "Done — logs/bulk_log.txt · logs/bulk_result.json".
  7. Any `EV_ERROR`: emit red log line `FATAL: {job} failed: {payload}`; set summary "Failed — see log"; leave the
     screen in finished state (escape quits).
- Log pane content = (a) every Bar/StageLine **committed** line (from the mirror, exactly once), (b) every `say` line
  (verdicts, prompt-free status), (c) every `log()` detail line (dim). The status area shows only the current
  in-place line. No line is rendered in both places simultaneously (section 4.4).
- Badge/self-heal visibility: when a `EV_CLASS_DONE` record has `rec.get("healed")` truthy, set
  `app.rosters[cid] = RosterState(STATUS_HEALED, 0, healed=True)` (amber `▲`) and append the amber line
  "▲ {label} — student list healed from the selection-time roster (STUDENT_LIST_NOT_AUTOLOADED)".
  The pipeline's own `log()` line containing `NOT_AUTOLOADED_TOKEN` is styled amber by `log_text()`.
- Bindings: `escape` → `action_cancel_or_quit`: while `not self.finished` and not already requested →
  `self.app.cancel_requested = True; self.app.bridge.cancel()`; emit amber line "Cancellation requested — finishing
  the class in flight; no new classes will start."; while finished → `app.exit(0)`. `ctrl+q` → same as escape
  (never quits mid-run); `q` unbound. Mouse: `Footer` shows only escape.

### 3.6 App-level bindings and CSS
- `ExtractApp.BINDINGS = [Binding("ctrl+c", "quit_guard", "Quit", show=False, priority=True)]`;
  `quit_guard`: if the active screen is a `RunScreen` that is not finished → call its `action_cancel_or_quit`, else
  `self.exit(0)`.
- `ExtractApp.CSS = widgets_badges.CSS_TEXT`. Required rules: `#status { height: 1; }`,
  `#log { height: 1fr; margin-top: 1; border-top: solid $panel; }`, `#summary { height: 2; }`,
  `#warn { color: $warning; height: 2; }`, `Screen { layout: vertical; }`, `#rtype`, `#scope` `height: auto;`,
  `SelectionList { height: 1fr; }`. `run_width` constant: `max(40, min(78, self.app.size.width - 6))` computed when
  the Run screen mounts.

---

## 4. Concurrency design

### 4.1 One browser thread, jobs FIFO (`tui/bridge.py`)
Playwright's sync API and the persistent context are bound to the thread that created them. Textual's own workers
(`@work(thread=True)`) would pin different jobs to different threads, which would break `run_classes`' use of the
same `ctx`/`page`. Therefore: all Playwright work runs on **one daemon thread** owned by `BrowserBridge`; the UI
thread only submits callables and consumes Textual messages.

- Bridge thread body: `with sync_playwright() as pw: session = adapters.open_session(pw)` then loop `job, fn = q.get()`:
  `STOP` → close context and return; else `try: result = fn(session)` → `post(BridgeEvent(job, EV_DONE, result))`,
  `except Exception as e: post(BridgeEvent(job, EV_ERROR, repr(e)[:300]))`.
- Streaming callbacks (stage hook, on_done, roster wait/retry) never touch widgets: they call `self.post(...)`
  (thread-safe) with `BridgeEvent`s or `ConsoleWrite`s; the UI thread applies them.
- `BrowserBridge.start()` in `ExtractApp.on_mount`, before the first screen pushes. If `sync_playwright().start()`
  raises, post `BridgeEvent(JOB_CONNECT, EV_ERROR, ...)` and let ConnectScreen show the message.
- Shutdown: `ExtractApp.on_unmount` → `bridge.stop()` (STOP sentinel + `join(5)`). During an active run the screen
  never exits before `JOB_RUN` returns (escape only requests cancel), so the context is closed deterministically in
  `job_run`'s `finally`.

### 4.2 ESC cancel mapping (minimal additive hooks)
There is **no** existing cancel seam (section 1.2). Add two optional keyword parameters; defaults keep every
existing call byte-identical.

1. `parallel_runner.py`
   - `_Worker.__init__(self, idx, page, queue, opts, log, say, on_done, stage=None, should_stop=None)` stores
     `self.should_stop = should_stop`.
   - In `_Worker.drive`, at the top of `while not self.dead:` (before `self.queue.popleft()`), add:
     ```python
     if self.should_stop is not None:
         try:
             if self.should_stop():
                 self.dead = True
                 break
         except Exception:
             pass          # a broken predicate must never kill the run
     ```
   - `run_classes(ctx, main_page, targets, opts, log, say=None, on_done=None, stage=None, should_stop=None)`:
     pass `should_stop=should_stop` to every `_Worker(...)`.
   - Semantics: a class already inside `process_class` finishes normally and is recorded; no new class starts;
     the scheduler's existing backfill loop (`parallel_runner.py:575-582`) writes `{"status": "NOT_PROCESSED"}` for
     every unqueued target in target order; extra pages are closed as before; `results`/`saved_paths` are returned
     normally. Cancel granularity = class boundary (never mid-form).
2. `login_flow.py`
   - `wait_for_manual_signin(page, log, say, shot_dir=None, timeout_s=MANUAL_TIMEOUT_S, should_stop=None)` and
     `_poll_authed(page, seconds, why, log, should_stop=None)`: when `should_stop()` returns True, return `False`.
   - `reach_form(page, log, say, shot_dir=None, tag="", should_stop=None)`: after each `_is_authed`/wait check and at
     the top of each loop, `if should_stop is not None and should_stop(): return False`; forward `should_stop` to
     `wait_for_manual_signin`. This makes `esc` on Connect return within one 2 s poll (`POLL_MS`, `login_flow.py:37`).
   Nothing else changes. Harness 1 calls `run_classes(ctx, page, targets, opts, lg, stage=stage)` (`harness:265`)
   and never imports `login_flow`; both harnesses load the live project modules, so the hooks are compiled in and
   exercised by the reruns.

### 4.3 Cancel epilogue
When `app.cancel_requested` and `JOB_RUN` returns: no `JOB_FINISH` is submitted; instead the screen
(a) writes `logs/bulk_result.json` from `results` with the same `json.dump(..., ensure_ascii=False, indent=1)` call
(b) emits `BULK_OK_CLASSES={n_ok}/{len(targets)}` and `BULK_RESULT: CHECK FAILURES` with the same `say` templates
(c) shows "Cancelled by user — N class(es) completed, M not processed; no split/PDF this run" in `#summary`
(d) sets badges of `NOT_PROCESSED` classes to `pending` (grey) — never silently.
The `FINISH` job's `should_stop` branch is a second guard for a cancel arriving after `JOB_FINISH` was submitted:
`finish_run` is skipped before its split loop when `should_stop()` is true (same writes as above).

### 4.4 Bar/StageLine mirroring without double rendering (`tui/console_mirror.py`)
- Every `Bar`/`StageLine` in the TUI is constructed with `out=MirrorStream(post=self.post_message)`. `isatty()`
  returns `True`, so `progress_bars` takes its in-place TTY branch: `advance`/`start`/`renote`/`tick` write
  `"\r"+line`, `finish` writes `"\r"+" "*n+"\r"` then `line+"\n"` (`progress_bars.py:101-125`, 198-247).
- `ConsoleWrite(text)` → `ExtractApp.on_console_write` → `screen.handle_console_write` → `ConsoleMirror.feed`.
  `on_replace` sets/clears `Static#status` text; `on_commit` appends **one** line to `RichLog#log` (styled by
  `log_text`, amber for `NOT_AUTOLOADED_TOKEN`, red for failure tokens).
- `say`/`log` never go through the mirror: the TUI's `say` = `emit()` (RichLog + `LOG` file), `log` = file + dim
  RichLog line. Bar/StageLine final lines therefore appear exactly once (in the log pane) and never in the status
  area; status area only holds the in-progress `\r` line.
- `progress_bars` never receives `sys.stdout`: no `print`/stdout writes occur while Textual owns the terminal. The
  pre-Textual console prints (banner) are skipped in TUI mode; `LOG` file fencing (`sis_bulk.py:68-71`) stays.
- `Bar(width=...)`: `Bar._line` uses `shutil.get_terminal_size` when `width=None` (`progress_bars.py:86`); pass the
  Run screen width so lines fit the pane. `StageLine` lines are not width-clipped (short labels).

---

## 5. Self-heal transparency (spec item 4)

1. Selection-time: `on_retry` fired at least once → `RosterState(status=STATUS_HEALED, healed=True)`; badge `▲ healed`
   (amber `#d19a00`) on ClassScreen and in Sets lists; log pane gets the amber StageLine retry note lines.
2. Generation-time: `rec.get("healed")` truthy → `app.rosters[cid] = RosterState(STATUS_HEALED, …, healed=True)` and
   amber line as in 3.5; the pipeline's own `log()` line containing `STUDENT_LIST_NOT_AUTOLOADED` is amber via
   `log_text()`.
3. Failures: selection failure → badge `✗ failed`, amber/red log line containing `form_tools.HEAL_FAIL_STATUS` plus
   screenshot path; generation failures (`FIELD_SET_FAILED`, `FIELD_SET_FAILED_STUDENTS`, `EMPTY_ROSTER_SKIP`,
   `FAILED_STALE_ROSTER`) → red log lines in the pane; final summary shows `BULK_RESULT: CHECK FAILURES`. No failure
   path is silent; none of these strings are re-created as literals — use `form_tools` / `parallel_runner` tokens
   and the records' `status` values.
4. Do not infer heal from the absence of errors; only `on_retry` or `rec["healed"]`.

---

## 6. `--plain` / non-TTY routing inside `sis_bulk.py`

Wrap the existing top-level body (`sis_bulk.py:238-441`) into `def run_console() -> int` **without changing any
statement or print order** (the dry-run block at 126-159 stays at module level, exactly as now), then:

```python
# sis_bulk.py — additive, near the top after the imports and constants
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
        return "plain"                       # env-scripted runs stay untouched (sis_bulk.py:271)
    try:
        interactive = bool(sys.stdout.isatty())
    except Exception:
        interactive = False
    return "tui" if interactive else "plain"

if __name__ == "__main__":
    if route_mode() == "tui":
        import tui.app                      # lazy: --plain never imports Textual
        sys.exit(tui.app.run_tui())
    run_console()
```

Rules and consequences:
- `--plain` **wins over everything**; `--tui` forces the TUI (and fails fast with a clear message if
  `sys.stdout.isatty()` is False or the import fails — print to stderr, exit code 2).
- `SIS_DRY_RUN` set → plain, always. This keeps the existing dry-run smoke gates valid for the frozen exe and for
  the source entry, and preserves the "DRY RUN …" lines verbatim.
- `SIS_TARGETS` non-empty → plain (env-scripted parity: `SIS_STUDENTS`, `SIS_REPORT_TYPE`, `SIS_ASSESSMENT_SCOPE`,
  `SIS_MODE`, `SIS_PARALLEL`, `SIS_NO_PDF`, `SIS_BROWSER` all behave as today via `run_console`).
  In TUI mode the same env vars still act as **defaults** (term, title, report type, scope, workers, no-pdf, browser);
  `SIS_STUDENTS` tokens are only meaningful on the plain path.
- Piped stdin/redirected stdout → non-TTY → plain; this preserves the documented piped usage in `README.md:221`
  (e.g. `printf '1\n9\n1\n\nY\n' | RC_Extractor.exe`).
- `if __name__ == "__main__":` is true in source (`python sis_bulk.py`), in the frozen onefile exe, and false on
  import (so `tui/adapters.py` buildable to `import sis_bulk` without side effects beyond the LOG fence).
- `run_console` returns `None` (it calls `sys.exit` on fatal paths exactly as today); wrap in `sys.exit(run_console())`
  only if you return an int — keep the existing `sys.exit(4/6)` calls inside for identical exit codes.

---

## 7. PyInstaller / `SIS.spec`

Current spec: `SIS.spec:1-45`; `collect_all('playwright')` at lines 7-8; `Analysis(['sis_bulk.py'])` at 12;
`EXE(..., name='RC_Extractor', console=True, upx=True)` at 26-45. Current exe: `dist-onefile/RC_Extractor.exe`,
**54,802,947 bytes** (measured 2026-12-17). README build lines: `README.md:198-200`.

Change `SIS.spec` (additions only):

```python
for pkg in ("textual", "rich", "markdown_it", "mdit_py_plugins", "linkify_it",
            "platformdirs", "pygments"):
    tmp_ret = collect_all(pkg)
    datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
```
- `textual==8.2.8` hard-depends on `markdown-it-py[linkify]`, `mdit-py-plugins`, `platformdirs`, `pygments`,
  `rich>=14.2.0` (METADATA observed in the probe). `collect_all` covers the package plus submodules and data files
  (`textual/tree-sitter/**/*.scm` ships inside the wheel; harmless to include, size ~small).
- No data files are needed for the TUI itself because CSS is a Python string (section 2). No `tui.tcss`.
- `tui.app` is imported lazily inside `main`; PyInstaller's bytecode scan still finds it. Verify after the build
  (step 10) that the frozen exe actually starts the TUI: the dry-run gates only exercise plain, so add a manual
  check with the frozen exe in an interactive console (`SIS_DRY_RUN` unset) — cannot be done offline; mark it
  "manual, requires the human and the site" and do **not** make it an offline gate.

Build command (workpath in scratch so project `build/` and `dist/` stay untouched; `distpath` stays the existing
`dist-onefile` so the deliverable exe path is unchanged):

```bash
cd /c/Users/soeng/Documents/Projects/sis-report-cards
.venv/Scripts/python.exe -m PyInstaller SIS.spec --noconfirm \
  --distpath "C:/Users/soeng/Documents/Projects/sis-report-cards/dist-onefile" \
  --workpath "C:/Users/soeng/AppData/Local/hermes/profiles/eli/cache/scratch/sis_pyi_work_20261217_tui"
```
Then record `ls -la dist-onefile/RC_Extractor.exe` into the gate log. Expected size growth: textual (6.7 MB) + rich
(2.3 MB) + pygments (5.3 MB) + markdown-it/mdit/linkify/platformdirs (~1 MB) uncompressed ≈ 15 MB, compressed into the
PYZ; expect roughly **60–65 MB** (from 54.80 MB). Size growth is informational, not a gate; only a missing exe or a
non-zero dry-run exit fails. UPX remains as is (`upx=True` must not be changed for this task).

Note: PyInstaller 6.22.3 is installed in `.venv`; the venv is Python 3.14.5 and this spec already builds there.
`dist/`, `build/`, `dist-onefile/SIS.exe`, and the zips in the project root must not be modified; only
`dist-onefile/RC_Extractor.exe` is rewritten by the build.

---

## 8. Dependency pin

- Latest stable Textual as of 2026-12-17: **8.2.8** (PyPI upload 2026-06-30; `Requires-Python >=3.9,<4.0`).
- Verified locally with the venv's **Python 3.14.5**: `textual 8.2.8` + `rich 15.0.0` import, `App.run_test()` pilot,
  `SelectionList`, `RichLog(markup=False)`, thread `post_message`, and a `threading.Event` ESC handler all worked in
  a scratch probe (scratch `textual_probe/`). `rich 15.0.0` satisfies `rich>=14.2.0`.
- Create `requirements-tui.txt` (root) with exact pins (direct + observed transitive versions):
  ```
  textual==8.2.8
  rich==15.0.0
  markdown-it-py==4.4.0
  mdit-py-plugins==0.8.0
  linkify-it-py==2.2.1
  platformdirs==4.15.1
  pygments==2.21.0
  typing-extensions==4.16.0
  ```
- Install (builder does the real install; `.venv` currently has no textual/rich):
  ```bash
  cd /c/Users/soeng/Documents/Projects/sis-report-cards
  uv pip install --python .venv/Scripts/python.exe -r requirements-tui.txt
  ```
  Gate: `.venv/Scripts/python.exe -c "import textual, rich; print(textual.__version__)"` → `8.2.8`.

---

## 9. Test plan (offline only; never call the live site)

### 9.1 Baseline harnesses (rerun at steps 1, 3, 4, 11)
```bash
cd /c/Users/soeng/AppData/Local/hermes/profiles/eli/cache/scratch
/c/Users/soeng/Documents/Projects/sis-report-cards/.venv/Scripts/python.exe sis_loading_roster_harness_20261217.py
# expect final line: "== 25/25 checks passed =="  (exit 0)
/c/Users/soeng/Documents/Projects/sis-report-cards/.venv/Scripts/python.exe sis_parallel_formfix_harness_20261216.py
# expect final line: "== A/B form-fix harness: 25 passed, 0 failed =="  (exit 0)
```
Observed baseline 2026-12-17 in this run: harness 1 `== 25/25 checks passed ==`, harness 2 `== A/B form-fix harness: 25
passed, 0 failed ==`. Both harnesses insert `PROJ` on `sys.path` and load the live `parallel_runner.py`/`sis_select.py`
(`harness:42-43`, `harness2:30-46`); no browser-rev issue was observed in these runs (the harnesses use their local
fixture / virtual clock; harness 1's fixture page was served locally). Record observed head/tail lines into
`scratch/tui_baseline_20261217/` at step 1.

### 9.2 New tests — `tests/test_tui.py` (stdlib `unittest`; no pytest dependency)

Run: `.venv/Scripts/python.exe -m unittest discover -s tests -v` (from the project root). Pilot tests use
`asyncio.run(scenario())` with `async with app.run_test(size=(120, 40)) as pilot:` and `tests/fake_bridge.py`
(`class FakeBridge`: same methods as `BrowserBridge`, records `submit(job, fn)` calls, lets the test `deliver(job,
name, payload)` by calling `app.post_message(BridgeEvent(...))` and `app.post_message(ConsoleWrite(text))`).

| # | Test | Assertions |
|---|---|---|
| T1 | `test_route_mode` | `route_mode(["--plain"])` == plain even with a TTY; `["--tui"]` == tui; `SIS_TARGETS=9A` → plain; `SIS_DRY_RUN=1` → plain; monkeypatched `sys.stdout.isatty()` False → plain, True → tui |
| T2 | `test_setup_defaults` | fake inventory (classes 9A/9B/10C incl. Khmer names; live_types `[("Detailed","D"),("Basic","B")]`; controls sample); screen after Connect→InventoryReady is `SetupScreen`; mode preset class; `rtype` preselects Basic; `scope` preselects Keep site defaults; term input `"1"`; title `"Term 1 Report Card"` |
| T3 | `test_setup_validation` | term `"abc"` → stays on Setup, warn non-empty; term `"2"` re-derives title only when untouched; scope Other with empty input → warn; override with `SIS_REPORT_TYPE=nope` + `SIS_ASSESSMENT_SCOPE=sf` → defaults resolve via env helpers |
| T4 | `test_class_picker_badges` | Classes screen options == len(classes) sorted by (grade,label); `space` toggles; `a` selects all, `n` none; set `app.rosters[cid]=healed` and refresh → prompt contains `▲` and style `#d19a00`; failed prompt contains `✗` |
| T5 | `test_student_flow` | mode student → Classes enter → StudentScreen issues one `JOB_ROSTER` per unloaded target in order; delivering rows (with Khmer names) fills list grouped under disabled headers; grade filter `"9"` hides 10C header; selecting 2 students and `enter` posts `RunScreen` with `cfg.students` shape `{label: [(sid,name),…]}`; failed class blocks `enter` with warn; `r` re-submits the failed roster |
| T6 | `test_run_stage_bar_mirror` | Run (class mode) delivers fanout → `#status` contains "Starting workers"/"page(s)"; class-start → commit line contains `✓ Starting workers - first class 9A - generating`; 2 class-done events → html Bar advance lines; after finish, RichLog line count equals number of distinct committed lines (no line twice), `#status` empty; `BULK_OK_CLASSES=2/2` present once |
| T7 | `test_healed_visible` | class-done rec with `healed=True` → `app.rosters[cid].status == "healed"`, summary/roster badge amber, log contains amber `STUDENT_LIST_NOT_AUTOLOADED` line; a rec `status="FIELD_SET_FAILED"` produces a red line |
| T8 | `test_escape_cancel` | during running, `escape` → `bridge.cancel_event` set, amber "Cancellation requested" line; delivering run done with remaining `NOT_PROCESSED` → `finish` NOT submitted, `bulk_result.json` written (temp dir), summary contains "Cancelled" and `BULK_RESULT: CHECK FAILURES`; after finish, `escape` exits with 0 |
| T9 | `test_mirror_stream` | `StageLine("Loading roster 9A", out=MirrorStream)` start → one replace; renote → replace; finish → replace("") then one commit `✓ Loading roster 9A - 23 student(s) (…)`; `Bar` advance → replace; no commit until finish |
| T10 | `test_khmer_cells_no_markup` | `fit_cells("សុខ ដារា សុខ ដារា", 10)` returns cell width ≤ 10 using `cell_len`; `log_text("[9A] Sok")` has `plain == "[9A] Sok"` (no markup parsing); `student_prompt` Text contains the name literally |
| T11 | `test_cancel_hook` | `parallel_runner._Worker` with a stub page (`wait_for_timeout` no-op), an overridden `process_class` yielding once, `queue=deque([("9A","601"),("9B","602")])`, `should_stop` that becomes True after the first class → `drive()` yields/returns with only `9A` in `results` and `9B` still queued; `run_classes` signature accepts `should_stop=` kwarg; `login_flow.reach_form` accepts `should_stop=` and returns False immediately when it is True |
| T12 | `test_connect_cancel` | ConnectScreen `escape` → `bridge.cancel()` + exit 0; `BridgeEvent(JOB_CONNECT, EV_FAIL, "timeout")` → shows retry hint and stays |

`tests/test_sis_pipeline.py` (offline, stdlib unittest): `test_finish_run_verdicts` — call `sis_pipeline.finish_run`
with `mode="class"`, two OK recs, stub `export_fn` returning `(results_dict, 0)`, temp dirs/result_path; assert
`say` lines exactly `["BULK_OK_CLASSES=2/2", "BULK_RESULT: ALL OK"]` and json on disk; second case with
`no_pdf=True` and `mode="student"` + `students={}` → no `SPLIT_CARDS` line; `test_build_opts_keys` asserts the key set
equals `{term,title,rtype,scope,html_dir,shot_dir,report_card_url,workers,known_rosters}`.

### 9.3 Dry-run smokes (from `C:/Windows`, exit 0 expected; this is the plain path by design)

```bash
cd /c/Windows
PY="C:/Users/soeng/Documents/Projects/sis-report-cards/.venv/Scripts/python.exe"
SRC="C:/Users/soeng/Documents/Projects/sis-report-cards/sis_bulk.py"
EXE="C:/Users/soeng/Documents/Projects/sis-report-cards/dist-onefile/RC_Extractor.exe"

SIS_DRY_RUN=1 SIS_MODE=class    "$PY" "$SRC" ; echo "source class  exit=$?"
SIS_DRY_RUN=1 SIS_MODE=student  "$PY" "$SRC" ; echo "source student exit=$?"
SIS_DRY_RUN=1 SIS_MODE=class    "$EXE"       ; echo "exe class      exit=$?"
SIS_DRY_RUN=1 SIS_MODE=student  "$EXE"       ; echo "exe student    exit=$?"
```
Expected: each prints the 62-char rule banner, `DRY RUN root/term/title/targets/mode/...` lines, `DRY RUN bars ...
SKIPPED`, then exit 0 (no browser). Also `"$PY" "$SRC" --plain` with `SIS_DRY_RUN=1` must give identical output; and
a non-TTY (piped) invocation without `SIS_DRY_RUN` must not import Textual: check
`SIS_DRY_RUN=1 "$PY" "$SRC"` output contains no ANSI escape (`grep -c $'\033' == 0`).

### 9.4 Per-step gate summary
See section 10 — each numbered step ends with its gate; **do not start a step until the previous gate passes**.

---

## 10. Ordered build steps

| Step | Action | Gate |
|---|---|---|
| 1 | Record baselines: run both harnesses, capture tail to `scratch/tui_baseline_20261217/h1.txt` / `h2.txt`; record `ls -la dist-onefile/RC_Extractor.exe`; run the four dry-run smokes (9.3) on the CURRENT exe and save outputs | h1 ends `== 25/25 checks passed ==`; h2 ends `== 25 passed, 0 failed ==`; 4 smokes exit 0; baseline files exist |
| 2 | Create `requirements-tui.txt`; `uv pip install --python .venv/Scripts/python.exe -r requirements-tui.txt`; verify | `import textual` prints `8.2.8`; `rich` 15.0.0; venv still runs both harnesses (rerun h1 only) |
| 3 | Create `sis_pipeline.py` (section 1.4); refactor `sis_bulk.py`: wrap 238-441 in `run_console()`, call `build_opts`/`bar_note`/`finish_run`, add `if __name__ == "__main__":` + `route_mode` (section 6, `--tui` branch may temporarily `SystemExit(2)` until step 7) | dry-run output from source diffed against step-1 capture is **empty** for class and student; h1 + h2 green; `python -m unittest tests.test_sis_pipeline` pass |
| 4 | Additive hooks: `parallel_runner._Worker`/`run_classes(..., should_stop=None)`; `login_flow.reach_form`/`wait_for_manual_signin`/`_poll_authed(..., should_stop=None)` (section 4.2) | h1 + h2 green again; `tests.test_tui.T11` passes |
| 5 | Add `tui/__init__.py`, `tui/state.py`, `tui/messages.py`, `tui/console_mirror.py`, `tui/widgets_badges.py` | `tests.test_tui.T9` (mirror) and `T10` (Khmer/no-markup) pass; `python -c "import tui.app"` not yet required |
| 6 | Add `tui/adapters.py` + `tui/bridge.py` (no Playwright calls at import; tokens from `form_tools`) | import test: `.venv/Scripts/python.exe -c "import tui.adapters, tui.bridge"` exits 0 with no browser process; h1 green |
| 7 | Add `tui/app.py`, `tui/screens_base.py`, `screens_connect.py`, `screens_setup.py`, `screens_classes.py`, `screens_students.py`, `screens_run.py`; real `--tui` branch in `route_mode`; `import tui.app` inside the guarded branch | `python -m unittest tests.test_tui` T1–T8, T12 pass with `FakeBridge`; dry-run smokes still exit 0 and output unchanged |
| 8 | Add `tests/fake_bridge.py` finalisation + `tests/__init__.py`; run full offline suite | `.venv/Scripts/python.exe -m unittest discover -s tests -v` → all pass (T1–T12 + pipeline tests), 0 fail |
| 9 | Update `SIS.spec` (section 7 `collect_all` loop) | `python -c "compile(open('SIS.spec').read(),'SIS.spec','exec')"` succeeds; nothing built yet |
| 10 | Build onefile exe with the section 7 command (workpath in scratch) | `dist-onefile/RC_Extractor.exe` exists; size recorded (~60–65 MB expected); `dist/` and `build/` mtimes unchanged; exe dry-run smokes (class + student, from `C:/Windows`) exit 0 |
| 11 | Full offline gate rerun after the exe rebuild: h1, h2, unittest suite, 4 dry-run smokes (source + frozen) from `C:/Windows`; save all output to `scratch/tui_gate_20261217/` | h1 `25/25`; h2 `25 passed, 0 failed`; unittest OK; all four smokes exit 0 |
| 12 | Docs: add a TUI section to `README.md` (screens, `--plain`, `$SIS_DRY_RUN` still console, new build command, `requirements-tui.txt`); do not touch `SIS_Export` docs | README diff limited to added section; gate log from step 11 saved |
| — | Manual (human, live site, **not** an offline gate): verify the frozen exe launches the TUI in a real console and completes one class-mode dry-ish selection without generating | recorded in the hand-off note, not blocking steps 1–12 |

Notes for the builder:
- Do not print anything to stdout in TUI mode except through Textual.
- Do not change `form_tools.py`, `sis_select.py`, `split_cards.py`, `html_to_pdf.py`, `browser_session.py`,
  `config.py`, `progress_bars.py` in this task. The only edits to existing modules are `sis_bulk.py` (steps 3, 7),
  `parallel_runner.py` and `login_flow.py` (step 4, additive kwargs only), `SIS.spec` (step 9), `README.md` (step 12).
- Keep `run_console()` statements and their order identical; the diff of dry-run output is the tripwire.

---

## 11. OPEN QUESTIONS (for the human; defaults assumed in this plan are marked)

1. **Student-mode roster loading placement.** The Student picker needs the live rosters, so in student mode
   `Loading roster CLASS ...` runs on the Student screen, not on the Run screen; the Run screen shows the same
   StageLine only when a target's roster is not cached (class mode always loads there). *Assumed: acceptable —
   same renderer, same strings, one screen earlier.*
2. **Class-mode roster prefetch enables the gated self-heal.** The TUI loads rosters for the selected classes before
   generation in **class mode too** (to populate `known_rosters` and show badges/`Loading roster` per the approved
   spec). In the rare "site never hydrates #students" case the console class-mode run (no `known_rosters`) would end
   `EMPTY_ROSTER_SKIP`; with prefetch the hardened generator self-heals and produces the card. That is an input
   difference to the hardened logic, not a code change. *Assumed: yes, prefetch in both modes.* If you want class
   mode bit-identical to the console in that failure case, the TUI must skip the prefetch in class mode (labels and
   badges then come from generation records only) — say so before step 5.
3. **ESC cancel epilogue.** *Assumed:* remaining classes become `NOT_PROCESSED`, the in-flight class finishes, and
   split/PDF export are skipped (only `bulk_result.json` + verdict lines are written); `ESC` never aborts mid-form.
4. **Student-mode failed roster blocks confirmation.** *Assumed:* `enter` is refused while any selected class badge
   is `failed` (press `r` to retry or go back and deselect), preserving `choose_students`' never-empty-selection
   invariant. If a "proceed with the classes that loaded" button is wanted instead, it needs an explicit deselect
   affordance on that screen.
5. **Env-scripted runs in an interactive terminal.** *Assumed:* `SIS_TARGETS` set → plain path always (never a
   pre-filled TUI). If scripted runs should open the TUI with classes pre-ticked instead, the routing rule in
   section 6 changes.
6. **Khmer shaping.** Terminals/Textual do not apply complex-script shaping; this plan only guarantees correct
   cell-width measurement/truncation (`cell_len`) and literal `[` rendering. *Assumed:* imperfect glyph joining in
   some fonts is acceptable; no transliteration or font bundling.
7. **`--help`.** *Assumed:* only `--plain` / `--tui` flags are recognised; no new help parser (unknown args are
   ignored, as today there is no argparse).
