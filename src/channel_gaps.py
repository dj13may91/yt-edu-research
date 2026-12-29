"""Zero-quota channel coverage & gap analyzer for @motionpadhai (Frame Sutra).

Fetches public playlists, long videos, and Shorts via yt-dlp (or reads a saved
snapshot JSON via --input), maps each item to tracks/chapters in
config/chapters.yaml, cross-references research exports
(dataset_index.json, question_research.json, autocomplete.json), and writes
data/exports/channel_gaps.json powering the "My Channel" tab in Edu Content
Researcher.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

# Title/playlist aliases for NCERT Ganita Manjari / newer textbook chapter names
# that map cleanly onto canonical chapter slugs in config/chapters.yaml.
CHANNEL_CHAPTER_ALIASES: Dict[str, List[Tuple[str, str]]] = {
    "class_9_maths": [
        (r"orienting\s*yourself|coordinates?\s*practice|quadrants?|axes,\s*origin|distance\s*(?:formula|between\s*(?:two\s*)?points)|reflection\s*keeps\s*lengths|exact\s*address|\bch\s*0?1\b", "coordinate_geometry"),
        (r"linear\s*polynomials?|from\s*expressions\s*to\s*polynomials?|linear\s*patterns|linear\s*growth|slope\s*signs|plotting\s*a\s*line|find\s*a\s*&\s*b|algebraic\s*identities|splitting\s*the\s*middle|\bch\s*0?[24]\b", "polynomials"),
        (r"world\s*of\s*numbers|birth\s*of\s*zero|brahmagupta|rational\s*numbers|number\s*line\s*&\s*absolute|density|irrational\s*numbers|repeating\s*decimals|\bch\s*0?3\b", "number_systems"),
        (r"what\s*is\s*a\s*circle|equal\s*chords|perpendicular\s*to\s*a\s*chord|circumcircle|circles\s*through\s*two\s*points|circles\s*worksheet|\bch\s*0?5\b", "circles"),
        (r"perimeter\s*&\s*area|heron'?s\s*formula|brahmagupta'?s\s*formula|median\s*halves\s*the\s*area|squaring\s*a\s*rectangle|sectors?\s*&\s*segments|chasing\s*[πpi]|race\s*track\s*stagger|\bch\s*0?6\b", "herons_formula"),
        (r"propositions?\s*and\s*(?:their\s*)?converses?|if[- ]then\s*and\s*the\s*converse|counterexamples?|proving\s*both\s*directions|\bch\s*0?9\b", "euclids_geometry"),
        (r"how\s*quantities\s*combine|understanding\s*data|average\s*of\s*averages|\bch\s*10\b", "statistics"),
        (r"\bquadrilaterals?\b|\bch\s*12\b", "quadrilaterals"),
        (r"two\s*variables,\s*one\s*line|\bch\s*13\b", "linear_equations_two_variables"),
        (r"math\s*of\s*space|surface\s*area\s*and\s*volume|\bch\s*14\b", "surface_areas_volumes"),
    ],
}

FORMAT_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("one_shot", re.compile(r"one[- ]?shot|chapter\s*revision|full\s*chapter|complete\s*chapter|all\s*chapters", re.I)),
    ("quick_test", re.compile(r"quick\s*test|quiz|mock\s*test|test\s*intro|practice\s*and\s*test|worksheet\s*&\s*(?:chapter\s*)?test", re.I)),
    ("practice", re.compile(r"practice|solutions?|questions?|pyq|exemplar|rd\s*sharma|rs\s*aggarwal|exercise", re.I)),
]


def _item_visibility(item: Dict[str, Any]) -> str:
    st = str(item.get("privacy_status") or "public").lower()
    if item.get("publish_at"):
        return "scheduled"
    if st == "private":
        return "private"
    if st == "unlisted":
        return "unlisted"
    return "public"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _detect_track_id(text: str, tracks_cfg: Dict[str, Any]) -> Optional[str]:
    low = (text or "").lower()
    grade_m = re.search(r"class\s*(\d{1,2})|\b(\d{1,2})th\b", low)
    if not grade_m:
        return None
    grade = grade_m.group(1) or grade_m.group(2)
    if re.search(r"\bmaths?\b|mathematics|ganita", low):
        cand = f"class_{grade}_maths"
        if cand in tracks_cfg:
            return cand
    if re.search(r"\bphysics\b", low) and "physics wallah" not in low:
        cand = f"class_{grade}_physics"
        if cand in tracks_cfg:
            return cand
    if re.search(r"\bscience\b|\bchemistry\b|\bbiology\b", low):
        cand = f"class_{grade}_science"
        if cand in tracks_cfg:
            return cand
    return None


def _detect_format(item: Dict[str, Any], tab_hint: str) -> str:
    if tab_hint == "shorts":
        return "short"
    title = str(item.get("title") or "")
    for fmt, pat in FORMAT_PATTERNS:
        if pat.search(title):
            return fmt
    dur = item.get("duration")
    if isinstance(dur, (int, float)) and 0 < dur <= 90:
        return "quick_test"
    return "long_lesson"


def _detect_chapter_slug(
    text: str,
    track_id: str,
    chapters_cfg: Dict[str, Any],
) -> Optional[str]:
    t = text or ""
    for pat_s, slug in CHANNEL_CHAPTER_ALIASES.get(track_id, []):
        if re.search(pat_s, t, re.I):
            return slug
    ch_list = (chapters_cfg.get(track_id) or {}).get("chapters") or []
    for ch in ch_list:
        for pat_s in ch.get("match_patterns") or []:
            try:
                if re.search(pat_s, t, re.I):
                    return str(ch["slug"])
            except re.error:
                continue
        title = str(ch.get("title") or "")
        if title and title.lower() in t.lower():
            return str(ch["slug"])
    return None


def fetch_channel_catalog_yt_dlp(handle: str) -> Dict[str, Any]:
    """Fetch public playlists, videos, and Shorts for a YouTube channel via yt-dlp."""
    import yt_dlp

    clean = handle.strip()
    if not clean.startswith("@"):
        clean = f"@{clean}"
    base = f"https://www.youtube.com/{clean}"
    opts = {"quiet": True, "extract_flat": True, "skip_download": True}

    def _grab(tab: str) -> List[Dict[str, Any]]:
        url = f"{base}/{tab}"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            entries = info.get("entries") or []
            out: List[Dict[str, Any]] = []
            for e in entries:
                if not e:
                    continue
                out.append(
                    {
                        "id": str(e.get("id") or ""),
                        "title": str(e.get("title") or ""),
                        "duration": e.get("duration"),
                        "view_count": e.get("view_count"),
                        "url": str(e.get("url") or f"https://www.youtube.com/watch?v={e.get('id') or ''}"),
                    }
                )
            return out
        except Exception as exc:
            logger.warning("yt-dlp failed for %s: %s", url, exc)
            return []

    return {
        "handle": clean,
        "fetched_at": utc_now(),
        "playlists": _grab("playlists"),
        "videos": _grab("videos"),
        "shorts": _grab("shorts"),
    }


def analyze_channel_gaps(
    catalog: Dict[str, Any],
    *,
    tracks_cfg: Dict[str, Any],
    chapters_cfg: Dict[str, Any],
    exports_root: Path,
    taxonomy_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Cross-reference channel catalog against research exports and return gap JSON."""
    taxonomy_cfg = taxonomy_cfg or {}
    books_tax = taxonomy_cfg.get("books") or []
    qtypes_tax = taxonomy_cfg.get("question_types") or []

    # 1. Classify all channel items (videos + shorts + playlists).
    classified_items: List[Dict[str, Any]] = []
    chapter_formats: Dict[Tuple[str, str], Dict[str, int]] = {}
    chapter_items: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    chapter_vis: Dict[Tuple[str, str], Dict[str, int]] = {}
    track_item_counts: Dict[str, Dict[str, int]] = {}
    covered_book_slugs: Dict[str, set[str]] = {}
    covered_qtype_slugs: Dict[str, set[str]] = {}

    for tab_key in ("videos", "shorts"):
        for item in catalog.get(tab_key) or []:
            title = str(item.get("title") or "")
            tid = _detect_track_id(title, tracks_cfg)
            slug = _detect_chapter_slug(title, tid, chapters_cfg) if tid else None
            fmt = _detect_format(item, tab_key)
            vis = _item_visibility(item)
            rec = {
                "id": item.get("id", ""),
                "title": title,
                "tab": tab_key,
                "format": fmt,
                "visibility": vis,
                "publish_at": item.get("publish_at"),
                "track_id": tid,
                "chapter_slug": slug,
                "duration": item.get("duration"),
                "view_count": item.get("view_count"),
            }
            classified_items.append(rec)
            if tid:
                tc = track_item_counts.setdefault(tid, {"videos": 0, "shorts": 0})
                tc[tab_key] = tc.get(tab_key, 0) + 1
                # Book/qtype presence on channel
                for b in books_tax:
                    if any(re.search(p, title, re.I) for p in b.get("patterns") or []):
                        covered_book_slugs.setdefault(tid, set()).add(str(b["slug"]))
                for qt in qtypes_tax:
                    if any(re.search(p, title, re.I) for p in qt.get("patterns") or []):
                        covered_qtype_slugs.setdefault(tid, set()).add(str(qt["slug"]))
                if slug:
                    fmts = chapter_formats.setdefault(
                        (tid, slug),
                        {"long_lesson": 0, "one_shot": 0, "practice": 0, "quick_test": 0, "short": 0},
                    )
                    fmts[fmt] = fmts.get(fmt, 0) + 1
                    cv = chapter_vis.setdefault((tid, slug), {"public": 0, "scheduled": 0, "private": 0, "unlisted": 0})
                    cv[vis] = cv.get(vis, 0) + 1
                    chapter_items.setdefault((tid, slug), []).append(rec)

    classified_playlists: List[Dict[str, Any]] = []
    for pl in catalog.get("playlists") or []:
        title = str(pl.get("title") or "")
        tid = _detect_track_id(title, tracks_cfg)
        slug = _detect_chapter_slug(title, tid, chapters_cfg) if tid else None
        classified_playlists.append(
            {
                "id": pl.get("id", ""),
                "title": title,
                "track_id": tid,
                "chapter_slug": slug,
                "privacy_status": pl.get("privacy_status", "public"),
                "item_count": pl.get("item_count"),
            }
        )

    # 2. Build per-track coverage, chapter matrix, book/qtype gaps, and production queue.
    track_summaries: List[Dict[str, Any]] = []
    chapter_rows: List[Dict[str, Any]] = []
    book_qtype_gaps: List[Dict[str, Any]] = []
    produce_queue: List[Dict[str, Any]] = []

    for tid in tracks_cfg.keys():
        track_dir = exports_root / tid
        idx_path = track_dir / "dataset_index.json"
        if not idx_path.exists():
            continue
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        qr_path = track_dir / "question_research.json"
        qr = json.loads(qr_path.read_text(encoding="utf-8")) if qr_path.exists() else {}
        ac_path = track_dir / "autocomplete.json"
        ac = json.loads(ac_path.read_text(encoding="utf-8")) if ac_path.exists() else {}

        cc_list = (idx.get("chapter_coverage") or {}).get("chapters") or []
        cc_by_slug = {str(r.get("chapter_slug")): r for r in cc_list}
        ac_chapters = ac.get("chapters") or {}
        if isinstance(ac_chapters, list):
            ac_by_slug = {str(r.get("slug") or r.get("chapter_slug")): r for r in ac_chapters}
        else:
            ac_by_slug = ac_chapters

        ch_defs = (chapters_cfg.get(tid) or {}).get("chapters") or []
        covered_ch = 0
        missing_ch = 0
        t_counts = track_item_counts.get(tid, {"videos": 0, "shorts": 0})
        has_channel_content = (t_counts["videos"] + t_counts["shorts"]) > 0

        for ch in ch_defs:
            slug = str(ch["slug"])
            ch_title = str(ch.get("title") or slug)
            ch_no = ch.get("ncert_chapter_no")
            fmts = chapter_formats.get(
                (tid, slug),
                {"long_lesson": 0, "one_shot": 0, "practice": 0, "quick_test": 0, "short": 0},
            )
            total_my = sum(fmts.values())
            vis_counts = chapter_vis.get((tid, slug), {"public": 0, "scheduled": 0, "private": 0, "unlisted": 0})
            if total_my > 0:
                covered_ch += 1
            else:
                missing_ch += 1

            m = cc_by_slug.get(slug) or {}
            ac_info = ac_by_slug.get(slug) or {}
            ac_hits = len(ac_info.get("suggestions") or []) if isinstance(ac_info, dict) else 0
            demand_views = int(m.get("total_views") or 0)
            req_comments = int(m.get("request_comments") or 0)
            comp_videos = int(m.get("videos") or 0)

            missing_formats: List[str] = []
            if total_my == 0:
                missing_formats = ["long_lesson", "one_shot", "practice", "short"]
            else:
                if fmts.get("one_shot", 0) == 0:
                    missing_formats.append("one_shot")
                if fmts.get("practice", 0) == 0:
                    missing_formats.append("practice")
                if fmts.get("quick_test", 0) == 0:
                    missing_formats.append("quick_test")
                if fmts.get("short", 0) == 0:
                    missing_formats.append("short")

            chapter_rows.append(
                {
                    "track_id": tid,
                    "chapter_slug": slug,
                    "chapter_title": ch_title,
                    "ncert_chapter_no": ch_no,
                    "status": "covered" if total_my > 0 else "missing",
                    "my_total": total_my,
                    "visibility": vis_counts,
                    "formats": fmts,
                    "missing_formats": missing_formats,
                    "competitor_videos": comp_videos,
                    "competitor_views": demand_views,
                    "request_comments": req_comments,
                    "autocomplete_hits": ac_hits,
                }
            )

            # Queue items: prioritize active channel tracks first (e.g. class_9_maths),
            # then high-demand missing chapters across other tracks.
            if total_my == 0 and (demand_views > 0 or has_channel_content):
                priority = (100000 if has_channel_content else 0) + (demand_views / 100000.0) + (req_comments * 2.0) + (ac_hits * 5.0)
                produce_queue.append(
                    {
                        "priority_score": round(priority, 1),
                        "category": "missing_chapter",
                        "track_id": tid,
                        "chapter_slug": slug,
                        "title": f"{ch_title}",
                        "suggested_format": "Concept Series + One-Shot + Shorts",
                        "reason": f"{comp_videos} competitor videos, {demand_views:,} views, {req_comments} request comments",
                        "demand_views": demand_views,
                        "request_comments": req_comments,
                        "active_track": has_channel_content,
                    }
                )
            elif total_my > 0 and missing_formats:
                priority = 50000 + (demand_views / 100000.0) + (req_comments * 1.5)
                produce_queue.append(
                    {
                        "priority_score": round(priority, 1),
                        "category": "missing_format",
                        "track_id": tid,
                        "chapter_slug": slug,
                        "title": f"{ch_title}: add {', '.join(missing_formats)}",
                        "suggested_format": ", ".join(missing_formats),
                        "reason": f"Already have {total_my} uploads; missing {', '.join(missing_formats)} ({demand_views:,} market views)",
                        "demand_views": demand_views,
                        "request_comments": req_comments,
                        "active_track": True,
                    }
                )

        # Books & question-type gaps from question_research.json
        for kind, key, cov_set in (
            ("book", "books_summary", covered_book_slugs.get(tid, set())),
            ("question_type", "question_types_summary", covered_qtype_slugs.get(tid, set())),
        ):
            for row in (qr.get(key) or [])[:8]:
                slug = str(row.get("slug") or "")
                gap = float(row.get("gap_score") or 0.0)
                on_channel = slug in cov_set
                if gap <= 0 and not row.get("demand_requests"):
                    continue
                book_qtype_gaps.append(
                    {
                        "track_id": tid,
                        "kind": kind,
                        "slug": slug,
                        "label": str(row.get("label") or slug),
                        "on_channel": on_channel,
                        "supply_videos": int(row.get("supply_videos") or 0),
                        "demand_requests": int(row.get("demand_requests") or 0),
                        "autocomplete_hits": int(row.get("autocomplete_hits") or 0),
                        "gap_score": round(gap, 2),
                    }
                )
                if not on_channel and has_channel_content and gap >= 8.0:
                    produce_queue.append(
                        {
                            "priority_score": round(80000 + gap * 100, 1),
                            "category": f"missing_{kind}",
                            "track_id": tid,
                            "chapter_slug": None,
                            "title": f"{row.get('label') or slug} ({tid})",
                            "suggested_format": "Dedicated Practice / PYQ Series",
                            "reason": f"Gap score {gap:.1f} · {int(row.get('demand_requests') or 0)} requests · {int(row.get('autocomplete_hits') or 0)} autocomplete hits · 0 uploads on channel",
                            "demand_views": int(row.get("supply_views") or 0),
                            "request_comments": int(row.get("demand_requests") or 0),
                            "active_track": True,
                        }
                    )

        track_summaries.append(
            {
                "track_id": tid,
                "active_on_channel": has_channel_content,
                "my_videos": t_counts["videos"],
                "my_shorts": t_counts["shorts"],
                "total_chapters": len(ch_defs),
                "covered_chapters": covered_ch,
                "missing_chapters": missing_ch,
                "has_question_research": bool(qr),
                "has_autocomplete": bool(ac),
            }
        )

    for pl in classified_playlists:
        if pl.get("item_count") == 0:
            produce_queue.append(
                {
                    "priority_score": 90000.0,
                    "category": "empty_playlist",
                    "track_id": pl.get("track_id") or "class_9_maths",
                    "chapter_slug": pl.get("chapter_slug"),
                    "title": f"Fill empty playlist: {pl['title']}",
                    "suggested_format": "Shorts",
                    "reason": "Playlist exists on @motionpadhai with 0 items",
                    "demand_views": 0,
                    "request_comments": 0,
                    "active_track": True,
                }
            )

    produce_queue.sort(key=lambda r: -r["priority_score"])
    book_qtype_gaps.sort(key=lambda r: (r["on_channel"], -r["gap_score"]))

    return {
        "generated_at": utc_now(),
        "channel": {
            "handle": catalog.get("handle", "@motionpadhai"),
            "fetched_at": catalog.get("fetched_at"),
            "playlist_count": len(classified_playlists),
            "video_count": len(catalog.get("videos") or []),
            "short_count": len(catalog.get("shorts") or []),
            "playlists": classified_playlists,
            "items": classified_items,
        },
        "summary": {
            "tracks_total": len(track_summaries),
            "tracks_active": sum(1 for t in track_summaries if t["active_on_channel"]),
            "chapters_covered": sum(t["covered_chapters"] for t in track_summaries),
            "chapters_missing": sum(t["missing_chapters"] for t in track_summaries),
            "queue_total": len(produce_queue),
            "public_items": sum(1 for r in classified_items if r.get("visibility") == "public"),
            "scheduled_items": sum(1 for r in classified_items if r.get("visibility") == "scheduled"),
            "private_items": sum(1 for r in classified_items if r.get("visibility") == "private"),
        },
        "tracks": track_summaries,
        "chapters": chapter_rows,
        "book_qtype_gaps": book_qtype_gaps,
        "produce_queue": produce_queue[:80],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze @motionpadhai coverage vs identified content gaps")
    parser.add_argument("--handle", default="@motionpadhai", help="YouTube channel handle")
    parser.add_argument("--input", type=Path, default=None, help="Optional saved catalog JSON instead of calling yt-dlp")
    parser.add_argument("--output", type=Path, default=Path("data/exports/channel_gaps.json"))
    parser.add_argument("--snapshot-out", type=Path, default=None, help="Optional path to save raw catalog JSON")
    parser.add_argument("--tracks-config", type=Path, default=Path("config/tracks.yaml"))
    parser.add_argument("--chapters-config", type=Path, default=Path("config/chapters.yaml"))
    parser.add_argument("--taxonomy-config", type=Path, default=Path("config/question_taxonomy.yaml"))
    parser.add_argument("--exports-root", type=Path, default=Path("data/exports"))
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    if args.input and args.input.exists():
        catalog = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        catalog = fetch_channel_catalog_yt_dlp(args.handle)
        if args.snapshot_out:
            args.snapshot_out.parent.mkdir(parents=True, exist_ok=True)
            args.snapshot_out.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")

    tracks_cfg = (yaml.safe_load(args.tracks_config.read_text(encoding="utf-8")) or {}).get("tracks") or {}
    chapters_cfg = (yaml.safe_load(args.chapters_config.read_text(encoding="utf-8")) or {}).get("tracks") or {}
    taxonomy_cfg = yaml.safe_load(args.taxonomy_config.read_text(encoding="utf-8")) or {}

    result = analyze_channel_gaps(
        catalog,
        tracks_cfg=tracks_cfg,
        chapters_cfg=chapters_cfg,
        exports_root=args.exports_root,
        taxonomy_cfg=taxonomy_cfg,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
