# TUI Polish - Revision R2: Continuous Flow (remove the Next button)

User feedback 2026-12-18 (verbatim): "I don't like the next button, can we make it continouse like show up the next prompt after another"

Read together with TUI_POLISH_CHANGE_ADDENDUM.md - same allowlist (tui/*.py + tests/test_tui.py only), same safety rules, same style theme. R2 changes ONLY the advance mechanic.

## Changes
1. Remove the visible "Next" button from every wizard step.
2. Choice steps (radio/select): choosing an option commits it IMMEDIATELY and shows the next prompt - no second confirm action.
   - Keyboard: Up/Down move the highlight, Enter commits the highlighted option and advances.
   - Mouse: clicking/tapping an option commits it and advances.
3. Text-input steps: unchanged - Enter submits and advances (already continuous).
4. Back affordance: keep whatever back mechanism exists from R1; do NOT add new global keys. If no back mechanism exists, leave it that way this round.
5. Footer hints must match the real interaction after the change (plain English, e.g. wording like "Up/Down choose - Enter continues" on choice steps); exact wording free, no jargon.
6. Step counter ("Step X of 5"), hint lines, theme/colors: unchanged from R1.

## Verification (independent, same rigor as R1)
- pytest battery green after edits (uv run --with-requirements requirements-tui.txt --with pytest python -m pytest tests/ -q). Update affected test_tui.py tests structurally; never weaken assertions.
- App-object smoke construct (ExtractApp()) OK.
- Pilot walk proving auto-advance: capture a PNG immediately BEFORE committing an option and one AFTER pressing Enter/click - the "after" shot must show the NEXT prompt already visible with no Next button anywhere. Save all new captures to logs/tui_polish_shots_r2/ (separate dir; do not overwrite R1 shots).
- sha256 re-check of all forbidden-list files BEFORE vs AFTER (report both tables).
- List every user-visible copy string changed.

## Report + safety
- Full report: logs/tui_polish_report_r2.md. Implementation ONLY via opencode CLI non-interactive runs (never hand-edit application code); kill once, retry once, then blocked with verbatim error text.
- HARD SAFETY (unchanged): never run sis_bulk.py or RC_Extractor.exe; no browser/SIS site access; no PyInstaller rebuilds; no starting/stopping foreign processes; no git commits.
- Backup current tui/ to .backup_tui_pre_r2/ before editing.