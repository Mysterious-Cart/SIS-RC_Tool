"""Export generated report-card HTML files to PDF via headless Edge.

Two things the raw SIS HTML fragments need before they survive file:// printing:

1. CHARSET — the site's /generate HTML has NO <meta charset> (fragments start
   at <style>). Loaded from file://, Chromium guesses the Windows legacy
   default (cp1252) and every Khmer teacher note turns into mojibake
   (proven 2026-12-15: 7A pages rendered 'áž·áž™' garbage, 0 real Khmer code
   points in the PDF text layer). Fix: prepend <meta charset="utf-8"> and write
   the temp copy with a UTF-8 BOM — belt and braces.

2. IMAGES — the HTML references images with SITE-ABSOLUTE paths (/img/logo.png,
   /data/studentFiles/<id>/student_photo_*.jpg) that break under file:// URLs.
   Fix: fetch every referenced image ONCE through the authenticated persistent
   profile (ctx.request shares the logged-in cookies), inline each as a base64
   data URI into the temp copy.

Then print via page.pdf() — the same rendering pipeline as the page's own
"Print Report" button (window.print, which headless suppresses). The report's
own @media print CSS already hides the buttons.

Usage:  .venv/Scripts/python.exe html_to_pdf.py [glob-or-file ...]
Default: every generated card HTML in downloads/html (form_tools.
CARD_HTML_PATTERNS - the current '<class>_<Term N>.html' naming plus legacy
'report_cards_*') -> matching PDFs in downloads/pdf/. Inputs from OUTSIDE
downloads/ (ad-hoc CLI paths, student-mode split cards under ROOT/<class>/
<name>/) export to sibling .pdf files next to their input, keeping standalone
re-exports predictable.
"""
from __future__ import annotations

import base64
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import config
import browser_session
import form_tools

# src="/some/path" or src='/some/path' — site-absolute references only
IMG_RE = re.compile(r"""src=(["'])(/[^"']+)\1""")

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}

CHARSET_META = '<meta charset="utf-8">\n'

LOG_DIR = config.PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "pdf_export_log.txt"


def _expand(pattern: str) -> list[Path]:
    p = Path(pattern)
    if not p.is_absolute():
        p = config.PROJECT_ROOT / p
    if any(ch in str(p) for ch in "*?"):
        return sorted(x for x in p.parent.glob(p.name) if x.is_file())
    return [p] if p.is_file() else []


def find_inputs(argv: list[str]) -> list[Path]:
    # 2026-12-16 naming: default picks up BOTH '<class>_<Term N>.html' and the
    # legacy 'report_cards_*.html' prefix (single source: form_tools).
    pats = argv[1:] or [str(config.HTML_DIR / g) for g in form_tools.CARD_HTML_PATTERNS]
    files: list[Path] = []
    for pat in pats:
        for p in _expand(pat):
            if p.suffix.lower() == ".html" and p not in files:
                files.append(p)
    return files


def pdf_target(hp: Path) -> Path:
    """Where the PDF for one HTML input goes.

    Rule: inputs under DOWNLOADS_DIR export to PDF_DIR/<same stem>.pdf
    (downloads/html/x.html -> downloads/pdf/x.pdf); ad-hoc inputs from
    OUTSIDE downloads/ keep the classic sibling .pdf, so standalone
    re-exports of a stray file stay predictable. Student-mode split cards
    (<root>/<class code>/<name>/<grade>_<name>_<id>.html) live outside
    downloads/ and get their sibling .pdf in the same student folder.
    """
    try:
        hp.resolve().relative_to(config.DOWNLOADS_DIR.resolve())
    except ValueError:
        return hp.with_suffix(".pdf")
    return config.PDF_DIR / (hp.stem + ".pdf")


def collect_refs(html_paths: list[Path]) -> set[str]:
    refs: set[str] = set()
    for hp in html_paths:
        text = hp.read_text(encoding="utf-8", errors="replace")
        refs.update(m.group(2) for m in IMG_RE.finditer(text))
    return refs


def fetch_images(ctx, refs: set[str]) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """ref path -> data URI. Non-image/failed responses are reported, not fatal."""
    uris: dict[str, str] = {}
    failed: list[tuple[str, str]] = []
    for ref in sorted(refs):
        url = config.BASE_URL + ref
        try:
            resp = ctx.request.get(url, timeout=config.NAVIGATION_TIMEOUT_MS)
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if resp.ok and ctype.startswith("image/"):
                mime = MIME.get(os.path.splitext(ref)[1].lower()) or ctype
                uris[ref] = "data:%s;base64,%s" % (mime, base64.b64encode(resp.body()).decode())
            else:
                failed.append((ref, "HTTP %d content-type=%s" % (resp.status, ctype or "?")))
        except Exception as e:  # noqa: BLE001 - one bad image must not kill the batch
            failed.append((ref, repr(e)[:100]))
    return uris, failed


