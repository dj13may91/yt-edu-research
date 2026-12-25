"""Zero-quota deterministic chapter tagger populating the video_chapters sidecar table."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from src.db import ResearchDB

DEFAULT_CHAPTERS_CONFIG = Path("config/chapters.yaml")


def load_chapters_config(path: Path = DEFAULT_CHAPTERS_CONFIG) -> Dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _compile_list(patterns: List[str]) -> List[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns if p]


def detect_syllabus_edition(
    title: str,
    tags_text: str,
    description: str,
    edition_patterns: Dict[str, List[str]],
) -> str:
    """Detect explicit syllabus edition cues without guessing from upload date."""
    blob = f"{title}\n{tags_text}\n{description}"
    for edition, pats in edition_patterns.items():
        if any(rx.search(blob) for rx in _compile_list(pats)):
            return edition
    return "unknown"


def match_video_chapters(
    video: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    edition_patterns: Dict[str, List[str]],
) -> List[Tuple[str, str, str, float]]:
    """Return list of (chapter_slug, syllabus_edition, match_source, confidence)."""
    title = str(video.get("title") or "")
    tags_raw = video.get("tags_json") or ""
    try:
        tags_list = json.loads(tags_raw) if isinstance(tags_raw, str) and tags_raw.startswith("[") else []
    except json.JSONDecodeError:
        tags_list = []
    tags_text = " ".join(str(t) for t in tags_list)
    description = str(video.get("description") or "")

    edition = detect_syllabus_edition(title, tags_text, description, edition_patterns)
    matches: List[Tuple[str, str, str, float]] = []

    for ch in chapters:
        slug = str(ch["slug"])
        rxs = _compile_list(ch.get("match_patterns") or [])
        if not rxs:
            continue
        if any(rx.search(title) for rx in rxs):
            matches.append((slug, edition, "title", 1.0))
        elif tags_text and any(rx.search(tags_text) for rx in rxs):
            matches.append((slug, edition, "tags", 0.8))
        elif description and any(rx.search(description) for rx in rxs):
            matches.append((slug, edition, "description", 0.6))

    return matches


def tag_track_chapters(
    db: ResearchDB,
    track_id: str,
    chapters_config: Dict[str, Any],
) -> Dict[str, Any]:
    """Deterministically tag videos for track_id into video_chapters (preserving manual rows)."""
    track_cfg = (chapters_config.get("tracks") or {}).get(track_id)
    if not track_cfg:
        raise ValueError(f"No chapter taxonomy configured for track '{track_id}'")
    chapters = track_cfg.get("chapters") or []
    edition_patterns = chapters_config.get("edition_patterns") or {}

    rows = db.conn.execute(
        "SELECT video_id, title, tags_json, description FROM videos WHERE track_id = ?",
        (track_id,),
    ).fetchall()
    track_video_ids = [r["video_id"] for r in rows]

    # Clear only non-manual rows for videos belonging to this track.
    if track_video_ids:
        placeholders = ",".join("?" for _ in track_video_ids)
        db.conn.execute(
            f"DELETE FROM video_chapters WHERE video_id IN ({placeholders}) AND match_source != 'manual'",
            track_video_ids,
        )

    inserted = 0
    mapped_videos = 0
    multi_chapter_videos = 0
    unmapped_videos = 0

    for row in rows:
        vid = row["video_id"]
        found = match_video_chapters(dict(row), chapters, edition_patterns)
        if not found:
            unmapped_videos += 1
            continue
        mapped_videos += 1
        if len(found) > 1:
            multi_chapter_videos += 1
        for slug, edition, source, confidence in found:
            db.conn.execute(
                """
                INSERT INTO video_chapters (video_id, chapter_slug, syllabus_edition, match_source, confidence)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(video_id, chapter_slug, syllabus_edition) DO UPDATE SET
                    match_source = CASE
                        WHEN video_chapters.match_source = 'manual' THEN video_chapters.match_source
                        ELSE excluded.match_source
                    END,
                    confidence = CASE
                        WHEN video_chapters.match_source = 'manual' THEN video_chapters.confidence
                        ELSE excluded.confidence
                    END
                """,
                (vid, slug, edition, source, confidence),
            )
            inserted += 1

    db.conn.commit()
    return {
        "track_id": track_id,
        "total_videos": len(rows),
        "mapped_videos": mapped_videos,
        "unmapped_videos": unmapped_videos,
        "multi_chapter_videos": multi_chapter_videos,
        "chapter_links_written": inserted,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Tag videos into video_chapters (0 quota)")
    parser.add_argument("--track", required=True, help="Track ID (e.g. class_9_maths)")
    parser.add_argument("--db", default=None, help="SQLite DB path (defaults to data/dbs/<track>.db)")
    parser.add_argument("--config", default=str(DEFAULT_CHAPTERS_CONFIG), help="Path to chapters.yaml")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    db_path = Path(args.db) if args.db else repo_root / "data" / "dbs" / f"{args.track}.db"
    cfg_path = Path(args.config)
    if not cfg_path.is_absolute():
        cfg_path = repo_root / cfg_path

    cfg = load_chapters_config(cfg_path)
    with ResearchDB(db_path) as db:
        summary = tag_track_chapters(db, args.track, cfg)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
