"""Deterministic 0-token YouTube Studio feedback importer (CTR, AVD, Search Terms).

Imports YouTube Studio CSV (or JSON) exports, maps videos & search terms to canonical
chapters from `config/chapters.yaml`, flags underperforming packaging (CTR) or retention
(AVD), and writes `data/exports/<track_id>/studio_feedback.json` for `seo_brief.py` and UI.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from src.db import utc_now

logger = logging.getLogger(__name__)

# Deterministic packaging / retention thresholds (calibrated for Indian K-12 edu YouTube)
DEFAULT_THRESHOLDS = {
    "high_impressions_min": 500,
    "high_impressions_low_ctr_pct": 4.0,
    "low_ctr_min_impressions": 100,
    "low_ctr_pct": 3.5,
    "low_avd_min_views": 50,
    "low_avd_pct": 30.0,
    "strong_min_views": 50,
    "strong_ctr_pct": 6.0,
    "strong_avd_pct": 45.0,
    "search_term_min_views": 10,
    "search_term_min_impressions": 50,
}


def _parse_number(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s in {"-", "--", "N/A", "n/a", "null"}:
        return None
    s = s.replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _parse_duration_sec(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(round(float(raw)))
    s = str(raw).strip()
    if not s or s in {"-", "--"}:
        return None
    if re.match(r"^\d+(\.\d+)?$", s):
        return int(round(float(s)))
    parts = s.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def _pick_col(row: Dict[str, Any], candidates: Tuple[str, ...]) -> Any:
    lowered = {str(k or "").strip().lower(): v for k, v in row.items()}
    for c in candidates:
        if c in lowered and str(lowered[c] or "").strip() != "":
            return lowered[c]
    # Substring fallback for slightly varying YouTube Studio localized column headers.
    for c in candidates:
        for k, v in lowered.items():
            if c in k and str(v or "").strip() != "":
                return v
    return None


def parse_studio_content_csv(csv_path: str | Path) -> List[Dict[str, Any]]:
    """Parse YouTube Studio Content/Reach CSV export into normalized video performance rows."""
    path = Path(csv_path)
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            vid = str(_pick_col(raw, ("content", "video", "video id", "video_id")) or "").strip()
            title = str(_pick_col(raw, ("video title", "title")) or "").strip()
            # Skip YouTube Studio's summary "Total" row.
            if vid.lower() == "total" or title.lower() == "total":
                continue
            if not title and not vid:
                continue
            views = _parse_number(_pick_col(raw, ("views",)))
            impressions = _parse_number(_pick_col(raw, ("impressions",)))
            ctr_pct = _parse_number(
                _pick_col(raw, ("impressions click-through rate (%)", "click-through rate", "ctr (%)", "ctr"))
            )
            avg_pct_viewed = _parse_number(
                _pick_col(raw, ("average percentage viewed (%)", "avg percentage viewed", "avd (%)", "avg_pct_viewed"))
            )
            avg_dur_sec = _parse_duration_sec(
                _pick_col(raw, ("average view duration", "avg view duration", "avg_view_duration_sec"))
            )
            watch_hours = _parse_number(_pick_col(raw, ("watch time (hours)", "watch_time_hours")))
            rows.append(
                {
                    "video_id": vid or None,
                    "title": title,
                    "views": int(round(views)) if views is not None else 0,
                    "impressions": int(round(impressions)) if impressions is not None else 0,
                    "ctr_pct": round(ctr_pct, 2) if ctr_pct is not None else None,
                    "avg_pct_viewed": round(avg_pct_viewed, 2) if avg_pct_viewed is not None else None,
                    "avg_view_duration_sec": avg_dur_sec,
                    "watch_time_hours": round(watch_hours, 2) if watch_hours is not None else None,
                }
            )
    return rows


def parse_studio_search_terms_csv(csv_path: str | Path) -> List[Dict[str, Any]]:
    """Parse YouTube Studio YouTube Search Terms CSV export."""
    path = Path(csv_path)
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            term = str(_pick_col(raw, ("search term", "traffic source", "query", "term")) or "").strip()
            if not term or term.lower() == "total":
                continue
            views = _parse_number(_pick_col(raw, ("views",)))
            impressions = _parse_number(_pick_col(raw, ("impressions",)))
            ctr_pct = _parse_number(
                _pick_col(raw, ("impressions click-through rate (%)", "click-through rate", "ctr"))
            )
            rows.append(
                {
                    "term": term,
                    "views": int(round(views)) if views is not None else 0,
                    "impressions": int(round(impressions)) if impressions is not None else 0,
                    "ctr_pct": round(ctr_pct, 2) if ctr_pct is not None else None,
                }
            )
    return rows


def _flag_video(row: Dict[str, Any], thresholds: Dict[str, float]) -> Tuple[List[str], List[str]]:
    flags: List[str] = []
    actions: List[str] = []
    impressions = int(row.get("impressions") or 0)
    views = int(row.get("views") or 0)
    ctr = row.get("ctr_pct")
    avd = row.get("avg_pct_viewed")

    if ctr is not None:
        if impressions >= thresholds["high_impressions_min"] and ctr < thresholds["high_impressions_low_ctr_pct"]:
            flags.append("high_impressions_low_ctr")
            actions.append("Refresh thumbnail + title hook (high impressions but CTR below 4%)")
        elif impressions >= thresholds["low_ctr_min_impressions"] and ctr < thresholds["low_ctr_pct"]:
            flags.append("low_ctr")
            actions.append("Test sharper title/thumbnail packaging (CTR below 3.5%)")

    if avd is not None and views >= thresholds["low_avd_min_views"] and avd < thresholds["low_avd_pct"]:
        flags.append("low_avd")
        actions.append("Tighten first 30s hook & pacing (AVD below 30%)")

    if (
        ctr is not None
        and avd is not None
        and views >= thresholds["strong_min_views"]
        and ctr >= thresholds["strong_ctr_pct"]
        and avd >= thresholds["strong_avd_pct"]
    ):
        flags.append("strong_performer")
        actions.append("Double down: link Shorts funnel & publish sequel/hard-Q follow-up")

    return flags, actions


def _compile_track_chapters(track_id: str, chapters_path: Path) -> List[Tuple[str, List[re.Pattern[str]]]]:
    if not chapters_path.exists():
        return []
    raw = yaml.safe_load(chapters_path.read_text(encoding="utf-8")) or {}
    ch_defs = ((raw.get("tracks") or {}).get(track_id) or {}).get("chapters") or []
    compiled: List[Tuple[str, List[re.Pattern[str]]]] = []
    for ch in ch_defs:
        slug = str(ch["slug"])
        pats: List[re.Pattern[str]] = []
        for p in ch.get("match_patterns") or []:
            try:
                pats.append(re.compile(p, re.I))
            except re.error:
                continue
        title = str(ch.get("title") or "").strip()
        if len(title) >= 5:
            pats.append(re.compile(re.escape(title), re.I))
        compiled.append((slug, pats))
    return compiled


def _match_slugs(text: str, compiled: List[Tuple[str, List[re.Pattern[str]]]]) -> List[str]:
    clean = str(text or "")
    if not clean:
        return []
    return [slug for slug, pats in compiled if any(p.search(clean) for p in pats)]


def analyze_studio_feedback(
    track_id: str,
    content_rows: List[Dict[str, Any]],
    search_term_rows: Optional[List[Dict[str, Any]]] = None,
    chapters_path: str | Path = "config/chapters.yaml",
    exports_root: str | Path = "data/exports",
    thresholds: Optional[Dict[str, float]] = None,
    write_file: bool = True,
) -> Dict[str, Any]:
    """Analyze Studio CTR/AVD/Search Terms per chapter and export studio_feedback.json."""
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)

    compiled = _compile_track_chapters(track_id, Path(chapters_path))
    by_chapter: Dict[str, Dict[str, Any]] = {}
    flagged_videos: List[Dict[str, Any]] = []

    def _ensure_ch(slug: str) -> Dict[str, Any]:
        if slug not in by_chapter:
            by_chapter[slug] = {
                "video_count": 0,
                "total_views": 0,
                "total_impressions": 0,
                "_ctrs": [],
                "_avds": [],
                "_titles_blob": [],
                "flags": {},
                "flagged_videos": [],
                "search_term_gaps": [],
            }
        return by_chapter[slug]

    for row in content_rows:
        title = str(row.get("title") or "")
        slugs = _match_slugs(title, compiled) or ["unmapped"]
        flags, actions = _flag_video(row, th)
        item = {
            "video_id": row.get("video_id"),
            "title": title,
            "chapter_slugs": slugs,
            "views": int(row.get("views") or 0),
            "impressions": int(row.get("impressions") or 0),
            "ctr_pct": row.get("ctr_pct"),
            "avg_pct_viewed": row.get("avg_pct_viewed"),
            "flags": flags,
            "recommended_actions": actions,
        }
        if any(f in {"high_impressions_low_ctr", "low_ctr", "low_avd"} for f in flags):
            flagged_videos.append(item)

        for slug in slugs:
            ch = _ensure_ch(slug)
            ch["video_count"] += 1
            ch["total_views"] += item["views"]
            ch["total_impressions"] += item["impressions"]
            if item["ctr_pct"] is not None:
                ch["_ctrs"].append(float(item["ctr_pct"]))
            if item["avg_pct_viewed"] is not None:
                ch["_avds"].append(float(item["avg_pct_viewed"]))
            ch["_titles_blob"].append(title.lower())
            for fl in flags:
                ch["flags"][fl] = ch["flags"].get(fl, 0) + 1
            if any(f in {"high_impressions_low_ctr", "low_ctr", "low_avd"} for f in flags):
                ch["flagged_videos"].append(
                    {
                        "video_id": item["video_id"],
                        "title": title,
                        "ctr_pct": item["ctr_pct"],
                        "avg_pct_viewed": item["avg_pct_viewed"],
                        "impressions": item["impressions"],
                        "views": item["views"],
                        "flags": flags,
                        "recommended_actions": actions,
                    }
                )

    # Map Studio search terms to chapters & detect search_term_gaps.
    for srow in search_term_rows or []:
        term = str(srow.get("term") or "").strip()
        views = int(srow.get("views") or 0)
        impressions = int(srow.get("impressions") or 0)
        if views < th["search_term_min_views"] and impressions < th["search_term_min_impressions"]:
            continue
        slugs = _match_slugs(term, compiled)
        if not slugs:
            continue
        tokens = [
            tok
            for tok in re.findall(r"[a-z0-9]+", term.lower())
            if len(tok) >= 4 and tok not in {"class", "maths", "math", "science", "physics", "ncert", "chapter", "cbse"}
        ]
        for slug in slugs:
            ch = _ensure_ch(slug)
            blob = " ".join(ch["_titles_blob"])
            if not tokens or any(tok not in blob for tok in tokens):
                ch["search_term_gaps"].append(
                    {
                        "term": term,
                        "views": views,
                        "impressions": impressions,
                        "ctr_pct": srow.get("ctr_pct"),
                    }
                )

    chapters_out: Dict[str, Dict[str, Any]] = {}
    for slug, ch in sorted(by_chapter.items()):
        avg_ctr = round(sum(ch["_ctrs"]) / len(ch["_ctrs"]), 2) if ch["_ctrs"] else None
        avg_avd = round(sum(ch["_avds"]) / len(ch["_avds"]), 2) if ch["_avds"] else None
        gaps = sorted(ch["search_term_gaps"], key=lambda x: (-x["views"], -x["impressions"]))[:8]
        chapters_out[slug] = {
            "video_count": ch["video_count"],
            "total_views": ch["total_views"],
            "total_impressions": ch["total_impressions"],
            "avg_ctr_pct": avg_ctr,
            "avg_pct_viewed": avg_avd,
            "flags": ch["flags"],
            "needs_refresh": bool(ch["flagged_videos"]),
            "flagged_videos": ch["flagged_videos"][:10],
            "search_term_gaps": gaps,
        }

    flagged_videos.sort(key=lambda x: (-x["impressions"], x["ctr_pct"] if x["ctr_pct"] is not None else 999.0))

    result = {
        "schema_version": 1,
        "track_id": track_id,
        "generated_at": utc_now(),
        "ai_tokens_used": 0,
        "summary": {
            "total_videos_analyzed": len(content_rows),
            "flagged_for_refresh": len(flagged_videos),
            "chapters_with_data": len([k for k in chapters_out if k != "unmapped"]),
            "chapters_needing_refresh": sum(
                1 for k, v in chapters_out.items() if k != "unmapped" and v["needs_refresh"]
            ),
            "total_search_term_gaps": sum(len(v["search_term_gaps"]) for v in chapters_out.values()),
        },
        "flagged_videos": flagged_videos[:25],
        "chapters": chapters_out,
    }

    if write_file:
        out_dir = Path(exports_root) / track_id
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "studio_feedback.json"
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        logger.info("Exported Studio feedback -> %s (%d videos analyzed)", out_path, len(content_rows))

    return result


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import YouTube Studio CTR/AVD/Search Terms CSV exports into chapter feedback."
    )
    parser.add_argument("--track", required=True, help="Track ID (e.g. class_9_maths)")
    parser.add_argument("--content-csv", required=True, help="Path to YouTube Studio Content/Reach CSV export")
    parser.add_argument("--search-terms-csv", default=None, help="Optional YouTube Studio Search Terms CSV export")
    parser.add_argument("--chapters-config", default="config/chapters.yaml", help="Path to chapters.yaml")
    parser.add_argument("--exports-root", default="data/exports", help="Exports root directory")
    parser.add_argument("--rebuild-seo-brief", action="store_true", help="Also rebuild seo_brief.json after import")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    content_rows = parse_studio_content_csv(args.content_csv)
    search_rows = parse_studio_search_terms_csv(args.search_terms_csv) if args.search_terms_csv else None

    report = analyze_studio_feedback(
        track_id=args.track,
        content_rows=content_rows,
        search_term_rows=search_rows,
        chapters_path=args.chapters_config,
        exports_root=args.exports_root,
        write_file=True,
    )

    if args.rebuild_seo_brief:
        from src.seo_brief import build_seo_brief

        build_seo_brief(args.track, exports_root=args.exports_root, write_file=True)

    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
