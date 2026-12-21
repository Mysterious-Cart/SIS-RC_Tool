"""Split a combined class report-card HTML into per-student card files.

Added 2026-12-16 with the student organisation mode (sis_select mode
question / SIS_MODE=student). The bulk runner saves ONE combined HTML per
class (all students' cards concatenated, separated by the site's exact
`<div style="page-break-after: always"></div>` markers - verified identical
for every occurrence in real files). Student mode asks which students the
user wants, and after the normal generate+verify of each combined file
splits it into standalone per-student documents:

    <run root>/<class code>/<student name>/<grade>_<student name>_<id>.html

- run root = config.PROJECT_ROOT (frozen exe: <exe folder>/SIS_Export; the
  sibling PDF comes from html_to_pdf.pdf_target's rule for inputs OUTSIDE
  downloads/, so sis_bulk can feed split paths into the same export_files()
  call - authenticated image inlining fetches site-absolute refs through
  ctx.request regardless of where the input file lives).
- <student name> keeps the site's stored spelling INCLUDING internal spaces;
  only characters Windows forbids in names are replaced (safe_component).
- <grade> = sis_select.grade_of(class label), e.g. '9' for 9A, '10' for 10B
  (a label without a leading digit falls back to the sanitised label).
- Every split repeats the combined file's head (the shared <style> block) and
  that student's own card pages re-joined with the exact markers, so each
  file is a COMPLETE standalone document - same styles/resources as the class
  file. The trailing Cloudflare beacon part after the last marker is dropped
  (form_tools.verify_file drops the chunk after the last marker too).
- The combined source file is only ever READ: splitting adds copies and never
  deletes or rewrites it.

Student boundaries are detected with form_tools.STUDENT_HEADER_RE on the
tag-stripped text of each marker-delimited part - the very same section logic
verify_file() uses - so per-student page counts may vary freely (16..19 pages
observed across classes) without any fixed stride being assumed.
"""
from __future__ import annotations

import os
import re

import form_tools
from sis_select import grade_of

# The site's exact page-break marker (437/437 occurrences identical in the
# real 2026-12-15 10A sample).
PAGE_BREAK = '<div style="page-break-after: always"></div>'

# Trailing analytics junk the CDN appends after the last marker.
_JUNK_RE = re.compile(r"cloudflareinsights|beacon\.min\.js", re.I)

# Windows reserved device names - a folder named like one is unreachable.
_RESERVED = ({"con", "prn", "aux", "nul"}
             | {f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)})


