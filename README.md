# sis-report-cards

Bulk-generates Term report cards for Paragon SIS (https://sis.paragonisc.edu.kh)
through the site's own UI, then verifies every generated file against the
**site's live roster**. Proven end-to-end on 2026-12-14: Term 1, grades 7–8,
7 classes, 111 students, all files verified (sections = roster, names match,
exact title).

There is deliberately **no local roster file**: student counts change
frequently and the site itself is the source of truth. Classes are captured
from the live dropdown at run time.

## Layout

```
sis_bulk.py            runner: manual sign-in in the browser window, then interactive menu (env overrides)
login_flow.py          manual sign-in wait + content-based auth detection (never touches credentials)
config.py              constants: BASE_URL, profile dir, page URLs, launch args, env parsing
browser_session.py     persistent-Edge-context helpers (channel="msedge", shared profile/)
sis_select.py          menu helpers: mode question, class/term/title selection, live-roster capture
split_cards.py         student mode: splits a combined class HTML into per-student card files
html_to_pdf.py         exports card HTML to PDF (headless Edge; inlines images; sibling rule outside downloads/)
verify_pdfs.py         checks each PDF: page/section counts, Khmer text layer, no mojibake, names
downloads/html/        output: <class code>_<Term N>.html combined files (e.g. 7A_Term 1.html;
                       legacy report_cards_*.html from older runs still pair up)
downloads/pdf/         output: matching <stem>.pdf exports (both created on demand)
<root>/<class>/<name>/ student mode only: per-student 9_Sok Sovikan_102286.html + sibling .pdf
logs/                  run logs + failure screenshots (created at runtime)
profile/               persistent Edge user-data dir holding the logged-in session
.venv/                 project virtualenv (uv-created; playwright inside)
SIS.spec               PyInstaller recipe for dist-onefile/RC_Extractor.exe (onefile build)
```

Everything is root-relative, so the folder stays movable. Only one process may
use `profile/` at a time — Edge locks the user-data dir.

## Running

Interactive (the normal way): run `sis_bulk.py` with a console attached (or
double-click `dist-onefile/RC_Extractor.exe`). The tool opens the Edge window:
if the saved profile session is still valid it continues automatically with
zero interaction; otherwise you are asked to **sign in manually once in that
window** — the terminal never asks for, and never sees, a username or password.
The menu's FIRST question picks the organisation mode: `1` class (the usual;
an empty answer also means class) or `2` student.

- **Class mode**: asks for grade/classes (`9`, `9A,10C`, classroom id, or
  `all`), term (1/2) and title. Combined cards land in
  `downloads/html/<class code>_<Term N>.html` — e.g. `7A_Term 1.html` — and
  every run exports a matching PDF into `downloads/pdf/` automatically
  (`SIS_NO_PDF=1` skips that step), e.g. `7A_Term 1.pdf`.
- **Student mode**: same class question first; the tool then captures each
  chosen class's live roster, prints it grouped and numbered (`7A (23):` then
  one `1. NAME (id)` line per student — numbering restarts per class), and
  accepts tokens: roster numbers, student ids, or `all` (comma/space
  separated). After the normal generate+verify of each combined file, it is
  split into per-student cards under the run root (`SIS_Export/` for the exe):
  one class folder, inside it one folder named by the stored spelling (spaces
  kept), containing the card html and a sibling pdf — e.g.
  `9A/Sok Sovikan/9_Sok Sovikan_102286.html` + `.pdf`. Splitting only adds
  copies: the combined files in `downloads/html/` are never modified.

