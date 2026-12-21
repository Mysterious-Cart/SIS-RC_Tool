# TUI POLISH — CHANGE ADDENDUM (2026-12-18)

This section supersedes earlier TUI design detail where they conflict.
Goal: make the RC_Extractor console feel like a friendly step-by-step guide
instead of a control panel. ZERO pipeline behavior changes.

## Absolute scope
Allowlist — ONLY these may change:
- tui/  (all screens, widgets, app.py, CSS/theme files)
- tests/test_tui.py  (structural updates only; never weaken behavioral assertions)

Forbidden — must stay byte-identical: sis_bulk.py, sis_pipeline.py,
parallel_runner.py, login_flow.py, form_tools.py, split_cards.py,
html_to_pdf.py, config.py, browser_session.py, sis_select.py,
verify_pdfs.py, progress_bars.py, SIS.spec, README.md.

Before the first edit: copy tui/ to .backup_tui_pre_polish/ at project root,
and record sha256 of every forbidden file in logs/tui_polish_report.md
(BEFORE table). Re-hash AFTER; they must match.

## UX decisions (decided — implement exactly, do not improvise)
1. Setup becomes a sequential stepper, ONE decision per screen:
   term -> title -> report type -> assessment scope. Header shows "Step X of Y".
   Each step shows only its own input plus hint. No multi-field walls.
2. Every input/choice gets a plain-English hint line directly beneath it:
   what it does + the default, max 12 words. Jargon ban in user-visible
   strings: no "rtype", no internal field names — write "Report type" etc.
3. Identical styled footer on every screen showing only the contextual keys
   (Back / Confirm / Quit as applicable). Quit hint only on final screens.
4. Run screen hierarchy, top to bottom:
   a. big current-step line, e.g. "Generating 7A ... step 2 of 3"
   b. dimmed list of upcoming steps
   c. scrolling log pane COLLAPSED by default; key "l" toggles it
   d. end-of-run summary CARD instead of a raw verdict wall, with rows:
      Classes OK n/n | PDFs exported n/n | Student cards split n/n | Files in: path
5. Self-heal signals preserved exactly (pending/loaded/healed/failed badges and
   status tokens), relocated to the per-class row in Classes screen; Run screen
   shows one aggregated line only.
6. Visual polish via CSS/theme tokens only: consistent spacing scale, brighter
   body text against dim chrome, accent color Paragon blue #4472C4 for primary
   actions and the active step. NO new Python dependencies. Textual stays
   pinned per requirements-tui.txt.
7. Student-mode roster prompt: grouped numbered list unchanged, plus hint line
   above the input: "Type numbers, IDs, or all - comma separated".

## VERIFY checklist (all must pass; capture output in logs/tui_polish_report.md)
1. Test battery green BEFORE editing (record baseline count), then AFTER:
   uv run --with-requirements requirements-tui.txt --with pytest python -m pytest tests/ -q
2. Smoke: construct the TUI App object via its exact import path without error;
   walk screens with a textual Pilot if cheap.
3. Screenshots of each screen state via textual pilot/snapshot saved to
   logs/tui_polish_shots/ (setup_step1.png, classes.png, students.png, run.png,
   summary.png, ...). Captures that should differ must byte-differ.
4. Forbidden-file integrity: sha256 BEFORE == AFTER for every file in the
   forbidden list; changes confined to allowlist (+ backup dir + logs).
5. Report a list of every user-visible copy string changed (manual review note).

## Operator execution notes
- Drive all edits through the opencode CLI (standing workflow); point its
  prompt at this addendum file. Do NOT hand-edit application code yourself.
- opencode model preference: OpenRouter deepseek/deepseek-v4.1-flash-1214.
  Find OPENROUTER_API_KEY in C:/Users/soeng/AppData/Local/hermes/profiles/eli/.env,
  else C:/Users/soeng/AppData/Local/hermes/profiles/programming/.env.
  Never echo the key value anywhere (logs, summary, transcript).
- Not a git repo: no commits anywhere. The backup copy is the safety net.
- Never run sis_bulk.py or RC_Extractor.exe (opens browsers / touches the live
  SIS site). Do NOT rebuild the PyInstaller exe - out of scope; user approves
  the look first. Do not start/stop any process that was not already started.
- The TUI does not render in captured non-TTY terminals: use textual's Pilot /
  snapshot machinery for visual checks, not a live terminal assumption.
- MSYS/git-bash pitfalls: pass native forward-slash paths (C:/...) to native
  tools; scratch under $TMPDIR only.
- Kill/retry rule: prolonged silence from opencode -> kill once, retry once,
  then report blocked with the verbatim error text.

## Reporting
- Full detail: logs/tui_polish_report.md
- Final chat summary: under 3 KB (transport kills bigger emissions)
- Digest: at most 10 lines, plain text, name the report path in it.