#!/usr/bin/env python3
"""Lightweight read-only SQLite query helper for low-token downstream AI analysis."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.comment_rules import REQUEST_SUBTAGS, derive_request_subtags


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
    parser.add_argument("--limit", type=int, default=30, help="Row limit for comment queries")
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