Scripted (detached) run — no credentials exist anywhere in this tool. If the
saved session isn't valid the Edge window still opens for a manual sign-in, so
keep a visible console (or watch `logs/bulk_log.txt` for the prompt). `$P` =
wherever this folder lives on the current machine (the code derives every path
from `sis_bulk.py`'s own location):

```powershell
$P = 'C:\path\to\sis-report-cards'
Start-Process -FilePath "$P\.venv\Scripts\python.exe" `
  -ArgumentList "$P\sis_bulk.py" -WorkingDirectory $P
```

(Detached via PowerShell Start-Process; a foreground/child launch dies with the
session. Progress streams to `logs/bulk_log.txt`.)

Env vars (all optional; the menu prompts for whatever is missing):
`SIS_TARGETS` (grade, class labels or ids, comma-separated, or `all`),
`SIS_TERM` (`1`/`2`), `SIS_TITLE`, `SIS_BROWSER`,
`SIS_MODE` (`class` default | `student` — parity with menu question 1),
`SIS_STUDENTS` (student-mode tokens: per-class roster numbers, student ids or
`all`, comma/space separated; unset = interactive roster prompt),
`SIS_DRY_RUN=1` (print resolved config incl. mode + students, no browser).

## TUI (interactive console)

On a real interactive console (`stdout` is a TTY) `sis_bulk.py` / `RC_Extractor.exe` opens a Textual TUI
instead of the numbered console menu. `--plain` forces the old numbered menu; `--tui` forces the TUI (fails
with exit 2 when stdout is not a TTY). Routing order: `--plain`, then `--tui`, then `SIS_DRY_RUN` → plain
(unchanged dry-run output), then non-empty `SIS_TARGETS` → plain (env-scripted parity), then stdout isatty →
TUI, else plain. Piped/redirected runs and `SIS_DRY_RUN=1` stay byte-for-byte the console path.

Screens:

1. **Connect** — opens the browser and waits for manual sign-in, then loads the live form inventory (classes,
   report types, assessment controls). The tool never reads, asks for or types credentials. `r` retries after
   a timeout; `esc` cancels and exits.
2. **Setup** — class/student mode, term (`1`/`2` or the site's numeric code), title, live report type, and
   assessment scope (Keep site defaults / All / Summative-Formative only / + Attendance / Other field names).
   The same env vars act as defaults (`SIS_TERM`, `SIS_TITLE`, `SIS_REPORT_TYPE`, `SIS_ASSESSMENT_SCOPE`,
   `SIS_PARALLEL`).
3. **Classes** — multi-select picker with live-roster badges (`· pending` / `✓ loaded` / `▲ healed` /
   `✗ failed`); `space` toggles, `a` selects all, `n` clears, `enter` confirms, `esc` goes back.
4. **Students** (student mode) — students grouped by class under grade headers, with a grade filter input.
   Rosters load here; failed rosters block confirmation until retried with `r`.
5. **Run** — prefetches rosters, shows the live StageLine/Bar status, a scrolling log pane, and a final
   summary. `esc` requests cancellation between classes (the class in flight finishes; no split/PDF on cancel,
   but `bulk_result.json` and the verdict lines are still written); `esc` on a finished screen quits.

Self-heal stays visible: healed rosters get an amber `▲` badge/log line (`STUDENT_LIST_NOT_AUTOLOADED`), and
failures appear as red lines with the status token. The TUI calls the same pipeline modules as the console
(`sis_pipeline.py` holds the shared finish glue). TUI stack pins live in `requirements-tui.txt`
(`uv pip install --python .venv/Scripts/python.exe -r requirements-tui.txt`).

Build the onefile exe with the same spec (workpath in a scratch dir so the project's `build/` stays untouched):

```bash
.venv/Scripts/python.exe -m PyInstaller SIS.spec --noconfirm \
  --distpath dist-onefile \
  --workpath "C:/path/to/scratch/sis_pyi_work"
```

`SIS.spec` now collects `textual`, `rich`, `markdown_it`, `mdit_py_plugins`, `linkify_it`, `platformdirs`
and `pygments` in addition to `playwright`; expect roughly 60–65 MB (was ~54.8 MB).

## Moving to another device

The code is portable as-is (all paths derive from the folder). What is NOT
portable and must be redone on the new machine:

1. **`.venv/`** — venvs embed absolute interpreter paths; don't copy it. Recreate:
   `uv venv .venv && uv pip install --python .venv/Scripts/python.exe playwright`
   (requires Windows with Microsoft Edge installed, since Playwright uses
   `channel="msedge"`). Or skip Python entirely and copy the built `dist/`.
2. **`profile/`** — Chromium cookies are encrypted with Windows DPAPI tied to the
   user account, so a copied profile will NOT carry the logged-in session to
   another machine/account. Just leave `profile/` behind (or delete it). A cold
   start then shows the site's login form: **sign in manually once in the opened
   window** (any CAPTCHA too — the tool never reads, asks for or types
   credentials), and the fresh profile remembers the session for all later runs
   on that machine. Full moved-folder E2E was verified: fresh dir + new profile
   generated and verified a real report.
3. **`downloads/`** — copy if you want the existing report cards; nothing
   functionally depends on them.

Copy list: `sis_bulk.py`, `config.py`, `browser_session.py`, `sis_select.py`,
`form_tools.py`, `parallel_runner.py`, `progress_bars.py`, `split_cards.py`,
`html_to_pdf.py`, `verify_pdfs.py`, `login_flow.py`, `README.md`, `SIS.spec`
(+ optionally `downloads/` and the built `dist/`). Then recreate `.venv` and run — or just
copy `dist-onefile/RC_Extractor.exe` alone: it is self-contained and creates its own
`SIS_Export/` next to itself.

## PDF export

```powershell
.venv/Scripts/python.exe html_to_pdf.py      # card HTML in downloads/html -> downloads/pdf/*.pdf
                                              # (paths OUTSIDE downloads/, e.g. student-mode
                                              #  split cards, export to a sibling .pdf instead)
.venv/Scripts/python.exe verify_pdfs.py      # counts + Khmer text-layer + mojibake check
```

`html_to_pdf.py` prints each report through headless Edge (the same rendering
pipeline as the page's own "Print Report" button, which headless suppresses)
and fixes two things the raw SIS HTML needs first:

- **Charset** — the site's `/generate` HTML has no `<meta charset>`; loaded from
  `file://`, Chromium falls back to Windows-1252 and every Khmer teacher note
  turns into mojibake. The exporter prepends `<meta charset="utf-8">` and writes
  the temp copy with a UTF-8 BOM.
- **Images** — the logo (`/img/logo.png`) and each student photo
  (`/data/studentFiles/...`) are site-absolute paths that break under `file://`.
  The exporter re-fetches them once through the authenticated profile session
  and inlines them as base64 data URIs (112/112 inlined for the 7 classes).

Output is A4 with backgrounds on; the report's own `@media print` CSS hides the
print buttons. `verify_pdfs.py` exits non-zero if any PDF is missing Khmer that
its HTML has, carries mojibake, or lacks the first student name on page 1.

## How it works (and why it's built this way)

1. **Session**: warms via `/` until the authenticated app shell appears (cold
   redirect can take 20–50 s), detected by **content** markers
   (`#formReportProblem`/`#formReportCard`) or the `/app/` URL — never URL
   markers alone. An authenticated profile continues with zero interaction;
   otherwise the human signs in manually in the window (the tool never reads,
   asks for or types credentials) and detection resumes automatically within
   5 minutes. Then it waits for `#formReportCard` content before generating.
2. **Class selection**: after sign-in the runner captures the site's live
   classroom dropdown (label + id pairs) and presents a menu — pick by grade,
   type class labels (`9A,10C`), ids, or `all`. Form fields
   (`#classroom`, `#reportType=basic`, `#term`, title) are set through the
   page's own jQuery handlers.
3. **Generate**: clicks `#btnGenerageReportCard` (site typo, keep it) via
   `page.evaluate`; context routes capture `/pre-check` (13-char hex uid) and
   `/generate` (the full report HTML). Wait loops use `page.wait_for_timeout()`
   — plain `time.sleep()` starves Playwright's event pump and kills captures.
4. **Verify**: splits the HTML on `page-break` markers and checks each section's
   student id/name/grade/title against the roster captured from the site;
   per-class result lands in `logs/bulk_result.json`.
5. **Student split** (student mode only): the combined class file is re-read
   and cut at every `Student name ... #id ...` header — the same detection the
   verifier uses — so varying per-student page counts are fine. Each student's
   pages are re-joined behind the shared `<style>` head with the site's exact
   page-break markers, making every split file a complete standalone document
   (the trailing CDN beacon part is dropped). Nested PDFs use the exporter's
   sibling rule and the same authenticated image inlining. The split stage
   never rewrites `downloads/html/`; per-student status (incl. `pdf_ok`) is
   recorded under each class's `student_cards` in `logs/bulk_result.json`.

## Site facts

- Terms: `21` = Term 1 [2026-08-03 → 2026-12-19], `22` = Term 2 [2027-01-04 → 2027-05-29].
- Classroom ids (reference snapshot 2026-12-14): 680=7A, 681=7B, 682=7C,
  683=7INT, 684=8A, 685=8B, 686=8INT; grades 9–12: 687–703. The **live
  dropdown wins** — labels drift (e.g. `7INT` may appear as `7E`), which is
  exactly why nothing is cached locally.
- Report HTML sections are separated by `page-break` markers; section header
  format: `Student name <name> #<id> Grade <label> Title <title> Report ID <hex> Created At <ts>`.

## Requirements

- Windows + Microsoft Edge installed (default `channel="msedge"`; no
  `playwright install` needed — do NOT use a raw `chromium.launch()`, the
  bundled browser revision may be missing).
- Browser channel is switchable via env var `SIS_BROWSER`: `msedge` (default),
  `chrome` (needs system Google Chrome installed), or `bundled` (Playwright's
  Chromium; one-time `playwright install chromium`). Each channel keeps its own
  profile dir (`profile/`, `profile-chrome/`, `profile-chromium/`) so sessions
  never mix.
- `.venv` with playwright: `uv venv .venv && uv pip install --python .venv/Scripts/python.exe playwright`.

## Executable (RC_Extractor.exe)

**v2.1 (2026-12-19)** — TUI revisions R1–R3: visual polish, continuous flow (no Next button), arrow-key navigation + end-of-run "Extract again / Exit" choice.

A dependency-free build for machines with no Python/uv — Windows + Edge alone
suffices (Edge ships with Windows).

- Build (from the project root):
  1. `uv pip install --python .venv/Scripts/python.exe pyinstaller`
  2. `.venv/Scripts/python.exe -m PyInstaller SIS.spec --noconfirm --distpath dist-onefile`
  → one standalone `dist-onefile/RC_Extractor.exe` (~54 MB, no sibling files;
  the spec encodes onefile + collect-all playwright).
  Trade-off: it re-extracts to a temp folder on every launch (~2 s overhead
  measured) and packed exes draw more antivirus/SmartScreen scrutiny.
- Frozen exes are self-contained: wherever the exe sits, all run resources
  live under `<exe folder>/SIS_Export/` — `downloads/html/` + `downloads/pdf/`,
  `logs/`, `profile/` — created on first run. Copy the exe alone to any
  Windows + Edge machine and it works standalone. Source mode (`python
  sis_bulk.py`) still uses the project folder as before.
- PDF export is part of the default run: after the browser session closes,
  every class file saved that run is converted to a PDF in `downloads/pdf/`
  through headless Edge (same charset/image-inlining fixes as `html_to_pdf.py`);
  each class's result gains a `"pdf"` field in `logs/bulk_result.json`.
  Set `SIS_NO_PDF=1` to skip.
- Run: double-click `RC_Extractor.exe`. On a machine without a saved session you
  sign in manually once in the opened window (the tool never asks for a
  username/password); afterwards the menu lists the classes straight from the
  site's live dropdown. Nothing roster-related is bundled — the site IS the
  source of truth.
- Scripted runs without the menu: set env vars and call Python directly
  (`SIS_TARGETS="9" SIS_TERM=21 python sis_bulk.py`), or pipe answers into the
  exe (`printf '1\n9\n1\n\nY\n' | RC_Extractor.exe` under git-bash — mode,
  selection, term, title, proceed). Student mode scripted:
  `printf '2\n9A\n1,3 all\n1\n\nY\n' | RC_Extractor.exe`, or
  `SIS_MODE=student SIS_STUDENTS="1,3" ...` (tokens resolve against the live
  rosters; the roster view is still printed).
  `SIS_DRY_RUN=1` prints the resolved config incl. mode + student selection
  without touching the browser.
- Unsigned exe: SmartScreen/antivirus may warn on first run or on another
  machine — expected for self-built binaries; rebuild from source to verify.

## Troubleshooting

- *not authed after warm-up* / sign-in timeout → session expired, or the window
  wasn't signed in within 5 minutes; re-run and complete the manual sign-in as
  soon as the Edge window opens (evidence: `logs/bulk_log.txt`,
  `logs/screenshots/`, including `bulk_login_fail.png`).
- *class dropdown empty / menu can't list classes* → site session hiccup;
  re-run, or use scripted mode with explicit classroom ids (`SIS_TARGETS=680,684`).
- *profile busy / Edge won't start* → another process is using `profile/`;
  close it and retry.
