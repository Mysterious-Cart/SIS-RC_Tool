# TUI Polish - Revision R3: Arrow navigation + end-of-run choice

User feedback 2026-12-18 (verbatim): "Can you make go back with arrow key instead and, forward arrow or enter to move forward and at the end don't close. Make it ask exit or Extract Again"
Clarified by user: "Extract Again" = go back to Step 1 and re-answer term/class/title (pick a fresh batch).

Read together with TUI_POLISH_CHANGE_R2.md and TUI_POLISH_CHANGE_ADDENDUM.md - same allowlist (tui/*.py + tests/test_tui.py ONLY), same safety rules, same verification rigor, R2 continuous flow (no buttons) stays.

## Changes
1. Wizard navigation by arrows (tui/screens_setup.py):
   - LEFT arrow = back one step. Use priority bindings so it also fires while a text input is focused; consequence (accepted per user instruction): cursor left/right inside text fields is superseded - Backspace/Home/End/Delete still edit text.
   - RIGHT arrow or Enter = commit/advance (choice steps: commit highlighted option; text steps: submit the value).
   - Up/Down keep moving the highlight on choice steps.
   - Esc bindings stay exactly as they are now as a fallback (back on steps 2+, exit on step 1). No regression.
   - Footer hints updated to lead with arrows, plain English, e.g. "(Left) Back - (Up/Down) choose - (Right/Enter) continues" on choice steps and "(Left) Back - Enter submit" on text steps; keep the existing footer component/style.
2. Classes + students screens: add Left = back (alias of existing Esc-back) and Right = confirm (alias of existing Enter-confirm). Do not remove or change any existing keys (space toggles, A all, N none, etc.).
3. End-of-run choice (tui/screens_run.py): when the run finishes and the summary card shows, the app must NOT exit or sit silently waiting for Esc. Present a "What next?" choice with exactly two options, styled like the wizard's radio choices: "Extract again" and "Exit".
   - Up/Down + Enter commits (Right arrow also commits the highlighted option; Left does nothing here).
   - Extract again -> fresh setup wizard at Step 1 with DEFAULT values (do NOT prefill the previous run's answers - user re-answers), then the normal classes/students selection flow.
   - Exit -> clean app exit.
   - On the finished screen Esc = same as choosing Exit; Ctrl+Q remains hard quit everywhere.
   - During an ACTIVE run Esc stays Cancel - untouched. Connect screen unchanged (Esc Quit / R retry).
4. Tests: update tests/test_tui.py structurally - add coverage for: left-arrow back preserves the step's current answers; right-arrow advances a choice step; finished run shows the two-option prompt and does not exit by itself; Extract again lands on setup Step 1 with fresh defaults; Exit closes the app. Never weaken existing assertions (baseline 19 tests must still pass or be deliberately re-expressed).

## Verification (independent)
- pytest green BEFORE and AFTER: uv run --with-requirements requirements-tui.txt --with pytest python -m pytest tests/ -q from project root; record baseline count.
- ExtractApp() smoke construct OK.
- Pilot walk captures saved to logs/tui_polish_shots_r3/ (do NOT overwrite r1/r2 dirs):
  (a) step 2 -> press Left -> back on Step 1 with previous answers still visible;
  (b) a choice step -> press Right -> next prompt shown, no button anywhere;
  (c) the finished-run screen showing the "Extract again / Exit" choice (app still open);
  (d) after choosing Extract again -> setup Step 1 with DEFAULT (unprefilled) values.
- sha256 of every forbidden-list file in logs/tui_polish_report_r3.md BEFORE and AFTER tables; list every user-visible copy string changed.
- Copy current tui/ to .backup_tui_pre_r3/ before editing.

## Implementation + safety (unchanged from R2)
- Implement ONLY via opencode CLI non-interactive runs (working invocation pattern in logs/tui_polish_opencode_r2_run1.log). Model preference: local qwen4/qwen4-35b-a3b at http://127.0.0.1:8819/v1 after a /v1/models health check; fallback OpenRouter deepseek/deepseek-v4.1-flash-1214 (key from the profile .env files, never echoed); note in the report which model actually ran opencode.
- opencode unavailable or run fails: kill once, retry once, then report blocked with verbatim error text - never hand-edit application code yourself.
- HARD SAFETY: never run sis_bulk.py or RC_Extractor.exe; no browser/SIS site access; no PyInstaller rebuilds; do not start or stop processes you did not find started; no git commits (not a repo).
- Final chat summary under 3 KB; end with a plain-text digest of at most 10 lines naming the report path.