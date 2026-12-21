"""Thin adapters that CALL the existing pipeline modules from the TUI.

Pure functions; every Playwright call MUST run on the bridge thread
(tui.bridge.BrowserBridge). Nothing here launches a browser at import time.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import browser_session
import config
import form_tools
import login_flow
import parallel_runner
import sis_pipeline
import sis_select
from tui.state import Inventory

ROOT = str(config.PROJECT_ROOT)
SCRATCH = os.path.join(ROOT, "logs")
HTML_DIR = str(config.HTML_DIR)
DOWNLOADS_DIR = str(config.DOWNLOADS_DIR)


@dataclass
class Session:
    ctx: object
    page: object


def open_session(pw) -> Session:
    """Open the headed persistent context and pick the main page."""
    ctx = browser_session.open_context(pw, headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return Session(ctx=ctx, page=page)


def close_session(session: Session) -> None:
    """Best-effort close (used by bridge stop)."""
    try:
        browser_session.close_context(session.ctx)
    except Exception:
        pass


def job_connect(session, log, say, shot_dir, should_stop) -> tuple[bool, str]:
    """Manual sign-in via login_flow.reach_form; reason 'ok' | 'timeout'."""
    ok = login_flow.reach_form(session.page, log, say, shot_dir=shot_dir,
                               should_stop=should_stop)
    return bool(ok), ("ok" if ok else "timeout")


def job_inventory(session, log) -> Inventory:
    """Live form inventory: classes, report types, assessment controls."""
    page = session.page
    classes = sis_select.fetch_classes(page)
    live_types = form_tools.fetch_report_types(page)
    controls = form_tools.discover_assessment_controls(page, log=log)
    return Inventory(classes=classes, live_types=live_types, controls=controls)


def job_roster(session, cid, log, shot_dir, on_wait, on_retry) -> tuple[list, bool]:
    """One live roster via sis_select.fetch_roster; healed=True if on_retry fired."""
    fired = {"retry": False}

    def _retry():
        fired["retry"] = True
        if on_retry is not None:
            on_retry()

    rows = sis_select.fetch_roster(session.page, cid, log=log, shot_dir=shot_dir,
                                   on_wait=on_wait, on_retry=_retry)
    return list(rows or []), fired["retry"]


def setup_defaults(live_types, controls) -> dict:
    """Env-first Setup defaults resolved with the SAME pure helpers as the console.

    Returns {"term", "title", "report_type_label", "report_type_value", "scope"}.
    'term' is the Setup INPUT default ('1' for term code 21, '2' for 22, else raw).
    """
    raw_term = os.environ.get("SIS_TERM", "").strip() or "21"
    inv_term = {v: k for k, v in sis_select.TERM_CODES.items()}.get(raw_term, raw_term)
    title = os.environ.get("SIS_TITLE", "").strip() or "Term 1 Report Card"

    rt_spec = os.environ.get("SIS_REPORT_TYPE", "").strip()
    hit = None
    if live_types:
        hit = form_tools.resolve_report_type(rt_spec or "basic", live_types)
    rt_label, rt_value = (hit[0], hit[1]) if hit else (None, None)

    sc_spec = os.environ.get("SIS_ASSESSMENT_SCOPE", "").strip()
    scope = None
    if sc_spec:
        try:
            scope = form_tools.parse_scope_spec(sc_spec)
        except ValueError:
            scope = None
    return {"term": inv_term, "title": title,
            "report_type_label": rt_label, "report_type_value": rt_value,
            "scope": scope}


def job_run(session, cfg, log, say, stage, on_done, should_stop, shot_dir) -> tuple[dict, list]:
    """Apply scope, resolve workers, run parallel generation, always close ctx."""
    results = {}
    saved_paths = []
    try:
        if cfg.scope is not None:
            form_tools._log_scope_applied(
                form_tools.apply_assessment_scope(session.page, cfg.scope), log)
        workers = parallel_runner.parse_parallel(os.environ.get("SIS_PARALLEL", ""),
                                                 len(cfg.targets), log)
        try:
            cfg.workers = workers
        except Exception:
            pass
        opts = sis_pipeline.build_opts(cfg.term, cfg.title, cfg.report_type_value, cfg.scope,
                                       workers, cfg.known_rosters, HTML_DIR, shot_dir,
                                       config.REPORT_CARD_URL)
        results, saved_paths = parallel_runner.run_classes(
            session.ctx, session.page, cfg.targets, opts, log, say=say,
            on_done=on_done, stage=stage, should_stop=should_stop)
        return results, saved_paths
    finally:
        for pg in list(getattr(session.ctx, "pages", []) or []):
            if pg != session.page:
                try:
                    pg.close()
                except Exception:
                    pass
        browser_session.close_context(session.ctx)


def job_finish(targets, results, saved_paths, cfg, log, say, pdf_bar_factory,
               should_stop) -> dict:
    """Split + PDF + result JSON + verdicts via sis_pipeline (cancel-aware)."""
    result_path = os.path.join(SCRATCH, "bulk_result.json")
    if should_stop is not None and should_stop():
        return sis_pipeline.cancel_epilogue(targets, results, log, say, result_path)
    return sis_pipeline.finish_run(
        targets, results, saved_paths, mode=cfg.mode, students=cfg.students,
        html_dir=HTML_DIR, root=ROOT, log=log, say=say,
        no_pdf=bool(os.environ.get("SIS_NO_PDF")),
        pdf_bar_factory=pdf_bar_factory, result_path=result_path)
