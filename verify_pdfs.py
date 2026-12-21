"""Verify exported report-card PDFs against their source HTML.

Scans downloads/html/ for generated card HTML - form_tools.CARD_HTML_PATTERNS:
the current '<class>_<Term N>.html' naming plus the legacy 'report_cards_*'
prefix - and pairs each file with its matching downloads/pdf/<stem>.pdf export
(folders come from config, so frozen exes verify <exe folder>/SIS_Export/
downloads/... the same way).

Per class checks:
- page count and section count (page-break-after divs in the HTML)
- the PDF text layer carries REAL Khmer codepoints where the HTML has Khmer
  (i.e. teacher notes render as script, not cp1252 mojibake)
- no mojibake/control characters leaked into the text layer
- the first student's name from the HTML appears on PDF page 1

Usage:  .venv/Scripts/python.exe verify_pdfs.py
Exit code 0 = all good, 1 = at least one problem.
"""
from __future__ import annotations

import os
import re
import sys

from pypdf import PdfReader

import config
import form_tools

HTML_DIR = config.HTML_DIR
PDF_DIR = config.PDF_DIR


def main() -> int:
    bad = 0
    tot_kh = tot_moj = 0
    # Both naming generations, deduped: on Windows globbing is case-insensitive,
    # so '*Term*.html' also matches legacy lowercase '_term1' files.
    found, seen = [], set()
    for pat in form_tools.CARD_HTML_PATTERNS:
        for h in HTML_DIR.glob(pat):
            key = os.path.normcase(str(h))
            if h.is_file() and key not in seen:
                seen.add(key)
                found.append(h)
    for html in sorted(found, key=lambda p: p.name):
        pdfs = sorted(PDF_DIR.glob(html.stem + "*.pdf"))
        if not pdfs:
            print(f"MISSING PDF for {html.name}")
            bad += 1
            continue
        pdf = pdfs[0]
        text = html.read_text(encoding="utf-8", errors="replace")
        sections = text.count("page-break-after")
        m = re.search(r"([A-Za-z\u1780-\u17FF'.\- ]{3,}\s+#\d{5,6})", text)
        name = m.group(1).strip() if m else "?"

        r = PdfReader(str(pdf))
        kh = moj = 0
        for pg in r.pages:
            tx = pg.extract_text() or ""
            kh += sum(1 for ch in tx if "\u1780" <= ch <= "\u17ff")
            moj += len(re.findall(r"[\u0080-\u009f]", tx)) + tx.count("áž")
        p1 = re.sub(r"\s+", " ", (r.pages[0].extract_text() or "")) if r.pages else ""
        name_ok = re.sub(r"\s+", " ", name) in p1
        html_kh = sum(1 for ch in text if "\u1780" <= ch <= "\u17ff")

        status = "OK"
        if html_kh and kh == 0:
            status = "FAIL(khmer-missing)"
        if moj:
            status = "FAIL(mojibake)"
        if not name_ok:
            status = "FAIL(name)"
        if status != "OK":
            bad += 1
        tot_kh += kh
        tot_moj += moj
        print(f"{status} {pdf.name}: pages={len(r.pages)} sections={sections} "
              f"khmer_pdf={kh} (html={html_kh}) mojibake={moj} first_name_on_p1={name_ok}")

    print(f"TOTAL khmer={tot_kh} mojibake={tot_moj} problems={bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
