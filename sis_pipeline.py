"""Shared generation/export glue for the SIS report-card pipeline.

Both front-ends (the plain console in sis_bulk.py and the Textual TUI in tui/)
call these helpers so the post-selection finish sequence has a single source
of truth. Moved verbatim from sis_bulk.py (2026-12-17 TUI redesign).
"""
from __future__ import annotations

import json
import os

import progress_bars
import split_cards


def build_opts(term, title, rtype, scope, workers, known_rosters, html_dir, shot_dir,
               report_card_url) -> dict:
    """Exact 9-key opts dict consumed by parallel_runner.run_classes."""
    return {"term": term, "title": title, "rtype": rtype, "scope": scope,
            "html_dir": html_dir, "shot_dir": shot_dir,
            "report_card_url": report_card_url, "workers": workers,
            # 2026-12-17: rosters fetched LIVE at selection time - the gated
            # self-heal source when the site never hydrates #students on the
            # form page (empty in class mode -> v1.1.2 verdicts stand)
            "known_rosters": known_rosters}


def bar_note(label, rec) -> str:
    """Bar advance note for one finished class record (verbatim sis_bulk)."""
    if rec.get("file"):
        return f"{label} {progress_bars.human_bytes(rec.get('bytes', 0))}"
    return f"{label} {str(rec.get('status', '?'))[:24]}"


def write_results(results, result_path) -> None:
    """Write logs/bulk_result.json (ensure_ascii=False, indent=1)."""
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)


def cancel_epilogue(targets, results, log, say, result_path) -> dict:
    """Cancel semantics (plan 4.3): write result JSON + verdict lines only.

    No split and no PDF export when the user cancelled the run.
    """
    write_results(results, result_path)
    log("=== BULK RESULT ===")
    for k, v in results.items():
        log(k, json.dumps(v, ensure_ascii=False))
    n_ok = sum(1 for v in results.values() if v.get("status") == "OK")
    say(f"BULK_OK_CLASSES={n_ok}/{len(targets)}")
    say(f"BULK_RESULT: {'ALL OK' if n_ok == len(targets) else 'CHECK FAILURES'}")
    return {"n_ok": n_ok, "n_targets": len(targets), "split_records": {},
            "pdf_ran": False, "pdf_fail": 0, "cancelled": True}


def finish_run(targets, results, saved_paths, *, mode, students, html_dir, root, log, say,
               no_pdf=False, pdf_bar_factory=None, export_fn=None, result_path=None) -> dict:
    """Post-generation finish sequence: student split, PDF export, result JSON, verdicts.

    Moved verbatim from sis_bulk.py:366-440. `no_pdf` is computed by the caller.
    `pdf_bar_factory(n)` is called only when `saved_paths` is non-empty and
    `no_pdf` is False (None factory = no bar). `export_fn` defaults to
    html_to_pdf.export_files.
    """
    # --- Student mode: split each generated combined class file into per-student
    # card files under <root>/<class code>/<student name>/ (2026-12-16). Pure file
    # work after the session closed; the combined files in downloads/html are only
    # ever READ - splitting adds copies. --------
    split_records = {}          # label -> [per-student record dicts]
    if mode == "student" and students:
        for label, _cid in targets:
            rec = results.get(label) or {}
            fn = rec.get("file")
            sel = students.get(label) or []
            if not sel:
                log(f"split {label}: no students selected - skipped")
                continue
            src = os.path.join(html_dir, fn) if fn else ""
            if not fn or not os.path.exists(src):
                log(f"split {label}: skipped (no combined html; status={rec.get('status')})")
                continue
            try:
                srecs = split_cards.split_class(src, label, sel, root, log=log)
            except Exception as e:
                rec["split_error"] = repr(e)[:200]
                log(f"!! split {label} failed: {e!r:.200}")
                continue
            split_records[label] = srecs
            rec["student_cards"] = srecs
            saved_paths.extend(s["html"] for s in srecs if s.get("status") == "OK")

    # --- PDF export (default on; SIS_NO_PDF=1 skips). The headed session is closed
    # first: the exporter opens its own headless context on the same profile.
    pdf_ran = False
    pdf_fail = 0
    if no_pdf:
        log("SIS_NO_PDF set -> skipping PDF export")
    elif saved_paths:
        log(f"exporting {len(saved_paths)} file(s) to PDF ...")
        if export_fn is None:
            import html_to_pdf
            export_fn = html_to_pdf.export_files
        pdf_ran = True
        pdf_bar = pdf_bar_factory(len(saved_paths)) if pdf_bar_factory else None

        def _pdf_progress(_i, _total, name, ok):
            if pdf_bar is not None:
                pdf_bar.advance(note=f"{name[:28]} {'ok' if ok else 'FAIL'}")

        pdf_res, pdf_fail = export_fn(saved_paths, log=log, progress=_pdf_progress)
        for rec in results.values():
            fn = rec.get("file")
            r = pdf_res.get(fn) if fn else None
            rec["pdf"] = os.path.basename(r["pdf"]) if r and r.get("status") == "OK" else None
        # per-student split status: sibling rule -> the expected .pdf sits next to its .html
        for srecs in split_records.values():
            for s in srecs:
                if s.get("status") == "OK":
                    s["pdf_ok"] = os.path.exists(s.get("pdf_expected", ""))
        log(f"PDF export: {len(saved_paths) - pdf_fail}/{len(saved_paths)} ok")
        if pdf_bar is not None:
            pdf_bar.finish(ok=(pdf_fail == 0),
                           note=f"{len(saved_paths) - pdf_fail}/{len(saved_paths)} converted"
                           if pdf_fail else "")
    else:
        log("nothing saved this run -> nothing to export")

    if result_path is None:
        result_path = os.path.join(root, "logs", "bulk_result.json")
    write_results(results, result_path)
    log("=== BULK RESULT ===")
    for k, v in results.items():
        log(k, json.dumps(v, ensure_ascii=False))   # per-class detail: FILE only (console = bars + verdicts)
    n_ok = sum(1 for v in results.values() if v.get("status") == "OK")
    say(f"BULK_OK_CLASSES={n_ok}/{len(targets)}")
    if split_records:
        okh = sum(1 for rs in split_records.values() for s in rs if s.get("status") == "OK")
        if pdf_ran:
            okp = sum(1 for rs in split_records.values() for s in rs if s.get("pdf_ok"))
            say(f"SPLIT_CARDS={okh} html | PDF_OK={okp}")
        else:
            say(f"SPLIT_CARDS={okh} html (no pdf export this run)")
    say(f"BULK_RESULT: {'ALL OK' if n_ok == len(targets) else 'CHECK FAILURES'}")
    return {"n_ok": n_ok, "n_targets": len(targets), "split_records": split_records,
            "pdf_ran": pdf_ran, "pdf_fail": pdf_fail}
