"""Deterministic rule-based classifier for English + Hinglish student comments."""

from __future__ import annotations

import math
import re
from typing import Dict, List, Tuple

MISSING_OR_REQUEST_RULES: List[Tuple[str, re.Pattern[str], float]] = [
    ("question_mark", re.compile(r"\?"), 1.5),
    ("doubt", re.compile(r"\bdoubt\b", re.I), 2.5),
    ("confused", re.compile(r"confus", re.I), 2.0),
    ("didnt_understand", re.compile(r"didn'?t\s+understand|not\s+understand|couldn'?t\s+understand", re.I), 3.0),
    ("not_clear", re.compile(r"not\s+clear|unclear", re.I), 2.5),
    ("samajh_nahi", re.compile(r"samajh\s*nahi|samjh\s*nahi|smjh\s*nhi|smjh\s*nahi", re.I), 3.0),
    ("explain", re.compile(r"\bexplain\b", re.I), 2.0),
    ("please_action", re.compile(r"\b(please|pls|plz)\s+(make|upload|teach|solve|add|explain|cover|bring|do)\b", re.I), 3.0),
    ("please_general", re.compile(r"\b(pls|plz|please)\b", re.I), 1.0),
    ("next_part", re.compile(r"\bnext\s*(part|chapter|video|lecture|ex|exercise)\b|\bpart\s*2\b", re.I), 2.8),
    ("missing_or_skipped", re.compile(r"\b(missing|skip(ped)?|left\s*out|forgot)\b", re.I), 3.0),
    ("mistake_or_error", re.compile(r"\b(mistake|wrong|error|incorrect)\b", re.I), 3.0),
    ("pacing_too_fast", re.compile(r"\b(too\s*fast|very\s*fast|slow\s*down)\b", re.I), 2.5),
    ("pacing_too_slow", re.compile(r"\b(too\s*slow|very\s*slow)\b", re.I), 2.5),
    (
        "syllabus_mismatch",
        re.compile(
            r"\b(deleted|reduced|rationalis(ed|ation)|out\s*of\s*syllabus|new\s*ncert|old\s*ncert|ganita\s*prakash|syllabus\s*me\s*nahi|hat\s*gaya|new\s*book|new\s*edition)\b",
            re.I,
        ),
        2.8,
    ),
    ("quality_issue", re.compile(r"\b(blur(ry)?|audio|voice|sound\s*low|no\s*sound|board\s*not\s*visible)\b", re.I), 2.5),
    ("notes_or_pdf", re.compile(r"\b(notes?|pdf|worksheet|dpp|assignment|slides?)\b", re.I), 2.6),
    ("important_questions", re.compile(r"\bimportant\s*(question|que|q|topic|mcqs?)\b|\bexemplar\b|\bpyq\b", re.I), 2.6),
    ("exercise_ref", re.compile(r"\b(exercise|ex)\s*\.?\s*\d+|\bq\.?\s*\d+\b", re.I), 2.0),
    ("hinglish_request", re.compile(r"\b(kab\s*aayega|kab\s*ayega|chahiye|banao|upload\s*karo|karwa\s*do|bata\s*do|sir\s*please)\b", re.I), 2.8),
]

REQUEST_SUBTAG_RULES: List[Tuple[str, frozenset[str]]] = [
    ("concept_confusion", frozenset({"doubt", "confused", "didnt_understand", "not_clear", "samajh_nahi", "explain"})),
    ("missing_example_or_pyq", frozenset({"missing_or_skipped", "important_questions", "exercise_ref"})),
    ("pacing_too_fast", frozenset({"pacing_too_fast"})),
    ("pacing_too_slow", frozenset({"pacing_too_slow"})),
    ("syllabus_mismatch", frozenset({"syllabus_mismatch"})),
    ("notes_pdf_request", frozenset({"notes_or_pdf"})),
    ("quality_issue", frozenset({"quality_issue"})),
    ("mistake_or_error", frozenset({"mistake_or_error"})),
    ("next_part", frozenset({"next_part"})),
]

REQUEST_SUBTAGS: Tuple[str, ...] = tuple(subtag for subtag, _ in REQUEST_SUBTAG_RULES)


def derive_request_subtags(matched_signals: str) -> List[str]:
    """Map stored req:* tokens in matched_signals to deduplicated actionable sub-tags."""
    if not matched_signals:
        return []
    req_tokens = {
        tok.strip()[4:]
        for tok in str(matched_signals).split(",")
        if tok.strip().startswith("req:")
    }
    if not req_tokens:
        return []
    return [subtag for subtag, sources in REQUEST_SUBTAG_RULES if req_tokens & sources]


LIKED_RULES: List[Tuple[str, re.Pattern[str], float]] = [
    ("best", re.compile(r"\bbest\b", re.I), 1.8),
    ("crystal_clear", re.compile(r"crystal\s*clear|clear\s*ho\s*gaya|cleared\s*(my|all)|concept\s*clear", re.I), 3.0),
    ("samajh_aa_gaya", re.compile(r"samajh\s*aa\s*gaya|samjh\s*aa\s*gaya|smjh\s*aa\s*gya|aa\s*gaya\s*samajh", re.I), 3.0),
    ("easy", re.compile(r"\beasy\b|\bsimple\b|\beasiest\b", re.I), 1.6),
    ("trick_shortcut", re.compile(r"\b(trick|shortcut|hack|method)\b", re.I), 2.4),
    ("helped", re.compile(r"\bhelped\b|\bhelpful\b|\bsaved\s*my\b", re.I), 2.4),
    ("thank", re.compile(r"\bthank(s|\s*you)?\b|\btq\b", re.I), 1.2),
    ("praise", re.compile(r"\b(awesome|amazing|superb|wonderful|brilliant|fantastic|outstanding)\b", re.I), 1.8),
    ("love_video", re.compile(r"\blove\s*(this|your|u|you)\b", re.I), 1.6),
    ("hinglish_praise", re.compile(r"\b(mast|op\s*sir|legend|goat|zabardast|shandaar|bahut\s*accha|badiya)\b", re.I), 2.0),
    ("exam_marks", re.compile(r"\b(full\s*marks|topped|scored|95\+|98%|99%|100%|exam\s*ready)\b", re.I), 2.5),
    ("great_explanation", re.compile(r"\b(great|nice|good|excellent)\s+explanation\b", re.I), 2.4),
]


def classify_comment(text: str, like_count: int = 0) -> Dict[str, object]:
    """Classify a single comment deterministically with zero AI tokens."""
    clean = (text or "").strip()
    req_signals: List[str] = []
    liked_signals: List[str] = []
    req_score = 0.0
    liked_score = 0.0

    for label, pattern, weight in MISSING_OR_REQUEST_RULES:
        if pattern.search(clean):
            req_signals.append(label)
            req_score += weight

    for label, pattern, weight in LIKED_RULES:
        if pattern.search(clean):
            liked_signals.append(label)
            liked_score += weight

    if req_signals and liked_signals:
        category = "both"
    elif req_signals:
        category = "missing_or_request"
    elif liked_signals:
        category = "liked"
    else:
        category = "other"

    matched = [f"req:{s}" for s in req_signals] + [f"like:{s}" for s in liked_signals]
    like_boost = math.log10(max(like_count, 0) + 1) * 1.5
    signal_score = round(req_score + liked_score + like_boost, 3)

    return {
        "category": category,
        "matched_signals": ",".join(matched),
        "signal_score": signal_score,
    }