def safe_component(name, fallback="student"):
    """Filesystem-safe version of a stored spelling: internal spaces and all
    Unicode (Khmer included) are KEPT; only characters Windows forbids in
    names are replaced with a space, whitespace runs collapse, trailing dots
    (illegal on Windows) are trimmed and reserved device names get an
    underscore prefix. Never returns empty."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip()
    s = s.rstrip(".")
    if s.lower() in _RESERVED:
        s = "_" + s
    return s or fallback


def parse_combined(html_text):
    """Split a combined class HTML into (head, students).

    head     - everything before the first student card: the shared <style>
               block, cut right where that student's <title> starts. Anything
               anomalous ahead of the first header is prepended so no content
               is lost.
    students - [{"sid", "name", "grade", "title", "parts": [...]}] in document
               order; `parts` are the marker-delimited chunks of that student's
               card, re-joinable with PAGE_BREAK.

    Boundaries come from form_tools.STUDENT_HEADER_RE on cleaned text - the
    same detection verify_file() uses - so varying per-student page counts are
    fine. The final part is dropped only when it carries no header AND looks
    like the CDN beacon junk. Raises ValueError when no student header exists
    at all (not a combined card file).
    """
    parts = html_text.split(PAGE_BREAK)
    heads = [form_tools.STUDENT_HEADER_RE.search(form_tools.clean(p)) for p in parts]
    h0 = next((i for i, m in enumerate(heads) if m), None)
    if h0 is None:
        raise ValueError("no 'Student name ... #id ...' header found - "
                         "not a combined report-card file?")

    # Head extraction: the shared stylesheet sits in the first header part
    # ahead of that student's <title>; cut there so the head ends exactly
    # where card content begins. The cut remainder is written back into
    # parts[h0] so the first student's document does not duplicate it.
    region = parts[h0]
    k = region.find("<title>")
    if h0 == 0 and k != -1:
        head = region[:k]
        parts[h0] = region = region[k:]
    elif h0 == 0:
        head = ""  # cannot locate the head boundary: keep everything as content
    else:
        head = region
    if h0 > 0:  # anomalous content before the first header: keep it in head
        head = PAGE_BREAK.join(parts[:h0]) + PAGE_BREAK + head

    # Trailing drop: everything after the last marker is post-document material
    # on real files (the Cloudflare beacon script, or whitespace). Drop trailing
    # parts that carry no header AND are either junk-like or empty of text -
    # mirroring verify_file()'s "split(...)[ :-1]" semantics - so no stray
    # trailing marker (blank PDF page) can leak into the last student's file.
    end_idx = len(parts)
    while end_idx - 1 > h0:
        p = parts[end_idx - 1]
        if heads[end_idx - 1] is None and (
                not form_tools.clean(p).strip() or _JUNK_RE.search(p)):
            end_idx -= 1
        else:
            break
    body, used_heads = parts[:end_idx], heads[:end_idx]

    students, cur = [], None
    for idx in range(h0, len(body)):
        m = used_heads[idx]
        if m:
            cur = {"sid": m.group(2), "name": m.group(1).strip(),
                   "grade": m.group(3), "title": m.group(4).strip(),
                   "parts": [body[idx]]}
            students.append(cur)
        elif cur is not None:
            cur["parts"].append(body[idx])
    return head, students


def student_document(head, student):
    """Complete standalone HTML for one student: shared head + that student's
    card pages re-joined with the site's exact page-break markers. No trailing
    marker - a page-break after the last page would print a blank sheet."""
    return head + PAGE_BREAK.join(student["parts"])


def split_class(html_path, class_label, selected, out_root, log=None):
    """Write one standalone HTML per selected student of ONE class.

    selected  - [(sid, roster_name|None)] for this class; the roster spelling
                wins for folder/file names, falling back to the card-header
                name and then to 'student <sid>'. Duplicate sids collapse.
    Layout    - <out_root>/<class code>/<student name>/<grade>_<name>_<sid>.html
                (the PDF lands next to it via html_to_pdf's sibling rule).
    Never touches html_path itself - splitting only adds copies.

    Returns one record per selected student:
    {"sid", "name", "grade", "folder" (root-relative), "html", "pdf_expected",
     "status": OK | MISSING_IN_HTML}.
    """
    log = log or (lambda *a: None)
    with open(html_path, "r", encoding="utf-8", errors="replace", newline="") as f:
        text = f.read()
    head, students = parse_combined(text)

    by_sid = {}
    for s in students:
        if s["sid"] in by_sid:
            log(f"!! duplicate student id {s['sid']} in "
                f"{os.path.basename(html_path)} - keeping the first section")
            continue
        by_sid[s["sid"]] = s

    g = grade_of(class_label)
    if g == 999:
        grade_txt = safe_component(class_label)
        log(f"!! class label {class_label!r} has no leading grade digit - "
            f"using the label in file names instead of '999'")
    else:
        grade_txt = str(g)
    class_folder = safe_component(class_label)

    records, seen = [], set()
    for sid, rname in selected:
        sid = str(sid)
        if sid in seen:
            continue
        seen.add(sid)
        sec = by_sid.get(sid)
        if sec is None:
            records.append({"sid": sid,
                            "name": safe_component((rname or "").strip() or f"student {sid}"),
                            "status": "MISSING_IN_HTML"})
            log(f"!! selected id {sid} has no card section in "
                f"{os.path.basename(html_path)} - skipped")
            continue
        name = (rname or "").strip() or sec["name"] or f"student {sid}"
        name_safe = safe_component(name, fallback=f"student_{sid}")
        folder = os.path.join(str(out_root), class_folder, name_safe)
        stem = f"{grade_txt}_{name_safe}_{sid}"
        html_out = os.path.join(folder, stem + ".html")
        os.makedirs(folder, exist_ok=True)
        with open(html_out, "w", encoding="utf-8", newline="") as f:
            f.write(student_document(head, sec))
        records.append({"sid": sid, "name": name_safe, "grade": grade_txt,
                        "folder": os.path.relpath(folder, str(out_root)).replace(os.sep, "/"),
                        "html": html_out,
                        "pdf_expected": os.path.join(folder, stem + ".pdf"),
                        "status": "OK"})

    n_ok = sum(1 for r in records if r["status"] == "OK")
    log(f"split {os.path.basename(html_path)} -> {n_ok}/{len(records)} student "
        f"card(s) under {class_folder}/ ({out_root})")
    return records