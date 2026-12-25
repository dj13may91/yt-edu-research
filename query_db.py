#!/usr/bin/env python3
"""Lightweight read-only SQLite query helper for low-token downstream AI analysis."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.comment_rules import REQUEST_SUBTAGS, derive_request_subtags

TITLE_PATTERN_RULES = [
    ("one_shot", re.compile(r"\bone\s*shot\b", re.I)),
    ("full_chapter", re.compile(r"\bfull\s*chapter\b|\bcomplete\b", re.I)),
    ("ncert_solutions", re.compile(r"\bncert\s*solutions?\b|\bexercise\b|\bex\s*\.?\s*\d+", re.I)),
    ("important_questions", re.compile(r"\bimportant\s*(questions?|que|q)\b|\bmost\s*expected\b", re.I)),
    ("pyq", re.compile(r"\bpyq\b|\bprevious\s*year\b|\bexemplar\b", re.I)),
    ("revision", re.compile(r"\brevision\b|\bin\s+\d+\s*min", re.I)),
    ("ganita_prakash", re.compile(r"\bganita\s*prakash\b", re.I)),
]


def duration_bucket(duration_sec: Optional[int]) -> str:
    sec = int(duration_sec or 0)
    if sec < 300:
        return "<5m"
    if sec < 900:
        return "5-15m"
    if sec < 1800:
        return "15-30m"
    if sec < 3600:
        return "30-60m"
    return "1h+"


def thumbnail_url(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def _parse_iso_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_views_per_day(
    view_count: Optional[int],
    published_at: Optional[str],
    fetched_at: Optional[str],
) -> Optional[float]:
    pub = _parse_iso_dt(published_at)
    fet = _parse_iso_dt(fetched_at)
    if pub is None or fet is None or view_count is None:
        return None
    age_days = max((fet - pub).total_seconds() / 86400.0, 1.0)
    return round(float(view_count) / age_days, 1)


def extract_title_patterns(title: Optional[str]) -> List[str]:
    clean = title or ""
    return [label for label, pat in TITLE_PATTERN_RULES if pat.search(clean)]


def get_videos_with_metrics(
    conn: sqlite3.Connection,
    track_id: str,
    limit: int = 30,
    sort_by: str = "views",
) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT v.video_id, v.title, c.title AS channel_title, v.published_at, v.fetched_at,
               v.duration_sec, v.view_count, v.like_count, v.comment_count,
               t.status AS transcript_status
        FROM videos v
        LEFT JOIN channels c ON c.channel_id = v.channel_id
        LEFT JOIN transcripts t ON t.video_id = v.video_id
        WHERE v.track_id = ?
        """,
        (track_id,),
    ).fetchall()
    items: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["duration_bucket"] = duration_bucket(item.get("duration_sec"))
        item["thumbnail_url"] = thumbnail_url(item["video_id"])
        item["views_per_day"] = compute_views_per_day(
            item.get("view_count"), item.get("published_at"), item.get("fetched_at")
        )
        item["title_patterns"] = extract_title_patterns(item.get("title"))
        items.append(item)

    if sort_by == "views_per_day":
        items.sort(key=lambda x: (x.get("views_per_day") is not None, x.get("views_per_day") or 0.0), reverse=True)
    else:
        items.sort(key=lambda x: x.get("view_count") or 0, reverse=True)
    return items[:limit]


