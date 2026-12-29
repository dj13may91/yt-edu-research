"""Deterministic (0-AI-token) Markdown report builder for tracks missing narrative reports.

Generates analysis_report.md and question_analysis_report.md from real exported
dataset_index.json, question_research.json, and autocomplete.json data so
Science and Physics tracks render full Overview, Gaps, and Reference Books views
in Edu Content Researcher alongside Maths.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List


def _fmt_views(n: Any) -> str:
    try:
        v = int(n or 0)
    except (TypeError, ValueError):
        return "0"
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if v >= 1_000:
        return f"{v / 1_000:.1f}K"
    return str(v)


def _human_track(track_id: str) -> str:
    return track_id.replace("_", " ").title()


def build_analysis_report(idx: Dict[str, Any], qr: Dict[str, Any], ac: Dict[str, Any]) -> str:
    tid = str(idx.get("track_id") or "")
    stats = idx.get("stats") or {}
    cc = idx.get("chapter_coverage") or {}
    chapters: List[Dict[str, Any]] = list(cc.get("chapters") or [])
    chapters_sorted = sorted(chapters, key=lambda r: -int(r.get("total_views") or 0))
    top_ch = list(idx.get("top_channels") or [])[:10]
    dur = stats.get("duration_buckets") or {}
    subtags = (idx.get("subtag_breakdown") or {}).get("counts") or {}
    if not subtags and isinstance(idx.get("subtag_breakdown"), dict):
        subtags = {
            k: v for k, v in idx["subtag_breakdown"].items() if isinstance(v, (int, float))
        }

    lines = [
        f"# {_human_track(tid)} — Market & Content Gaps Report",
        "",
        f"> Generated deterministically from `dataset_index.json` ({stats.get('top_channels', 0)} top channels · {stats.get('videos', 0)} videos · {stats.get('comments_total', 0):,} comments · {cc.get('mapped_videos', 0)}/{cc.get('total_videos', 0)} chapter-mapped).",
        "",
        "## 1. Landscape Overview",
        "",
        "| Rank | Channel | Handle | Subscribers | Views | Score |",
        "| ---: | --- | --- | ---: | ---: | ---: |",
    ]
    for c in top_ch:
        subs = int(c.get("subscriber_count") or 0)
        subs_s = f"{subs:,}" if subs > 0 else "—"
        lines.append(
            f"| {c.get('rank', '')} | {c.get('title', '')} | `{c.get('handle', '')}` | {subs_s} | {_fmt_views(c.get('view_count'))} | {float(c.get('relevance_score') or 0):.1f} |"
        )

    lines += [
        "",
        "### Duration Distribution",
        f"- `<30m`: **{dur.get('under_30m', 0)}** · `30m–1h`: **{dur.get('30m_to_1h', 0)}** · `1h–2h`: **{dur.get('1h_to_2h', 0)}** · `>2h`: **{dur.get('over_2h', 0)}**",
        "",
        "### Top Chapters by Views",
        "| Chapter | Videos | Total Views | Request Comments |",
        "| --- | ---: | ---: | ---: |",
    ]
    for ch in chapters_sorted[:12]:
        lines.append(
            f"| `{ch.get('chapter_slug', '')}` | {ch.get('videos', 0)} | {_fmt_views(ch.get('total_views'))} | {ch.get('request_comments', 0)} |"
        )

    lines += [
        "",
        "## 2. Content Gaps & Student Demand",
        "",
    ]
    if subtags:
        lines.append("### Comment Pain-Point Breakdown")
        for k, v in sorted(subtags.items(), key=lambda kv: -kv[1])[:8]:
            lines.append(f"- **{k.replace('_', ' ')}**: {int(v):,} comments")
        lines.append("")

    req_chapters = sorted(chapters, key=lambda r: -int(r.get("request_comments") or 0))[:5]
    if req_chapters and any(int(r.get("request_comments") or 0) > 0 for r in req_chapters):
        lines.append("### Highest-Request Chapters")
        for ch in req_chapters:
            rc = int(ch.get("request_comments") or 0)
            if rc <= 0:
                continue
            lines.append(
                f"- **`{ch.get('chapter_slug', '')}`** — {rc} request comments across {ch.get('videos', 0)} videos ({_fmt_views(ch.get('total_views'))} views)."
            )
        lines.append("")

    books_gap = [b for b in (qr.get("books_summary") or []) if float(b.get("gap_score") or 0) > 0][:5]
    if books_gap:
        lines.append("### Top Reference-Book Gaps")
        for b in books_gap:
            lines.append(
                f"- **{b.get('label', b.get('slug'))}** — gap `{float(b.get('gap_score') or 0):.2f}`, {b.get('supply_videos', 0)} supply videos, {b.get('demand_requests', 0)} requests, {b.get('autocomplete_hits', 0)} search hits."
            )
        lines.append("")

    ac_count = 0
    ac_chs = ac.get("chapters") or {}
    if isinstance(ac_chs, dict):
        ac_count = sum(len(v.get("suggestions") or []) for v in ac_chs.values() if isinstance(v, dict))
    elif isinstance(ac_chs, list):
        ac_count = sum(len(v.get("suggestions") or []) for v in ac_chs if isinstance(v, dict))

    lines += [
        "## 3. Format & Hook Notes",
        "",
        f"- **Autocomplete demand:** {ac_count} YouTube search suggestions captured across chapter seeds.",
        "- **Transcript status:** Not yet fetched for this track (run `--stages transcripts` when ready for hook/script mining).",
        "- **Recommended packaging:** Lead titles with `[Chapter] + [Class & Subject] + NCERT/CBSE`, pair animated concept lessons with 1-shot revisions and practice/PYQ sets.",
        "",
    ]
    return "\n".join(lines)


def build_question_report(qr: Dict[str, Any]) -> str:
    tid = str(qr.get("track_id") or "")
    ov = qr.get("overview") or {}
    books = list(qr.get("books_summary") or [])
    qtypes = list(qr.get("question_types_summary") or [])

    lines = [
        f"# {_human_track(tid)} — Question Types & Reference Books Report",
        "",
        f"> Deterministic extraction (`src/question_miner.py` + `config/question_taxonomy.yaml`): {ov.get('videos_scanned', ov.get('total_videos', 0))} videos · {ov.get('comments_scanned', ov.get('total_comments', 0)):,} comments.",
        "",
        "## 1. Reference Books (Supply vs. Demand)",
        "",
        "| Book | Supply Videos | Channels | Views | Demand Requests | Autocomplete | Gap Score |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in books[:12]:
        lines.append(
            f"| {b.get('label', b.get('slug'))} | {b.get('supply_videos', 0)} | {b.get('supply_channels', 0)} | {_fmt_views(b.get('supply_views'))} | {b.get('demand_requests', 0)} | {b.get('autocomplete_hits', 0)} | {float(b.get('gap_score') or 0):.2f} |"
        )

    lines += [
        "",
        "## 2. Question Types (Supply vs. Demand)",
        "",
        "| Question Type | Supply Videos | Channels | Views | Demand Requests | Autocomplete | Gap Score |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for q in qtypes[:12]:
        lines.append(
            f"| {q.get('label', q.get('slug'))} | {q.get('supply_videos', 0)} | {q.get('supply_channels', 0)} | {_fmt_views(q.get('supply_views'))} | {q.get('demand_requests', 0)} | {q.get('autocomplete_hits', 0)} | {float(q.get('gap_score') or 0):.2f} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_reports_for_track(track_dir: Path, *, overwrite: bool = False) -> Dict[str, bool]:
    idx_path = track_dir / "dataset_index.json"
    if not idx_path.exists():
        return {"analysis_report": False, "question_analysis_report": False}
    idx = json.loads(idx_path.read_text(encoding="utf-8"))
    qr_path = track_dir / "question_research.json"
    qr = json.loads(qr_path.read_text(encoding="utf-8")) if qr_path.exists() else {}
    ac_path = track_dir / "autocomplete.json"
    ac = json.loads(ac_path.read_text(encoding="utf-8")) if ac_path.exists() else {}

    wrote = {"analysis_report": False, "question_analysis_report": False}
    ar_path = track_dir / "analysis_report.md"
    if overwrite or not ar_path.exists():
        ar_path.write_text(build_analysis_report(idx, qr, ac), encoding="utf-8")
        wrote["analysis_report"] = True
    qar_path = track_dir / "question_analysis_report.md"
    if qr and (overwrite or not qar_path.exists()):
        qar_path.write_text(build_question_report(qr), encoding="utf-8")
        wrote["question_analysis_report"] = True
    return wrote


def main() -> None:
    parser = argparse.ArgumentParser(description="Build deterministic analysis reports for tracks missing them")
    parser.add_argument("--exports-root", type=Path, default=Path("data/exports"))
    parser.add_argument("--tracks", nargs="*", default=None)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    targets = args.tracks or sorted(p.name for p in args.exports_root.iterdir() if p.is_dir())
    for tid in targets:
        res = build_reports_for_track(args.exports_root / tid, overwrite=args.overwrite)
        if any(res.values()):
            print(f"{tid}: {res}")


if __name__ == "__main__":
    main()
