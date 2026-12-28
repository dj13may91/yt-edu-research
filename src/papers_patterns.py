"""Zero-AI-token cross-year question paper pattern engine & chapter heatmap.

Reuses canonical concept slugs from config/chapters.yaml (so old NCERT,
rationalised NCERT, and new editions align cleanly) and weights recent
papers (last 5 years, priority='high') higher than older papers (priority='low').
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

DEFAULT_CHAPTERS_CONFIG = Path("config/chapters.yaml")
DEFAULT_BLUEPRINTS_PATH = Path("data/papers/blueprints.json")
DEFAULT_PATTERNS_PATH = Path("data/papers/patterns.json")

PRIORITY_WEIGHTS: dict[str, float] = {
    "high": 1.0,
    "low": 0.4,
}

# Question-level synonyms mapped strictly to canonical slugs in config/chapters.yaml.
# Kept deterministic (0 AI tokens) to catch phrasing common inside exam questions.
EXTRA_QUESTION_PATTERNS: dict[str, list[str]] = {
    "real_numbers": [r"\bhcf\b", r"\blcm\b", r"\birrational\b", r"\bprime\s+factor"],
    "polynomials": [r"\bzeroes?\b", r"\bquadratic\s+polynomial\b", r"(?<![A-Za-z])α(?![A-Za-z])", r"(?<![A-Za-z])β(?![A-Za-z])"],
    "pair_linear_equations": [r"\bpair\s+of\s+linear\b", r"\bconsistent\b", r"\binconsistent\b", r"\b\d+x\s*[+\-]\s*\d+y\s*="],
    "quadratic_equations": [r"\broots?\b", r"\bdiscriminant\b", r"\bnature\s+of\s+roots\b", r"x\^?2\s*[+\-]"],
    "arithmetic_progressions": [r"\ba\.?p\.?\b", r"\bcommon\s+difference\b", r"\b\d+th\s+term\b", r"\bnth\s+term\b"],
    "triangles": [r"\bΔ\b", r"\b∆\b", r"\bsimilar\b", r"\bcongruent\b", r"\bbpt\b"],
    "coordinate_geometry": [r"\bmid[- ]?point\b", r"\bequidistant\b", r"\bx[- ]?axis\b", r"\by[- ]?axis\b", r"\bcoordinates?\b", r"\bdistance\s+between\b"],
    "introduction_to_trigonometry": [r"\bsin\b", r"\bcos\b", r"\btan\b", r"\bcot\b", r"\bsec\b", r"\bcosec\b", r"(?<![A-Za-z])θ(?![A-Za-z])"],
    "applications_of_trigonometry": [r"\bangle\s+of\s+elevation\b", r"\bangle\s+of\s+depression\b", r"\btower\b", r"\bshadow\b"],
    "circles": [r"\btangent\b", r"\bchord\b", r"\bcentre\s+o\b", r"\bconcentric\b", r"\bradius\b"],
    "areas_related_to_circles": [r"\bsector\b", r"\bsegment\b", r"\bminute\s+hand\b", r"\barc\b", r"\bquadrant\b"],
    "surface_areas_volumes": [r"\bcylinder\b", r"\bcone\b", r"\bsphere\b", r"\bhemisphere\b", r"\bcuboid\b", r"\bcube\b", r"\bcurved\s+surface\b"],
    "statistics": [r"\bmean\b", r"\bmedian\b", r"\bmode\b", r"\bclass\s+interval\b", r"\bfrequency\b", r"\bmodal\s+class\b"],
    "probability": [r"\bdice\b", r"\bdie\b", r"\bcoin\b", r"\bcard\b", r"\bdeck\b", r"\bprobabilit\b", r"\bat\s+random\b"],
    # Class 10 Science question-level synonyms
    "chemical_reactions_equations": [r"\bbalanced?\s+equation\b", r"\bprecipitation\b", r"\bdisplacement\s+reaction\b", r"\bexothermic\b", r"\bendothermic\b", r"\bdecomposition\b"],
    "acids_bases_salts": [r"\blitmus\b", r"\bindicator\b", r"\bneutrali[sz]ation\b", r"\bchlor[- ]?alkali\b", r"\bwater\s+of\s+crystallisation\b", r"\bantacid\b"],
    "metals_and_non_metals": [r"\bcalcination\b", r"\broasting\b", r"\bthermite\b", r"\bgalvanis", r"\baqua\s+regia\b", r"\bductil", r"\bmalleab"],
    "carbon_and_compounds": [r"\bfunctional\s+group\b", r"\bisomer", r"\bcatenation\b", r"\btetravalen", r"\bsaturated\b", r"\bunsaturated\b", r"\bmice(?:lle|lles)\b", r"\bcarboxylic\b", r"\baldehyde\b", r"\bketone\b", r"\balcohol\b"],
    "life_processes": [r"\bstomata\b", r"\bguard\s+cells?\b", r"\batp\b", r"\bhaemoglobin\b", r"\bplasma\b", r"\bplatelets?\b", r"\bvilli\b", r"\bperistalsis\b", r"\bbile\b", r"\bdialysis\b"],
    "control_and_coordination": [r"\bcerebellum\b", r"\bcerebrum\b", r"\bmedulla\b", r"\bpituita", r"\bphototropism\b", r"\bgeotropism\b", r"\bnastic\b", r"\bplant\s+hormone\b", r"\bcytokinin\b", r"\babscisic\b"],
    "how_do_organisms_reproduce": [r"\bplacent", r"\bspore\b", r"\bfragmentation\b", r"\bovary\b", r"\bovule\b", r"\banther\b", r"\bstigma\b", r"\bzygote\b", r"\bembryo\b", r"\bstds\b", r"sexually\s+transmitted"],
    "heredity": [r"\bf1\s+generation\b", r"\bf2\s+generation\b", r"\bdna\b", r"\bgenes?\b", r"\btraits?\b", r"\binherit"],
    "light_reflection_refraction": [r"\bmagnification\b", r"\bdioptre\b", r"\bpower\s+of\s+(?:a\s+)?lens\b", r"\bprincipal\s+focus\b", r"\bvirtual\s+image\b", r"\breal\s+image\b", r"\boptical\s+centre\b"],
    "human_eye_colourful_world": [r"\bretina\b", r"\bcornea\b", r"\bciliary\b", r"\bcrystalline\s+lens\b", r"\bfar\s+point\b", r"\bnear\s+point\b", r"\bspectrum\b", r"\btwinkling\b"],
    "electricity": [r"\bseries\s+and\s+parallel\b", r"\bresistors?\b", r"\bcurrent\b", r"\bvoltage\b", r"\bampere\b", r"\bpower\b.*\bwatt\b", r"\bheating\s+effect\b"],
    "magnetic_effects_electric_current": [r"\bmagnetic\s+lines?\b", r"\bcompass\b", r"\blive\s+wire\b", r"\bneutral\s+wire\b", r"\bearth\s+wire\b", r"\bdomestic\s+circuit\b"],
    "our_environment": [r"\bdecomposers?\b", r"\bproducers?\b", r"\b10%\s*law\b", r"\bcfc", r"\buv\s+radiation\b", r"\babio?tic\b", r"\bbiotic\b"],
}

SUBJECT_TRACK_ALIAS = {
    "mathematics": "maths",
    "maths": "maths",
    "science": "science",
}


def load_chapter_taxonomy(path: Path = DEFAULT_CHAPTERS_CONFIG) -> dict[str, list[dict[str, Any]]]:
    if yaml is None:
        raise RuntimeError("PyYAML is required to load config/chapters.yaml.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return raw.get("tracks", {})


def resolve_track_id(grade: int | None, subject: str | None) -> str | None:
    if grade is None or not subject:
        return None
    alias = SUBJECT_TRACK_ALIAS.get(subject.lower(), subject.lower())
    return f"class_{grade}_{alias}"


def compile_chapter_patterns(chapters: list[dict[str, Any]]) -> list[tuple[str, list[re.Pattern[str]]]]:
    """Pre-compile chapter + question-level regex patterns once per track."""
    compiled: list[tuple[str, list[re.Pattern[str]]]] = []
    for ch in chapters:
        slug = str(ch["slug"])
        raw_pats = list(ch.get("match_patterns", [])) + EXTRA_QUESTION_PATTERNS.get(slug, [])
        compiled.append((slug, [re.compile(pat, re.I) for pat in raw_pats]))
    return compiled


def tag_question_chapter(
    snippet: str,
    chapters: list[dict[str, Any]],
    compiled_patterns: list[tuple[str, list[re.Pattern[str]]]] | None = None,
) -> str:
    """Return canonical chapter slug matching a question snippet, or 'unmapped'."""
    text = snippet or ""
    if not text or (not chapters and not compiled_patterns):
        return "unmapped"
    patterns = compiled_patterns if compiled_patterns is not None else compile_chapter_patterns(chapters)
    best_slug = "unmapped"
    best_score = 0
    for slug, regexes in patterns:
        score = sum(1 for rx in regexes if rx.search(text))
        if score > best_score:
            best_score = score
            best_slug = slug
    return best_slug


def build_patterns_summary(
    blueprints: list[dict[str, Any]],
    taxonomy: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Aggregate priority-weighted exam patterns and chapter heatmaps per (class, subject, exam_type)."""
    groups: dict[tuple[Any, str, str], list[dict[str, Any]]] = defaultdict(list)
    for bp in blueprints:
        lang = str(bp.get("language") or "").strip().lower()
        if lang == "hi" or bp.get("verification_status") == "hindi_medium_skip":
            continue
        key = (bp.get("class"), str(bp.get("subject", "unknown")), str(bp.get("exam_type", "unknown")))
        groups[key].append(bp)

    summaries: list[dict[str, Any]] = []
    for (grade, subject, exam_type), papers in sorted(groups.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1], kv[0][2])):
        track_id = resolve_track_id(grade, subject)
        chapters = (taxonomy.get(track_id) or {}).get("chapters", []) if track_id else []
        compiled_patterns = compile_chapter_patterns(chapters)
        chapter_titles = {str(c["slug"]): str(c.get("title", c["slug"])) for c in chapters}

        total_weight = 0.0
        weighted_qs = 0.0
        weighted_marks = 0.0
        verified_papers = 0
        years: list[str] = []
        archetype_totals: dict[str, int] = defaultdict(int)
        chapter_stats: dict[str, dict[str, Any]] = {}
        redraw_total = 0
        total_questions = 0
        unmapped_questions = 0
        section_rule_samples: dict[str, dict[str, int]] = {}
        latest_rules_rank: tuple[int, str] = (-1, "")

        for bp in papers:
            w = PRIORITY_WEIGHTS.get(str(bp.get("priority", "high")), 1.0)
            total_weight += w
            weighted_qs += w * float(bp.get("question_count") or 0)
            weighted_marks += w * float(bp.get("total_marks") or bp.get("parsed_marks_sum") or 0)
            if bp.get("verification_status") == "verified_checksum":
                verified_papers += 1
            bp_year = str(bp.get("academic_year") or "")
            if bp_year:
                years.append(bp_year)
            sr = bp.get("section_rules") or {}
            if sr:
                sr_marks = sum(int(r.get("count") or 0) * int(r.get("marks_each") or 0) for r in sr.values())
                is_complete = 1 if (bp.get("total_marks") and sr_marks == int(float(bp["total_marks"]))) else 0
                rank = (is_complete, bp_year)
                if rank >= latest_rules_rank:
                    section_rule_samples = dict(sr)
                    latest_rules_rank = rank

            for arch, cnt in (bp.get("archetype_counts") or {}).items():
                archetype_totals[arch] += int(cnt)

            for q in bp.get("questions") or []:
                total_questions += 1
                slug = tag_question_chapter(str(q.get("snippet", "")), chapters, compiled_patterns)
                if slug == "unmapped":
                    unmapped_questions += 1
                q_marks = int(q.get("marks") or 0)
                is_redraw = bool(q.get("needs_diagram_redraw"))
                if is_redraw:
                    redraw_total += 1
                st = chapter_stats.setdefault(
                    slug,
                    {
                        "slug": slug,
                        "title": "Unmapped / General" if slug == "unmapped" else chapter_titles.get(slug, slug),
                        "question_count": 0,
                        "marks": 0,
                        "weighted_marks": 0.0,
                        "redraw_count": 0,
                    },
                )
                st["question_count"] += 1
                st["marks"] += q_marks
                st["weighted_marks"] += q_marks * w
                if is_redraw:
                    st["redraw_count"] += 1

        total_w_marks = sum(st["weighted_marks"] for st in chapter_stats.values()) or 1.0
        heatmap = []
        for st in sorted(chapter_stats.values(), key=lambda x: (-x["weighted_marks"], -x["question_count"], x["slug"])):
            heatmap.append(
                {
                    "slug": st["slug"],
                    "title": st["title"],
                    "question_count": st["question_count"],
                    "marks": st["marks"],
                    "marks_share_pct": round((st["weighted_marks"] / total_w_marks) * 100, 1),
                    "redraw_count": st["redraw_count"],
                }
            )

        arch_total = sum(archetype_totals.values()) or 1
        archetype_mix = [
            {"archetype": k, "count": v, "share_pct": round((v / arch_total) * 100, 1)}
            for k, v in sorted(archetype_totals.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        summaries.append(
            {
                "class": grade,
                "subject": subject,
                "exam_type": exam_type,
                "track_id": track_id,
                "taxonomy_available": bool(chapters),
                "paper_count": len(papers),
                "verified_paper_count": verified_papers,
                "years": sorted(set(years)),
                "avg_question_count": round(weighted_qs / (total_weight or 1.0), 1),
                "avg_total_marks": round(weighted_marks / (total_weight or 1.0), 1),
                "total_questions_analyzed": total_questions,
                "unmapped_questions": unmapped_questions,
                "redraw_spec_total": redraw_total,
                "latest_section_rules": section_rule_samples,
                "archetype_mix": archetype_mix,
                "chapter_heatmap": heatmap,
            }
        )

    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ai_tokens_used": 0,
        "priority_weights": PRIORITY_WEIGHTS,
        "groups": summaries,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute 0-AI-token cross-year paper patterns and chapter heatmaps.")
    ap.add_argument("--blueprints", type=Path, default=DEFAULT_BLUEPRINTS_PATH)
    ap.add_argument("--chapters", type=Path, default=DEFAULT_CHAPTERS_CONFIG)
    ap.add_argument("--out", type=Path, default=DEFAULT_PATTERNS_PATH)
    args = ap.parse_args(argv)

    bp_doc = json.loads(args.blueprints.read_text(encoding="utf-8"))
    taxonomy = load_chapter_taxonomy(args.chapters)
    patterns = build_patterns_summary(bp_doc.get("papers", []), taxonomy)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(patterns, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[saved] {args.out} ({len(patterns['groups'])} pattern groups, 0 AI tokens)")
    for g in patterns["groups"]:
        mapped = g["total_questions_analyzed"] - g["unmapped_questions"]
        print(
            f"  Class {g['class']} {g['subject']} ({g['exam_type']}): "
            f"{g['paper_count']} papers | {mapped}/{g['total_questions_analyzed']} Qs chapter-tagged | "
            f"{g['redraw_spec_total']} redraw specs"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