def get_chapter_coverage(conn: sqlite3.Connection, track_id: str) -> Dict[str, Any]:
    """Return chapter-wise saturation, caption coverage, views velocity, and top request sub-tags."""
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_chapters'"
    ).fetchone()
    if not has_table:
        return {
            "track_id": track_id,
            "error": "video_chapters table not present yet; run migrations or python -m src.chapter_tagger",
        }

    total_videos = int(
        conn.execute("SELECT COUNT(*) FROM videos WHERE track_id = ?", (track_id,)).fetchone()[0]
    )
    unmapped_videos = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM videos v
            WHERE v.track_id = ?
              AND NOT EXISTS (SELECT 1 FROM video_chapters vc WHERE vc.video_id = v.video_id)
            """,
            (track_id,),
        ).fetchone()[0]
    )
    multi_chapter_videos = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT vc.video_id
                FROM video_chapters vc
                JOIN videos v ON v.video_id = vc.video_id
                WHERE v.track_id = ?
                GROUP BY vc.video_id
                HAVING COUNT(DISTINCT vc.chapter_slug) > 1
            )
            """,
            (track_id,),
        ).fetchone()[0]
    )

    ch_rows = conn.execute(
        """
        SELECT vc.chapter_slug,
               GROUP_CONCAT(DISTINCT vc.syllabus_edition) AS editions,
               COUNT(DISTINCT v.video_id) AS video_count,
               SUM(CASE WHEN t.status = 'ok' THEN 1 ELSE 0 END) AS captions_ok,
               SUM(CASE WHEN t.status = 'no_captions' THEN 1 ELSE 0 END) AS no_captions,
               SUM(COALESCE(v.view_count, 0)) AS total_views
        FROM video_chapters vc
        JOIN videos v ON v.video_id = vc.video_id
        LEFT JOIN transcripts t ON t.video_id = v.video_id
        WHERE v.track_id = ?
        GROUP BY vc.chapter_slug
        ORDER BY total_views DESC
        """,
        (track_id,),
    ).fetchall()

    # Pre-aggregate request comments & sub-tags per chapter.
    req_rows = conn.execute(
        """
        SELECT vc.chapter_slug, c.matched_signals
        FROM video_chapters vc
        JOIN videos v ON v.video_id = vc.video_id
        JOIN comments c ON c.video_id = v.video_id
        WHERE v.track_id = ? AND c.category IN ('missing_or_request', 'both')
        """,
        (track_id,),
    ).fetchall()
    req_counts: Dict[str, int] = {}
    subtag_counts: Dict[str, Dict[str, int]] = {}
    for r in req_rows:
        slug = r["chapter_slug"]
        req_counts[slug] = req_counts.get(slug, 0) + 1
        st_map = subtag_counts.setdefault(slug, {})
        for st in derive_request_subtags(r["matched_signals"] or ""):
            st_map[st] = st_map.get(st, 0) + 1

    # Compute avg views_per_day per chapter.
    v_rows = conn.execute(
        """
        SELECT DISTINCT vc.chapter_slug, v.video_id, v.view_count, v.published_at, v.fetched_at
        FROM video_chapters vc
        JOIN videos v ON v.video_id = vc.video_id
        WHERE v.track_id = ?
        """,
        (track_id,),
    ).fetchall()
    vpd_map: Dict[str, List[float]] = {}
    for r in v_rows:
        vpd = compute_views_per_day(r["view_count"], r["published_at"], r["fetched_at"])
        if vpd is not None:
            vpd_map.setdefault(r["chapter_slug"], []).append(vpd)

    chapters: List[Dict[str, Any]] = []
    for r in ch_rows:
        slug = r["chapter_slug"]
        vpds = vpd_map.get(slug, [])
        avg_vpd = round(sum(vpds) / len(vpds), 1) if vpds else None
        top_st = dict(
            sorted(subtag_counts.get(slug, {}).items(), key=lambda kv: (-kv[1], kv[0]))[:4]
        )
        chapters.append(
            {
                "chapter_slug": slug,
                "videos": int(r["video_count"] or 0),
                "captions_ok": int(r["captions_ok"] or 0),
                "no_captions": int(r["no_captions"] or 0),
                "total_views": int(r["total_views"] or 0),
                "avg_views_per_day": avg_vpd,
                "request_comments": req_counts.get(slug, 0),
                "top_subtags": top_st,
                "editions": sorted(set((r["editions"] or "unknown").split(","))),
            }
        )

    return {
        "track_id": track_id,
        "total_videos": total_videos,
        "mapped_videos": total_videos - unmapped_videos,
        "unmapped_videos": unmapped_videos,
        "multi_chapter_videos": multi_chapter_videos,
        "chapters": chapters,
    }


def _connect(db_path: str) -> sqlite3.Connection:
    resolved = Path(db_path).resolve()
    conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_top_requests(
    conn: sqlite3.Connection,
    track_id: str,
    limit: int = 30,
    subtag: Optional[str] = None,
) -> List[Dict[str, Any]]:
    base_sql = """
        SELECT c.video_id, v.title AS video_title, c.like_count, c.category,
               c.matched_signals, c.signal_score, c.text
        FROM comments c
        JOIN videos v ON v.video_id = c.video_id
        WHERE v.track_id = ? AND c.category IN ('missing_or_request', 'both')
        ORDER BY c.signal_score DESC, c.like_count DESC
    """
    if subtag:
        rows = conn.execute(base_sql, (track_id,)).fetchall()
    else:
        rows = conn.execute(f"{base_sql}\nLIMIT ?", (track_id, limit)).fetchall()

    results: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        subtags = derive_request_subtags(item.get("matched_signals") or "")
        if subtag and subtag not in subtags:
            continue
        item["request_subtags"] = subtags
        results.append(item)
        if subtag and len(results) >= limit:
            break
    return results


