#!/usr/bin/env python3
"""Lightweight read-only SQLite query helper for low-token downstream AI analysis."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(db_path)))
    conn.row_factory = sqlite3.Row
    return conn


def main() -> None:
    parser = argparse.ArgumentParser(description="Query per-track SQLite DB with minimal token output")
    parser.add_argument("--db", default=None, help="Path to SQLite database (defaults to data/dbs/<track>.db)")
    parser.add_argument("--track", help="Track ID (e.g. class_9_maths)")
    parser.add_argument("--channels", action="store_true", help="List top channels")
    parser.add_argument("--similar-channels", action="store_true", help="List similar channels")
    parser.add_argument("--top-requests", action="store_true", help="List top missing_or_request/both comments")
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

        if args.top_requests:
            rows = conn.execute(
                """
                SELECT c.video_id, v.title AS video_title, c.like_count, c.category,
                       c.matched_signals, c.signal_score, c.text
                FROM comments c
                JOIN videos v ON v.video_id = c.video_id
                WHERE v.track_id = ? AND c.category IN ('missing_or_request', 'both')
                ORDER BY c.signal_score DESC, c.like_count DESC
                LIMIT ?
                """,
                (args.track, args.limit),
            ).fetchall()
            print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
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
