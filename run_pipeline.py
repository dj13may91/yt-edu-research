#!/usr/bin/env python3
"""CLI entrypoint for the config-driven YouTube educational research pipeline."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

from src.comments import run_comments
from src.db import ResearchDB, utc_now
from src.discover import run_discover
from src.export import run_export
from src.transcripts import run_transcripts
from src.videos import run_videos
from src.yt_client import YouTubeClient

ALL_STAGES = ["discover", "videos", "comments", "transcripts", "export"]


def load_track_config(config_path: Path, track_id: str) -> Dict[str, Any]:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    tracks = raw.get("tracks", {})
    if track_id not in tracks:
        available = ", ".join(sorted(tracks.keys()))
        raise SystemExit(f"Unknown track '{track_id}'. Available tracks: {available}")
    return dict(tracks[track_id])


def git_sync(repo_root: Path, track_id: str, db_path: Path, summary: Dict[str, Any]) -> None:
    """Stage code + per-track DBs + exports, commit if changed, and push to origin main."""
    paths = [
        "config",
        "src",
        "tests",
        "run_pipeline.py",
        "query_db.py",
        "requirements.txt",
        "README.md",
        ".gitignore",
        "data/dbs",
        "data/exports",
    ]
    if db_path.is_relative_to(repo_root):
        rel = str(db_path.relative_to(repo_root))
        if rel not in paths:
            paths.append(rel)
    existing = [p for p in paths if (repo_root / p).exists()]
    subprocess.run(["git", "add", "-A", *existing], cwd=repo_root, check=True)
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo_root, check=True, capture_output=True, text=True
    )
    if not status.stdout.strip():
        logging.info("Git sync: nothing to commit.")
        return

    ts = utc_now()
    stats = summary.get("export", {}).get("stats", {})
    msg = (
        f"sync({track_id}): {ts} | "
        f"videos={stats.get('videos', '?')} "
        f"comments={stats.get('comments_total', '?')} "
        f"transcripts_ok={stats.get('transcripts_ok', '?')}"
    )
    subprocess.run(["git", "commit", "-m", msg], cwd=repo_root, check=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=repo_root, check=True)
    logging.info("Git sync complete: %s", msg)


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YouTube educational research pipeline (0 AI tokens)")
    parser.add_argument("--track", required=True, help="Track ID from config/tracks.yaml")
    parser.add_argument("--config", default="config/tracks.yaml", help="Path to tracks YAML config")
    parser.add_argument(
        "--db",
        default=None,
        help="Path to SQLite database (defaults to data/dbs/<track>.db for multi-subject scalability)",
    )
    parser.add_argument(
        "--stages",
        default=",".join(ALL_STAGES),
        help=f"Comma-separated stages ({','.join(ALL_STAGES)})",
    )
    parser.add_argument(
        "--videos-per-channel",
        type=int,
        default=None,
        help="Override videos_per_channel from config",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch comments/transcripts even if already present in DB",
    )
    parser.add_argument(
        "--no-api",
        action="store_true",
        help="Skip YouTube Data API and use zero-quota yt-dlp fallback for videos/comments",
    )
    parser.add_argument(
        "--git-sync",
        action="store_true",
        help="Commit and push code + SQLite DB + exports to origin main",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser.parse_args(argv)


def main(argv: List[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    repo_root = Path(__file__).resolve().parent
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = repo_root / config_path
    db_path = Path(args.db) if args.db else (repo_root / "data" / "dbs" / f"{args.track}.db")
    if not db_path.is_absolute():
        db_path = repo_root / db_path

    stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    invalid = [s for s in stages if s not in ALL_STAGES]
    if invalid:
        raise SystemExit(f"Invalid stages: {invalid}. Valid: {ALL_STAGES}")

    config = load_track_config(config_path, args.track)
    if args.videos_per_channel is not None:
        config["videos_per_channel"] = args.videos_per_channel

    need_yt_api = any(s in stages for s in ("discover", "videos", "comments"))
    client: YouTubeClient | None = None
    if need_yt_api and not args.no_api:
        try:
            client = YouTubeClient()
        except Exception as exc:
            if "discover" in stages:
                raise
            logging.warning("YouTube API unavailable (%s); continuing with zero-quota yt-dlp fallback", exc)
            client = None

    summary: Dict[str, Any] = {}
    with ResearchDB(db_path) as db:
        db.upsert_track(args.track, config)
        run_id = db.start_run(args.track, stages)

        try:
            if "discover" in stages:
                if client is None:
                    raise SystemExit("discover stage requires YouTube Data API (omit --no-api).")
                summary["discover"] = run_discover(client, db, args.track, config)
            else:
                promoted = db.promote_seed_channels(args.track, config.get("seed_channels") or [])
                if promoted:
                    logging.info("Promoted %d configured seed channels to role='top'", promoted)
            if "videos" in stages:
                summary["videos"] = run_videos(
                    client,
                    db,
                    args.track,
                    config,
                    videos_per_channel_override=args.videos_per_channel,
                    refresh=args.refresh,
                )
            if "comments" in stages:
                summary["comments"] = run_comments(
                    client,
                    db,
                    args.track,
                    config,
                    refresh=args.refresh,
                )
            if "transcripts" in stages:
                summary["transcripts"] = run_transcripts(
                    db,
                    args.track,
                    config,
                    refresh=args.refresh,
                )
            if "export" in stages:
                summary["export"] = run_export(
                    db,
                    args.track,
                    exports_root=repo_root / "data" / "exports",
                )
        finally:
            quota = client.quota_units if client is not None else 0
            db.finish_run(run_id, quota_units=quota, summary=summary)

    print(
        json.dumps(
            {
                "track": args.track,
                "stages": stages,
                "quota_units": client.quota_units if client is not None else 0,
                "summary": summary,
            },
            indent=2,
            ensure_ascii=False,
        )
    )

    if args.git_sync:
        git_sync(repo_root, args.track, db_path, summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