def get_subtag_breakdown(conn: sqlite3.Connection, track_id: str) -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT c.matched_signals
        FROM comments c
        JOIN videos v ON v.video_id = c.video_id
        WHERE v.track_id = ? AND c.category IN ('missing_or_request', 'both')
        """,
        (track_id,),
    ).fetchall()

    counts: Dict[str, int] = {st: 0 for st in REQUEST_SUBTAGS}
    untagged = 0
    for r in rows:
        subtags = derive_request_subtags(r["matched_signals"] or "")
        if not subtags:
            untagged += 1
        for st in subtags:
            counts[st] = counts.get(st, 0) + 1

    sorted_counts = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return {
        "track_id": track_id,
        "total_request_comments": len(rows),
        "untagged_request_comments": untagged,
        "subtags": sorted_counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Query per-track SQLite DB with minimal token output")
    parser.add_argument("--db", default=None, help="Path to SQLite database (defaults to data/dbs/<track>.db)")
    parser.add_argument("--track", help="Track ID (e.g. class_9_maths)")
    parser.add_argument("--channels", action="store_true", help="List top channels")
    parser.add_argument("--similar-channels", action="store_true", help="List similar channels")
    parser.add_argument("--top-requests", action="store_true", help="List top missing_or_request/both comments")
    parser.add_argument(
        "--subtag",
        default=None,
        help=f"Optional sub-tag filter for --top-requests ({', '.join(REQUEST_SUBTAGS)})",
    )
    parser.add_argument(
        "--subtag-breakdown",
        action="store_true",
        help="Print counts per derived request sub-tag for --track",
    )
    parser.add_argument("--top-liked", action="store_true", help="List top liked/both comments")
    parser.add_argument("--coverage", action="store_true", help="Show chapter-wise coverage and gap report")
    parser.add_argument("--videos", action="store_true", help="List videos with derived packaging metrics")
    parser.add_argument(
        "--sort",
        choices=["views", "views_per_day"],
        default="views",
        help="Sort order for --videos (default: views)",
    )
    parser.add_argument("--limit", type=int, default=30, help="Row limit for comment/video queries")
    parser.add_argument("--video", help="Video ID to inspect chapter index")
    parser.add_argument("--chapters", action="store_true", help="Show chapter table for --video")
    parser.add_argument("--chapter", nargs=2, metavar=("VIDEO_ID", "INDEX"), help="Print one chapter transcript")
    args = parser.parse_args()

    if args.db:
        db_path = Path(args.db)
    elif args.track:
        db_path = Path("data/dbs") / f"{args.track}.db"
    else:
        dbs = sorted(p.stem for p in Path("data/dbs").glob("*.db")) if Path("data/dbs").exists() else []
        print(json.dumps({"tracks": dbs}, indent=2))
        return

    conn = _connect(str(db_path))
    try:
        if args.chapter:
            vid, idx = args.chapter[0], int(args.chapter[1])
            row = conn.execute(
                """
                SELECT tc.video_id, v.title AS video_title, tc.chapter_index, tc.title,
                       tc.start_sec, tc.end_sec, tc.word_count, tc.est_tokens, tc.text
                FROM transcript_chapters tc
                JOIN videos v ON v.video_id = tc.video_id
                WHERE tc.video_id = ? AND tc.chapter_index = ?
                """,
                (vid, idx),
            ).fetchone()
            print(json.dumps(dict(row) if row else {"error": "Chapter not found"}, indent=2, ensure_ascii=False))
            return

        if args.video and args.chapters:
            rows = conn.execute(
                """
                SELECT chapter_index, title, start_sec, end_sec, word_count, est_tokens
                FROM transcript_chapters
                WHERE video_id = ?
                ORDER BY chapter_index
                """,
                (args.video,),
            ).fetchall()
            print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
            return

        if not args.track:
            tracks = conn.execute("SELECT track_id, updated_at FROM tracks ORDER BY track_id").fetchall()
            print(json.dumps({"tracks": [dict(r) for r in tracks]}, indent=2))
            return

        if args.channels:
            rows = conn.execute(
                """
                SELECT tc.rank, c.channel_id, c.title, c.handle, c.subscriber_count, c.view_count, tc.relevance_score
                FROM track_channels tc
                JOIN channels c ON c.channel_id = tc.channel_id
                WHERE tc.track_id = ? AND tc.role = 'top'
                ORDER BY tc.rank
                """,
                (args.track,),
            ).fetchall()
            print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
            return

        if args.similar_channels:
            rows = conn.execute(
                """
                SELECT tc.rank, c.channel_id, c.title, c.handle, c.subscriber_count, tc.relevance_score
                FROM track_channels tc
                JOIN channels c ON c.channel_id = tc.channel_id
                WHERE tc.track_id = ? AND tc.role = 'similar'
                ORDER BY tc.rank
                """,
                (args.track,),
            ).fetchall()
            print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
            return

        if args.coverage:
            print(json.dumps(get_chapter_coverage(conn, args.track), indent=2, ensure_ascii=False))
            return

        if args.videos:
            rows = get_videos_with_metrics(conn, args.track, limit=args.limit, sort_by=args.sort)
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return

        if args.subtag_breakdown:
            print(json.dumps(get_subtag_breakdown(conn, args.track), indent=2, ensure_ascii=False))
            return

        if args.top_requests or args.subtag:
            rows = get_top_requests(conn, args.track, limit=args.limit, subtag=args.subtag)
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return

        if args.top_liked:
            rows = conn.execute(
                """
                SELECT c.video_id, v.title AS video_title, c.like_count, c.category,
                       c.matched_signals, c.signal_score, c.text
                FROM comments c
                JOIN videos v ON v.video_id = c.video_id
                WHERE v.track_id = ? AND c.category IN ('liked', 'both')
                ORDER BY c.signal_score DESC, c.like_count DESC
                LIMIT ?
                """,
                (args.track, args.limit),
            ).fetchall()
            print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
            return

        parser.print_help()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
