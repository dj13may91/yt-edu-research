"""Zero-AI-token redraw spec exporter & original practice-paper blueprint generator.

Strictly enforces the repository's copyright-safe policy:
- allow_cropped_images = False
- diagram_mode = "redraw_spec_only"
Never extracts, crops, saves, or embeds images from source exam PDFs, and emits
original slot-based practice blueprints (not verbatim copies of source questions).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.papers_patterns import (
    DEFAULT_BLUEPRINTS_PATH,
    DEFAULT_CHAPTERS_CONFIG,
    DEFAULT_PATTERNS_PATH,
    compile_chapter_patterns,
    load_chapter_taxonomy,
    resolve_track_id,
    tag_question_chapter,
)

DEFAULT_REDRAW_SPECS_PATH = Path("data/papers/redraw_specs.json")
DEFAULT_GENERATED_BLUEPRINTS_PATH = Path("data/papers/generated_blueprints.json")

DIAGRAM_STYLE_GUIDES: dict[str, str] = {
    "geometry_figure": "Clean vector linework on light gridless canvas, black primary strokes, subtle accent angle arcs, bold italic vertex labels (A, B, C, ...), right-angle square markers.",
    "graph_or_plot": "First-quadrant or 4-quadrant Cartesian axes with arrowheads, evenly spaced tick marks, dashed projection lines, bold axis labels (x, y).",
    "circuit": "Standard IEC/NCERT circuit symbols (battery, resistor zigzag, ammeter/voltmeter circles, switch), orthogonal wires, current direction arrows.",
    "ray_diagram": "Optical principal axis, concave/convex lens or mirror symbol, F and 2F/C markers, incident/refracted rays with directional arrows, dashed virtual extensions.",
    "bio_diagram": "Clean flat scientific outline illustration with non-overlapping horizontal leader lines and crisp sans-serif labels.",
    "chemistry_apparatus": "Simple 2D flat laboratory glassware outlines (test tube, beaker, funnel, burner), minimal hatching, clear chemical/apparatus labels.",
    "magnetic_field": "Bar magnet or solenoid outline with curved directional field lines (N to S), compass needle indicator, clear pole labels.",
    "generic_figure": "Redraw as an original, minimal 2D SVG diagram illustrating only the stated measurements, relationships, and labels.",
}


def _build_redraw_guidance(diagram_types: list[str]) -> list[str]:
    types = diagram_types or ["generic_figure"]
    return [DIAGRAM_STYLE_GUIDES.get(t, DIAGRAM_STYLE_GUIDES["generic_figure"]) for t in types]


def extract_redraw_specs(
    blueprints: list[dict[str, Any]],
    taxonomy: dict[str, Any],
) -> dict[str, Any]:
    """Collect structured redraw-only task specs for every diagram-flagged question."""
    items: list[dict[str, Any]] = []
    by_type: Counter[str] = Counter()
    by_subject: Counter[str] = Counter()

    compiled_cache: dict[str, tuple[list[dict[str, Any]], list[tuple[str, list[Any]]]]] = {}

    for bp in blueprints:
        lang = str(bp.get("language") or "").strip().lower()
        if lang == "hi" or bp.get("verification_status") == "hindi_medium_skip":
            continue
        grade = bp.get("class")
        subject = str(bp.get("subject", "unknown"))
        track_id = resolve_track_id(grade, subject)
        if track_id not in compiled_cache:
            chapters = (taxonomy.get(track_id) or {}).get("chapters", []) if track_id else []
            compiled_cache[track_id or ""] = (chapters, compile_chapter_patterns(chapters))
        chapters, compiled = compiled_cache[track_id or ""]

        for q in bp.get("questions") or []:
            if not q.get("needs_diagram_redraw"):
                continue
            dtypes = [str(t) for t in (q.get("diagram_types") or ["generic_figure"])]
            for t in dtypes:
                by_type[t] += 1
            by_subject[subject] += 1

            slug = tag_question_chapter(str(q.get("snippet", "")), chapters, compiled)
            items.append(
                {
                    "spec_id": f"{bp.get('id', 'paper')}_q{q.get('q_num', 0)}",
                    "source_paper_id": bp.get("id"),
                    "source_url": bp.get("download_url"),
                    "class": grade,
                    "subject": subject,
                    "academic_year": bp.get("academic_year"),
                    "exam_type": bp.get("exam_type"),
                    "q_num": q.get("q_num"),
                    "section": q.get("section"),
                    "marks": q.get("marks"),
                    "archetype": q.get("archetype"),
                    "chapter_slug": slug,
                    "diagram_types": dtypes,
                    "redraw_guidance": _build_redraw_guidance(dtypes),
                    "diagram_mode": "redraw_spec_only",
                    "allow_cropped_images": False,
                    "status": "pending_original_svg",
                }
            )

    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ai_tokens_used": 0,
        "policy": {
            "allow_cropped_images": False,
            "diagram_mode": "redraw_spec_only",
        },
        "total_redraw_specs": len(items),
        "counts_by_subject": dict(sorted(by_subject.items())),
        "counts_by_diagram_type": dict(by_type.most_common()),
        "specs": items,
    }


def _allocate_counts(weights: list[tuple[str, str, float]], total_slots: int) -> list[tuple[str, str, int]]:
    """Allocate integer slot counts proportionally using largest-remainder method."""
    positive = [(slug, title, float(w)) for slug, title, w in weights if float(w) > 0]
    if total_slots <= 0 or not positive:
        return []
    weight_sum = sum(w for _, _, w in positive)
    exact = [(slug, title, (w / weight_sum) * total_slots) for slug, title, w in positive]
    floored = [(slug, title, int(val), val - int(val)) for slug, title, val in exact]
    remainder = total_slots - sum(c for _, _, c, _ in floored)
    order = sorted(range(len(floored)), key=lambda i: (-floored[i][3], floored[i][0]))
    counts = [list(x[:3]) for x in floored]
    for idx in order[: max(0, remainder)]:
        counts[idx][2] += 1
    return [(s, t, int(c)) for s, t, c in counts if c > 0]


def generate_practice_blueprints(
    patterns_doc: dict[str, Any],
    *,
    default_target_questions: int = 38,
    default_target_marks: int = 80,
) -> dict[str, Any]:
    """Generate copyright-safe, slot-based practice paper templates from aggregated patterns."""
    templates: list[dict[str, Any]] = []

    for group in patterns_doc.get("groups") or []:
        grade = group.get("class")
        subject = str(group.get("subject", "unknown"))
        exam_type = str(group.get("exam_type", "sqp"))

        # Expand section rules first so headline target_questions/marks match sections & archetypes
        section_rules = group.get("latest_section_rules") or {}
        sections: list[dict[str, Any]] = []
        if section_rules:
            for sec in sorted(section_rules):
                r = section_rules[sec]
                cnt = int(r.get("count") or 0)
                marks_each = int(r.get("marks_each") or 1)
                sections.append(
                    {
                        "section": sec,
                        "question_count": cnt,
                        "marks_each": marks_each,
                        "section_marks": cnt * marks_each,
                    }
                )
            sec_qs = sum(s["question_count"] for s in sections)
            sec_marks = sum(s["section_marks"] for s in sections)
            target_qs = sec_qs or default_target_questions
            target_marks = sec_marks or default_target_marks
        else:
            target_qs = int(round(float(group.get("avg_question_count") or default_target_questions))) or default_target_questions
            target_marks = int(round(float(group.get("avg_total_marks") or default_target_marks))) or default_target_marks
            sections = [
                {"section": "A", "question_count": max(1, target_qs // 2), "marks_each": 1, "section_marks": max(1, target_qs // 2)},
                {"section": "B", "question_count": max(1, target_qs - (target_qs // 2)), "marks_each": max(1, round((target_marks - max(1, target_qs // 2)) / max(1, target_qs - (target_qs // 2)))), "section_marks": max(0, target_marks - max(1, target_qs // 2))},
            ]

        # Use mapped chapters only for chapter slot allocation
        mapped = [
            c for c in (group.get("chapter_heatmap") or [])
            if c.get("slug") != "unmapped" and float(c.get("marks_share_pct") or 0) > 0
        ]
        chapter_weights = [(str(c["slug"]), str(c.get("title", c["slug"])), float(c["marks_share_pct"])) for c in mapped]
        chapter_alloc = _allocate_counts(chapter_weights, target_marks)

        # Build archetype mix targets
        arch_mix = group.get("archetype_mix") or []
        arch_weights = [(str(a["archetype"]), str(a["archetype"]), float(a.get("share_pct") or 0)) for a in arch_mix]
        arch_alloc = _allocate_counts(arch_weights, target_qs)

        redraw_ratio = 0.0
        total_q_analyzed = int(group.get("total_questions_analyzed") or 0)
        if total_q_analyzed > 0:
            redraw_ratio = float(group.get("redraw_spec_total") or 0) / total_q_analyzed
        recommended_original_diagrams = max(1, round(target_qs * redraw_ratio)) if redraw_ratio > 0 else 0

        templates.append(
            {
                "template_id": f"orig_class{grade}_{subject}_{exam_type}",
                "class": grade,
                "subject": subject,
                "exam_type": exam_type,
                "based_on_paper_count": group.get("paper_count", 0),
                "based_on_years": group.get("years", []),
                "target_questions": target_qs,
                "target_marks": target_marks,
                "recommended_original_diagrams": recommended_original_diagrams,
                "diagram_mode": "redraw_spec_only",
                "allow_cropped_images": False,
                "content_mode": "original_question_slots_only",
                "sections": sections,
                "archetype_targets": [
                    {"archetype": slug, "target_questions": cnt} for slug, _, cnt in arch_alloc
                ],
                "chapter_mark_targets": [
                    {"slug": slug, "title": title, "target_marks": marks} for slug, title, marks in chapter_alloc
                ],
            }
        )

    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ai_tokens_used": 0,
        "policy": {
            "allow_cropped_images": False,
            "diagram_mode": "redraw_spec_only",
            "content_mode": "original_question_slots_only",
        },
        "templates": templates,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export redraw-only specs and original practice paper blueprints (0 AI tokens).")
    ap.add_argument("--blueprints", type=Path, default=DEFAULT_BLUEPRINTS_PATH)
    ap.add_argument("--patterns", type=Path, default=DEFAULT_PATTERNS_PATH)
    ap.add_argument("--chapters", type=Path, default=DEFAULT_CHAPTERS_CONFIG)
    ap.add_argument("--out-redraw", type=Path, default=DEFAULT_REDRAW_SPECS_PATH)
    ap.add_argument("--out-generated", type=Path, default=DEFAULT_GENERATED_BLUEPRINTS_PATH)
    args = ap.parse_args(argv)

    try:
        bp_doc = json.loads(args.blueprints.read_text(encoding="utf-8"))
        patterns_doc = json.loads(args.patterns.read_text(encoding="utf-8"))
        taxonomy = load_chapter_taxonomy(args.chapters)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[error] failed to read input files: {exc}")
        return 1

    redraw_doc = extract_redraw_specs(bp_doc.get("papers", []), taxonomy)
    gen_doc = generate_practice_blueprints(patterns_doc)

    args.out_redraw.parent.mkdir(parents=True, exist_ok=True)
    args.out_redraw.write_text(json.dumps(redraw_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    args.out_generated.parent.mkdir(parents=True, exist_ok=True)
    args.out_generated.write_text(json.dumps(gen_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"[saved] {args.out_redraw} ({redraw_doc['total_redraw_specs']} redraw specs, allow_cropped_images=False)")
    print(f"[saved] {args.out_generated} ({len(gen_doc['templates'])} original paper blueprints, 0 AI tokens)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
