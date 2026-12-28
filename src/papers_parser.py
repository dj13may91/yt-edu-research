"""Zero-AI-token question paper blueprint parser & redraw-spec detector.

Strict guideline:
- NEVER extracts or saves cropped images from source PDFs.
- Emits structured diagram redraw specs (`needs_diagram_redraw`, `diagram_type`,
  `diagram_spec_status: pending`) so original copyright-clean diagrams can be
  redrawn later (SVG/TikZ/Matplotlib).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

DIAGRAM_TRIGGERS: list[tuple[str, str]] = [
    ("circuit", r"\b(?:circuit|resistor|ammeter|voltmeter|battery|bulb)\b"),
    ("ray_diagram", r"\b(?:ray\s*diagram|mirror|lens|prism|focal\s*length|refraction)\b"),
    ("map", r"\b(?:outline\s*map|on\s+the\s+(?:given\s+)?map|locate\s+and\s+label|political\s+map)\b"),
    ("graph", r"\b(?:graph\s+below|given\s+graph|histogram|bar\s+graph|pie\s+chart|cartesian\s+plane|coordinate\s+plane)\b"),
    ("table", r"\b(?:given\s+table|table\s+below|following\s+table|distribution\s+table)\b"),
    ("geometry_figure", r"\b(?:given\s+fig(?:ure|\.)|in\s+the\s+fig(?:ure|\.)|fig(?:ure|\.)\s*\d+|shown\s+(?:in\s+the\s+)?(?:fig|diagram)|adjoining\s+fig(?:ure|\.)?|in\s+the\s+diagram|above\s+figure)\b"),
]

SECTION_RE = re.compile(r"^\s*(?:SECTION|खंड)\s*[-–:]?\s*([A-F])\b", re.I | re.M)
SECTION_RULE_RE = re.compile(
    r"Section\s+([A-F])\s+(?:has|consists\s+of)\s+(\d{1,2})\s+[^\n.]{0,55}?(\d{1,2})\s*marks?",
    re.I,
)
RANGE_MARK_RE = re.compile(
    r"question\s+(?:no\.?\s*)?(\d{1,2})\s*(?:to|[\-–])\s*(\d{1,2})\s*(?:are\s+)?(?:of|carrying)\s*(\d{1,2})\s*marks?",
    re.I,
)
TOTAL_MARKS_RE = re.compile(r"(?:max(?:imum)?\.?\s*marks?|m\.?\s*m\.?)\s*[:\-–]?\s*(\d{2,3})", re.I)
DURATION_RE = re.compile(r"(?:time(?:\s*allowed)?)\s*[:\-–]?\s*(\d(?:\.\d+)?)\s*(?:hours?|hrs?\.?)", re.I)
QUESTION_START_RE = re.compile(r"(?m)^\s*(?:Q\.?\s*)?(\d{1,2})\s*[.)]\s+")
COLUMN_Q_START_RE = re.compile(r"(?m)^\s{0,20}(\d{1,2})\s{2,}(\S.*)")
TRAILING_MARKS_RE = re.compile(r"(?:\[\s*(\d{1,2})\s*\]|\(\s*(\d{1,2})\s*(?:marks?|m)\s*\)|\s{3,}(\d{1,2})\s*)$", re.I)
MARKS_HINT_RE = re.compile(r"(?:\[\s*(\d{1,2})\s*\]|\(\s*(\d{1,2})\s*(?:marks?|m)\s*\)|\b(\d)\s*[x×]\s*(\d{1,2})\s*=\s*(\d{1,2}))", re.I)
ASSERTION_RE = re.compile(r"\bassertion\s*\(\s*a\s*\)", re.I)
CASE_STUDY_RE = re.compile(r"\b(?:case[\s\-]*study|case[\s\-]*based|read\s+the\s+(?:following\s+)?(?:passage|text|source|case))\b", re.I)
MCQ_OPT_RE = re.compile(r"(?:\([aA]\)|\b[aA]\))\s+.{1,160}(?:\([bB]\)|\b[bB]\))", re.S)
OR_CHOICE_RE = re.compile(r"(?:^|\n)\s*OR\s*(?:\n|$)|\bOR\b", re.I)


def extract_pdf_text(pdf_path: Path) -> tuple[str, str]:
    """Extract raw layout-preserving text from a PDF using 0-token local libraries."""
    # 1. pdfplumber (best layout + table preservation for CBSE SQPs)
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(pdf_path)) as pdf:
            text = "\n".join((p.extract_text(layout=True) or "") for p in pdf.pages)
        return text, "pdfplumber"
    except ImportError:
        pass

    # 2. PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            text = "\n".join(page.get_text("text") for page in doc)
        finally:
            doc.close()
        return text, "pymupdf"
    except ImportError:
        pass

    # 3. pypdf
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(pdf_path))
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
        return text, "pypdf"
    except ImportError:
        raise RuntimeError(
            "No local PDF text reader installed. Install one of: `pdfplumber`, `pymupdf`, or `pypdf`."
        )


def extract_pdf_table_questions(pdf_path: Path) -> list[dict[str, Any]]:
    """Extract (q_num, body, marks) rows directly from CBSE-style bordered tables via pdfplumber."""
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return []

    rows: list[dict[str, Any]] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables() or []:
                for raw_row in table:
                    if not raw_row or len(raw_row) < 2:
                        continue
                    cells = [re.sub(r"\s+", " ", (c or "")).strip() for c in raw_row]
                    first = cells[0].rstrip(".")
                    if not re.fullmatch(r"\d{1,2}", first):
                        continue
                    q_num = int(first)
                    if q_num == 0 or q_num > 60:
                        continue
                    # Marks usually sit in the last numeric cell
                    marks: int | None = None
                    body_cells = cells[1:]
                    if len(body_cells) >= 2 and re.fullmatch(r"\d{1,2}", body_cells[-1]):
                        marks = int(body_cells[-1])
                        body_cells = body_cells[:-1]
                    body = " ".join(c for c in body_cells if c).strip()
                    if len(body) < 8:
                        continue
                    rows.append({"q_num": q_num, "body": body, "marks": marks})
    return rows


def detect_diagram_redraw_spec(text: str) -> dict[str, Any]:
    """Detect whether a question requires an original redrawn diagram (NO cropped images)."""
    matched_types = [
        dtype for dtype, pattern in DIAGRAM_TRIGGERS if re.search(pattern, text, re.I)
    ]
    if not matched_types:
        return {
            "needs_diagram_redraw": False,
            "diagram_types": [],
            "diagram_spec_status": "not_required",
        }
    return {
        "needs_diagram_redraw": True,
        "diagram_types": matched_types,
        "diagram_spec_status": "pending",
    }


def classify_archetype(text: str) -> str:
    if ASSERTION_RE.search(text):
        return "assertion_reason"
    if CASE_STUDY_RE.search(text):
        return "case_study"
    if MCQ_OPT_RE.search(text):
        return "mcq"
    return "subjective"


def parse_section_rules(text: str) -> dict[str, dict[str, int]]:
    """Parse CBSE 'General Instructions' section breakdown for an independent checksum."""
    rules: dict[str, dict[str, int]] = {}
    for sec, count_s, marks_s in SECTION_RULE_RE.findall(text[:4500]):
        key = sec.upper()
        if key not in rules:
            rules[key] = {"count": int(count_s), "marks_each": int(marks_s)}
    return rules


def _extract_marks_from_block(block: str) -> int | None:
    lines = [ln for ln in block.splitlines() if ln.strip()]
    if lines:
        tm = TRAILING_MARKS_RE.search(lines[0])
        if tm:
            val = tm.group(1) or tm.group(2) or tm.group(3)
            if val and 1 <= int(val) <= 10:
                return int(val)
    matches = list(MARKS_HINT_RE.finditer(block))
    if not matches:
        return None
    m = matches[-1]
    if m.group(1):
        return int(m.group(1))
    if m.group(2):
        return int(m.group(2))
    if m.group(3):
        return int(m.group(3))
    return None


def _build_question_entry(q_num: int, block: str, marks_override: int | None = None) -> dict[str, Any]:
    archetype = classify_archetype(block)
    marks = marks_override if marks_override is not None else _extract_marks_from_block(block)
    redraw = detect_diagram_redraw_spec(block)
    snippet = re.sub(r"\s+", " ", block).strip()[:220]
    return {
        "q_num": q_num,
        "archetype": archetype,
        "marks": marks,
        "has_or_choice": bool(OR_CHOICE_RE.search(block)),
        "char_len": len(block),
        "has_garbled_unicode": "\ufffd" in block,
        "snippet": snippet,
        **redraw,
    }


def _parse_questions_from_text(text: str) -> list[dict[str, Any]]:
    """Try dotted format first; fall back to layout-column CBSE format if richer."""
    # Pass 1: Dotted Q numbers ("1. ...", "Q1) ...")
    dotted_matches = [m for m in QUESTION_START_RE.finditer(text) if 1 <= int(m.group(1)) <= 60]
    dotted_qs: list[dict[str, Any]] = []
    for idx, m in enumerate(dotted_matches):
        start = m.end()
        end = dotted_matches[idx + 1].start() if idx + 1 < len(dotted_matches) else len(text)
        block = text[start:end].strip()
        if len(block) >= 10:
            dotted_qs.append(_build_question_entry(int(m.group(1)), block))

    # Pass 2: Column-aligned CBSE SQP format ("  21   If 49x+51y...   2")
    col_matches = [m for m in COLUMN_Q_START_RE.finditer(text) if 1 <= int(m.group(1)) <= 60]
    # Keep only monotonically increasing sequence starting after header (skip page numbers / stray ints)
    filtered_col: list[re.Match[str]] = []
    expected_next = 1
    for m in col_matches:
        num = int(m.group(1))
        if num == expected_next or (expected_next > 1 and expected_next <= num <= expected_next + 2):
            filtered_col.append(m)
            expected_next = num + 1
    col_qs: list[dict[str, Any]] = []
    for idx, m in enumerate(filtered_col):
        start = m.start(2)
        end = filtered_col[idx + 1].start() if idx + 1 < len(filtered_col) else len(text)
        block = text[start:end].strip()
        # Trim trailing section headers from block end
        block = re.split(r"\n\s*SECTION\s+[A-F]\b", block, maxsplit=1, flags=re.I)[0].strip()
        if len(block) >= 10:
            col_qs.append(_build_question_entry(int(m.group(1)), block))

    # Pick whichever pass captured more contiguous questions
    def score(qs: list[dict[str, Any]]) -> tuple[int, int]:
        nums = sorted({q["q_num"] for q in qs})
        marks_count = sum(1 for q in qs if q["marks"] is not None)
        return (len(nums), marks_count)

    return col_qs if score(col_qs) > score(dotted_qs) else dotted_qs


def parse_paper_blueprint(
    text: str,
    paper_meta: dict[str, Any] | None = None,
    table_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministically parse exam blueprint, numbering, archetypes, and redraw specs."""
    meta = dict(paper_meta or {})
    if len(text.strip()) < 100 and not table_rows:
        return {
            **meta,
            "extraction_method": meta.get("extraction_method", "none"),
            "allow_cropped_images": False,
            "diagram_mode": "redraw_spec_only",
            "verification_status": "no_text_layer",
            "total_marks": None,
            "duration_minutes": None,
            "sections": [],
            "section_rules": {},
            "question_count": 0,
            "archetype_counts": {},
            "diagram_redraw_count": 0,
            "parsed_marks_sum": 0,
            "numbering_contiguous": False,
            "questions": [],
        }

    total_marks_m = TOTAL_MARKS_RE.search(text[:3500])
    total_marks = int(total_marks_m.group(1)) if total_marks_m else None

    duration_m = DURATION_RE.search(text[:3500])
    duration_minutes = int(round(float(duration_m.group(1)) * 60)) if duration_m else None

    sections = sorted(set(m.upper() for m in SECTION_RE.findall(text)))
    section_rules = parse_section_rules(text)

    # Prefer structured table rows when they give a richer/cleaner question list
    table_qs = [_build_question_entry(r["q_num"], r["body"], r.get("marks")) for r in (table_rows or [])]
    text_qs = _parse_questions_from_text(text)

    def _quality(qs: list[dict[str, Any]]) -> tuple[int, int]:
        uniq = len({q["q_num"] for q in qs})
        msum_cnt = sum(1 for q in qs if q["marks"] is not None)
        return (uniq, msum_cnt)

    # Deduplicate by q_num keeping longest body
    chosen_raw = table_qs if _quality(table_qs) >= _quality(text_qs) and table_qs else text_qs
    by_qnum: dict[int, dict[str, Any]] = {}
    for q in chosen_raw:
        prev = by_qnum.get(q["q_num"])
        if prev is None or (q["marks"] is not None and prev["marks"] is None) or q["char_len"] > prev["char_len"]:
            by_qnum[q["q_num"]] = q
    questions = [by_qnum[k] for k in sorted(by_qnum)]

    # Backfill missing marks from General Instructions section_rules when question count matches exactly
    expected_total_qs = sum(r["count"] for r in section_rules.values())
    if expected_total_qs and len(questions) == expected_total_qs:
        cursor = 0
        for sec in sorted(section_rules):
            cnt = section_rules[sec]["count"]
            m_each = section_rules[sec]["marks_each"]
            for q in questions[cursor : cursor + cnt]:
                q["section"] = sec
                if q["marks"] is None:
                    q["marks"] = m_each
            cursor += cnt
    if any(q["marks"] is None for q in questions):
        range_marks: dict[int, int] = {}
        for start_s, end_s, m_s in RANGE_MARK_RE.findall(text[:4500]):
            s_i, e_i, m_i = int(start_s), int(end_s), int(m_s)
            if 1 <= s_i <= e_i <= 60 and 1 <= m_i <= 10:
                for qn in range(s_i, e_i + 1):
                    range_marks.setdefault(qn, m_i)
        if range_marks:
            for q in questions:
                if q["marks"] is None and q["q_num"] in range_marks:
                    q["marks"] = range_marks[q["q_num"]]

    archetype_counts: dict[str, int] = {}
    diagram_redraw_count = 0
    for q in questions:
        archetype_counts[q["archetype"]] = archetype_counts.get(q["archetype"], 0) + 1
        if q["needs_diagram_redraw"]:
            diagram_redraw_count += 1

    marks_values = [q["marks"] for q in questions if q["marks"] is not None]
    parsed_marks_sum = sum(marks_values)
    unique_nums = [q["q_num"] for q in questions]
    numbering_contiguous = bool(unique_nums) and unique_nums == list(range(1, unique_nums[-1] + 1))

    sample_text = " ".join(
        [str(meta.get("download_url") or ""), str(meta.get("label") or ""), text[:2000]]
        + [str(q.get("snippet") or "") for q in questions[:5]]
    )
    meta_lang = str(meta.get("language") or "").strip().lower()
    if meta_lang in {"hi", "en"}:
        language = meta_lang
    elif re.search(r"(?:[-_]hi(?![a-z])|\(hindi\))", sample_text, re.I) or len(re.findall(r"[\u0900-\u097F]", sample_text)) >= 10:
        language = "hi"
    else:
        language = "en"

    garbled = any(q["has_garbled_unicode"] for q in questions)
    if total_marks and parsed_marks_sum == total_marks and numbering_contiguous and not garbled:
        verification_status = "verified_checksum"
    elif language == "hi":
        verification_status = "hindi_medium_skip"
    else:
        verification_status = "needs_review"

    return {
        **meta,
        "language": language,
        "allow_cropped_images": False,
        "diagram_mode": "redraw_spec_only",
        "verification_status": verification_status,
        "total_marks": total_marks,
        "duration_minutes": duration_minutes,
        "sections": sections,
        "section_rules": section_rules,
        "question_count": len(questions),
        "archetype_counts": archetype_counts,
        "diagram_redraw_count": diagram_redraw_count,
        "parsed_marks_sum": parsed_marks_sum,
        "numbering_contiguous": numbering_contiguous,
        "questions": questions,
    }


def parse_pdf_file(pdf_path: Path, paper_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """High-level helper: extract text + table rows from PDF and return verified blueprint."""
    text, method = extract_pdf_text(pdf_path)
    table_rows = extract_pdf_table_questions(pdf_path)
    meta = dict(paper_meta or {})
    meta["extraction_method"] = f"{method}+tables" if table_rows else method
    return parse_paper_blueprint(text, paper_meta=meta, table_rows=table_rows)
