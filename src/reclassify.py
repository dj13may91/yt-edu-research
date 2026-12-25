"""Zero-quota helper to reclassify stored comments in-place using updated comment rules."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.comment_rules import REQUEST_SUBTAGS, classify_comment, derive_request_subtags
from src.db import ResearchDB


def reclassify_comments(db: ResearchDB, track_id: Optional[str] = None) -> Dict[str, Any]:
    """Re-run deterministic rule classification on existing stored comments."""
    if track_id:
        rows = db.conn.execute(
            """
            SELECT c.comment_id, c.text, c.like_count, c.category, c.matched_signals, c.signal_score
            FROM comments c
            JOIN videos v ON v.video_id = c.video_id
            WHERE v.track_id = ?
            """,
            (track_id,),
        ).fetchall()
    else:
        rows = db.conn.execute(
            """
            SELECT comment_id, text, like_count, category, matched_signals, signal_score
            FROM comments
            """
        ).fetchall()

    updates: List[Tuple[str, str, float, str]] = []
    category_counts: Dict[str, int] = {"missing_or_request": 0, "liked": 0, "both": 0, "other": 0}
    subtag_counts: Dict[str, int] = {st: 0 for st in REQUEST_SUBTAGS}

    for row in rows:
        cls = classify_comment(str(row["text"] or ""), like_count=int(row["like_count"] or 0))
        new_cat = str(cls["category"])
        new_signals = str(cls["matched_signals"])
        new_score = float(cls["signal_score"])

        category_counts[new_cat] = category_counts.get(new_cat, 0) + 1
        for st in derive_request_subtags(new_signals):
            subtag_counts[st] = subtag_counts.get(st, 0) + 1

        old_cat = str(row["category"] or "")
        old_signals = str(row["matched_signals"] or "")
        old_score = float(row["signal_score"] or 0.0)
        if new_cat != old_cat or new_signals != old_signals or abs(new_score - old_score) > 1e-9:
            updates.append((new_cat, new_signals, new_score, str(row["comment_id"])))

    if updates:
        db.conn.executemany(
            """
            UPDATE comments
            SET category = ?, matched_signals = ?, signal_score = ?
            WHERE comment_id = ?
            """,
            updates,
        )
        db.conn.commit()

    return {
        "track_id": track_id,
        "total_comments": len(rows),
        "updated_comments": len(updates),
        "unchanged_comments": len(rows) - len(updates),
        "categories": category_counts,
        "subtags": subtag_counts,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-quota comment reclassification for a research SQLite DB")
    parser.add_argument("--db", default=None, help="Path to SQLite database (defaults to data/dbs/<track>.db)")
    parser.add_argument("--track", default=None, help="Optional track_id filter")
    args = parser.parse_args(argv)

    if args.db:
        db_path = Path(args.db)
    elif args.track:
        db_path = Path("data/dbs") / f"{args.track}.db"
    else:
        raise SystemExit("Provide --db or --track")

    with ResearchDB(db_path) as db:
        result = reclassify_comments(db, track_id=args.track)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
