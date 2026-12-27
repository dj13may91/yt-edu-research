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
from src.discover import load_chapter_queries, plan_gap_discovery, run_discover
from src.export import run_export
from src.question_miner import run_question_mining
from src.reclassify import reclassify_comments
from src.transcripts import run_transcripts
from src.videos import run_videos
from src.yt_client import YouTubeClient

ALL_STAGES = ["discover", "videos", "comments", "transcripts", "questions", "export"]


def load_track_config(config_path: Path, track_id: str) -> Dict[str, Any]:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    tracks = raw.get("tracks", {})
    if track_id not in tracks:
        available = ", ".join(sorted(tracks.keys()))
        raise SystemExit(f"Unknown track '{track_id}'. Available tracks: {available}")
    return dict(tracks[track_id])


def git_sync(
    repo_root: Path,
    track_id: str,
    db_path: Path,
    summary: Dict[str, Any],
    dry_run: bool = False,
) -> None:
    """Stage only the active track's DB + exports, commit on a feature branch, and push HEAD."""
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if branch in {"main", "master"}:
        raise SystemExit(
            f"Refusing to run --git-sync directly on protected branch '{branch}'. "
            f"Create a branch first (e.g. git checkout -b data/{track_id}-sync)."
        )

    paths: List[str] = [f"data/exports/{track_id}"]
    if db_path.is_relative_to(repo_root):
        paths.append(str(db_path.relative_to(repo_root)))
    else:
        paths.append(f"data/dbs/{track_id}.db")

    existing = [p for p in paths if (repo_root / p).exists()]
    if not existing:
        logging.info("Git sync: no track DB/export paths found to stage.")
        return

    if dry_run:
        logging.info("Git sync (dry-run): branch=%s paths=%s", branch, existing)
        return

    subprocess.run(["git", "add", "-A", "--", *existing], cwd=repo_root, check=True)
    status = subprocess.run(
        ["git", "status", "--porcelain", "--", *existing],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    )
    if not status.stdout.strip():
        logging.info("Git sync: nothing to commit for %s.", track_id)
        return

    ts = utc_now()
    stats = summary.get("export", {}).get("stats", {})
    msg = (
        f"sync({track_id}): {ts} | "
        f"videos={stats.get('videos', '?')} "
        f"comments={stats.get('comments_total', '?')} "
        f"transcripts_ok={stats.get('transcripts_ok', '?')}"
    )
    subprocess.run(["git", "commit", "-m", msg, "--", *existing], cwd=repo_root, check=True)
    subprocess.run(["git", "push", "-u", "origin", branch], cwd=repo_root, check=True)
    logging.info("Git sync complete on branch %s: %s", branch, msg)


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
        "--retry-no-captions",
        action="store_true",
        help="Retry transcripts previously marked no_captions (skipping ok and error)",
    )
    parser.add_argument(
        "--no-api",
        action="store_true",
        help="Skip YouTube Data API and use zero-quota yt-dlp fallback for videos/comments",
    )
    parser.add_argument(
        "--reclassify-comments",
        action="store_true",
        help="Reclassify stored comments in-place with zero API quota and exit",
    )
    parser.add_argument(
        "--git-sync",
        action="store_true",
        help="Commit and push only the active track DB + exports on a feature branch",
    )
    parser.add_argument(
        "--chapter",
        default=None,
        help="Optional canonical chapter slug from config/chapters.yaml for gap-only discovery",
    )
    parser.add_argument(
        "--max-quota-units",
        type=int,
        default=None,
        help="Cap estimated YouTube Data API search quota units for discovery (100 units/query)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview gap-discovery queries/quota or git-sync actions without mutating state",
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

    if args.reclassify_comments:
        with ResearchDB(db_path) as db:
            res = reclassify_comments(db, track_id=args.track)
        print(json.dumps({"track": args.track, "quota_units": 0, "reclassify": res}, indent=2, ensure_ascii=False))
        return 0

    stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    invalid = [s for s in stages if s not in ALL_STAGES]
    if invalid:
        raise SystemExit(f"Invalid stages: {invalid}. Valid: {ALL_STAGES}")

    config = load_track_config(config_path, args.track)
    if args.videos_per_channel is not None:
        config["videos_per_channel"] = args.videos_per_channel

    if "discover" in stages and (args.chapter or args.max_quota_units is not None):
        raw_queries = list(config.get("queries") or [])
        if args.chapter:
            chapters_path = repo_root / "config" / "chapters.yaml"
            raw_queries = load_chapter_queries(args.track, args.chapter, chapters_path=chapters_path)
        plan = plan_gap_discovery(
            raw_queries,
            max_quota_units=args.max_quota_units,
            use_api=not args.no_api,
        )
        config["queries"] = plan["selected_queries"]
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "track": args.track,
                        "chapter": args.chapter,
                        "dry_run": True,
                        "use_api": not args.no_api,
                        **plan,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0
    elif args.dry_run and stages == ["discover"]:
        plan = plan_gap_discovery(
            list(config.get("queries") or []),
            max_quota_units=args.max_quota_units,
            use_api=not args.no_api,
        )
        print(
            json.dumps(
                {
                    "track": args.track,
                    "chapter": args.chapter,
                    "dry_run": True,
                    "use_api": not args.no_api,
                    **plan,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    need_yt_api = any(s in stages for s in ("discover", "videos", "comments"))
    client: YouTubeClient | None = None
    if need_yt_api and not args.no_api:
        try:
            client = YouTubeClient()
        except Exception as exc:
            logging.warning("YouTube API unavailable (%s); continuing with zero-quota yt-dlp fallback", exc)
            client = None

    summary: Dict[str, Any] = {}
    with ResearchDB(db_path) as db:
        db.upsert_track(args.track, config)
        run_id = db.start_run(args.track, stages)

        try:
            if "discover" in stages:
                summary["discover"] = run_discover(client, db, args.track, config)
            else:
                promoted = db.promote_seed_channels(args.track, config.get("seed_channels") or [])
                if promoted:
                    logging.info("Promoted %d configured seed channels to role='top'", promoted)
                promoted_top = db.promote_top_channels(args.track, int(config.get("top_channels", 0)))
                if promoted_top:
                    logging.info(
                        "Promoted %d ranked similar channels to role='top' (target=%s)",
                        promoted_top,
                        config.get("top_channels"),
                    )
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
                    retry_no_captions=args.retry_no_captions,
                )
            if "questions" in stages:
                summary["questions"] = run_question_mining(
                    db,
                    args.track,
                    config,
                    taxonomy_path=repo_root / "config" / "question_taxonomy.yaml",
                    exports_root=repo_root / "data" / "exports",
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
        git_sync(repo_root, args.track, db_path, summary, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