def convert_one(page, html_path: Path, pdf_path: Path, uris: dict[str, str]):
    """Rewrite image refs to data URIs + declare charset in a temp copy, then page.pdf() it."""
    text = html_path.read_text(encoding="utf-8", errors="replace")
    sections = text.count("page-break-after")
    inlined = 0
    missing: list[str] = []

    def sub(m):
        nonlocal inlined
        quote, ref = m.group(1), m.group(2)
        if ref in uris:
            inlined += 1
            return "src=%s%s%s" % (quote, uris[ref], quote)
        missing.append(ref)
        return m.group(0)

    text2 = CHARSET_META + IMG_RE.sub(sub, text)
    # utf-8-sig = UTF-8 with BOM: Chromium then never has to guess the encoding.
    tmpf = tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8-sig")
    try:
        tmpf.write(text2)
        tmpf.close()
        page.goto(Path(tmpf.name).as_uri(), wait_until="domcontentloaded", timeout=config.NAVIGATION_TIMEOUT_MS)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)  # Google Fonts @import
        except Exception:  # noqa: BLE001 - offline/slow fonts: fall back, still print
            pass
        page.wait_for_timeout(config.SETTLE_WAIT_MS)
        page.pdf(path=str(pdf_path), format="A4", print_background=True,
                 margin={"top": "8mm", "bottom": "8mm", "left": "6mm", "right": "6mm"})
    finally:
        try:
            os.unlink(tmpf.name)
        except OSError:
            pass
    return sections, inlined, sorted(set(missing))


def export_files(files, log=print, progress=None):
    """Convert the given HTML files to PDFs (placement: see pdf_target()).

    Inputs under downloads/ land in downloads/pdf/ with the same stem; any
    other input exports to a sibling .pdf. Opens its own headless persistent
    context — callers must not hold the profile open (Edge locks the
    user-data dir). Fetches every site-absolute image ref once through the
    authenticated session, then prints each file with one 15 s retry.
    Returns (results, failures); results maps the HTML basename ->
    {"status", "pdf", "sections", "inlined", "missing"} (or
    {"status": "FAIL", "error"}). progress(i, total, name, ok) is called after
    each file (drives sis_bulk's pdf bar); exceptions inside it are swallowed.
    Used by the CLI main() AND programmatically by sis_bulk.py after every run.
    """
    files = [Path(f) for f in files]
    results: dict[str, dict] = {}
    if not files:
        return results, 0
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_lines = ["[%s] pdf export: %d input(s)" % (time.strftime("%Y-%m-%d %H:%M:%S"), len(files))]

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = browser_session.open_context(p, headless=True)
        try:
            refs = collect_refs(files)
            log("fetching %d unique site-absolute image ref(s) via authenticated session..." % len(refs))
            uris, failed = fetch_images(ctx, refs)
            for ref, why in failed:
                msg = "WARN image NOT inlined: %s (%s)" % (ref, why)
                log(msg)
                log_lines.append(msg)
            log("inlined %d/%d images" % (len(uris), len(refs)))

            page = ctx.new_page()
            failures = 0
            for _fi, hp in enumerate(files, 1):
                pdf_path = pdf_target(hp)
                pdf_path.parent.mkdir(parents=True, exist_ok=True)
                msg = ""
                for attempt in (1, 2):
                    try:
                        sections, inlined, missing = convert_one(page, hp, pdf_path, uris)
                        size_mb = pdf_path.stat().st_size / 1e6
                        msg = ("OK %s -> %s (%.2f MB | %d sections | %d imgs inlined | %d missing refs)"
                               % (hp.name, pdf_path.name, size_mb, sections, inlined, len(missing)))
                        if missing:
                            msg += " missing=" + ",".join(missing[:5])
                        results[hp.name] = {"status": "OK", "pdf": str(pdf_path),
                                            "sections": sections, "inlined": inlined,
                                            "missing": sorted(set(missing))}
                        break
                    except Exception as e:  # noqa: BLE001 - retry once, then report
                        if attempt == 1:
                            retry_msg = "RETRY %s after %r" % (hp.name, e)
                            log(retry_msg)
                            log_lines.append(retry_msg)
                            time.sleep(15)
                        else:
                            failures += 1
                            msg = "FAIL %s: %r" % (hp.name, e)
                            results[hp.name] = {"status": "FAIL", "error": repr(e)[:200]}
                log(msg)
                log_lines.append(msg)
                if progress is not None:
                    try:
                        progress(_fi, len(files), hp.name,
                                 results.get(hp.name, {}).get("status") == "OK")
                    except Exception:
                        pass  # a broken progress bar must never kill the export
            page.close()
        finally:
            browser_session.close_context(ctx)

    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write("\n".join(log_lines) + "\n")
    return results, failures


def main(argv: list[str]) -> int:
    files = find_inputs(argv)
    if not files:
        print("no HTML inputs found (default: generated card HTML in downloads/html - "
              "'<class>_<Term N>.html' + legacy 'report_cards_*.html')")
        return 2
    _results, failures = export_files(files)
    print("done. log: %s" % LOG_FILE)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
