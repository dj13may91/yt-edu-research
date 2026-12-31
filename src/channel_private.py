"""Authenticated local-only private/unlisted channel catalog sync & privacy-safe coverage summarizer.

Security & Git Hygiene Invariants:
- Raw unlisted/private catalog is written ONLY to `data/private/channel_catalog.local.json`
  (gitignored & gcloudignored, chmod 0600).
- `summarize_private_coverage()` returns strictly aggregate chapter-level counts and format
  booleans (zero unlisted/private video IDs, titles, or URLs) so `seo_brief.json` stays safe
  to commit to Git while accurately reconciling unlisted/draft coverage.
- OAuth credentials (`YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`,
  `YOUTUBE_MOTIONPADHAI_REFRESH_TOKEN` / `YOUTUBE_REFRESH_TOKEN`) are read strictly from
  environment variables and never logged or written to disk.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.db import utc_now

logger = logging.getLogger(__name__)

DEFAULT_PRIVATE_CATALOG_PATH = Path("data/private/channel_catalog.local.json")
TOKEN_URL = "https://oauth2.googleapis.com/token"
YT_API_BASE = "https://www.googleapis.com/youtube/v3"


def _exchange_refresh_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    timeout_sec: int = 20,
) -> str:
    """Exchange OAuth refresh token for a short-lived YouTube Data API access token."""
    payload = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    token = str(body.get("access_token") or "").strip()
    if not token:
        raise RuntimeError("OAuth token exchange succeeded without access_token")
    return token


def _yt_get_json(endpoint: str, params: Dict[str, Any], access_token: str, timeout_sec: int = 20) -> Dict[str, Any]:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{YT_API_BASE}/{endpoint}?{query}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_private_channel_catalog(
    output_path: str | Path = DEFAULT_PRIVATE_CATALOG_PATH,
    max_pages: int = 20,
    timeout_sec: int = 20,
) -> Dict[str, Any]:
    """Fetch authenticated channel playlists + uploads (public/unlisted/private) to a local gitignored JSON."""
    client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = (
        os.environ.get("YOUTUBE_MOTIONPADHAI_REFRESH_TOKEN", "").strip()
        or os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    )
    if not (client_id and client_secret and refresh_token):
        raise RuntimeError(
            "Missing YouTube OAuth env vars (YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, "
            "YOUTUBE_MOTIONPADHAI_REFRESH_TOKEN or YOUTUBE_REFRESH_TOKEN)."
        )

    access_token = _exchange_refresh_token(client_id, client_secret, refresh_token, timeout_sec=timeout_sec)

    ch_resp = _yt_get_json(
        "channels",
        {"part": "snippet,contentDetails", "mine": "true"},
        access_token,
        timeout_sec=timeout_sec,
    )
    items = ch_resp.get("items") or []
    if not items:
        raise RuntimeError("Authenticated YouTube account returned no channel.")

    ch = items[0]
    channel_id = ch.get("id", "")
    snippet = ch.get("snippet") or {}
    uploads_pid = ((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads", "")

    # 1. Fetch all playlists owned by the channel (public, unlisted, private).
    playlists: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    for _ in range(max_pages):
        pl_resp = _yt_get_json(
            "playlists",
            {
                "part": "snippet,status,contentDetails",
                "mine": "true",
                "maxResults": 50,
                "pageToken": page_token,
            },
            access_token,
            timeout_sec=timeout_sec,
        )
        for p in pl_resp.get("items") or []:
            psnip = p.get("snippet") or {}
            pstat = p.get("status") or {}
            pcd = p.get("contentDetails") or {}
            playlists.append(
                {
                    "playlist_id": str(p.get("id") or ""),
                    "title": str(psnip.get("title") or ""),
                    "privacy_status": str(pstat.get("privacyStatus") or "unknown").lower(),
                    "item_count": int(pcd.get("itemCount") or 0),
                }
            )
        page_token = pl_resp.get("nextPageToken")
        if not page_token:
            break

    # 2. Fetch all uploaded videos (public, unlisted, private) from uploads playlist.
    videos: List[Dict[str, Any]] = []
    if uploads_pid:
        page_token = None
        for _ in range(max_pages):
            v_resp = _yt_get_json(
                "playlistItems",
                {
                    "part": "snippet,status",
                    "playlistId": uploads_pid,
                    "maxResults": 50,
                    "pageToken": page_token,
                },
                access_token,
                timeout_sec=timeout_sec,
            )
            for v in v_resp.get("items") or []:
                vsnip = v.get("snippet") or {}
                vstat = v.get("status") or {}
                vid = str((vsnip.get("resourceId") or {}).get("videoId") or "")
                if not vid:
                    continue
                videos.append(
                    {
                        "video_id": vid,
                        "title": str(vsnip.get("title") or ""),
                        "privacy_status": str(vstat.get("privacyStatus") or "unknown").lower(),
                        "published_at": vsnip.get("publishedAt"),
                    }
                )
            page_token = v_resp.get("nextPageToken")
            if not page_token:
                break

    snapshot = {
        "schema_version": 1,
        "visibility_scope": "local_authenticated_full",
        "gitignored_private_only": True,
        "synced_at": utc_now(),
        "channel_id": channel_id,
        "channel_title": str(snippet.get("title") or "Frame Sutra"),
        "channel_handle": str(snippet.get("customUrl") or "@framesutrastudy"),
        "counts_by_privacy": {
            "public": sum(1 for v in videos if v["privacy_status"] == "public"),
            "unlisted": sum(1 for v in videos if v["privacy_status"] == "unlisted"),
            "private": sum(1 for v in videos if v["privacy_status"] == "private"),
        },
        "playlists": playlists,
        "videos": videos,
    }

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass

    logger.info(
        "Synced local private catalog -> %s (%d playlists, %d videos: %s)",
        out,
        len(playlists),
        len(videos),
        snapshot["counts_by_privacy"],
    )
    return snapshot


def summarize_private_coverage(
    private_catalog_path: Optional[str | Path],
    track_id: str,
    compiled_patterns: List[Tuple[str, List[re.Pattern[str]]]],
    format_patterns: Dict[str, re.Pattern[str]],
    playlist_matcher: Any,
    chapter_matcher: Any,
) -> Optional[Dict[str, Any]]:
    """Return strictly aggregate, privacy-safe non-public coverage per chapter slug.

    IMPORTANT: Never returns unlisted/private video IDs, titles, or URLs.
    """
    if not private_catalog_path:
        return None
    path = Path(private_catalog_path)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read private catalog %s: %s", path, exc)
        return None

    by_slug: Dict[str, Dict[str, Any]] = {}

    def _ensure(slug: str) -> Dict[str, Any]:
        if slug not in by_slug:
            by_slug[slug] = {
                "unlisted_video_count": 0,
                "private_video_count": 0,
                "unlisted_playlist_count": 0,
                "private_playlist_count": 0,
                "formats_present": {
                    "main_playlist": False,
                    "shorts": False,
                    "one_shot": False,
                    "important_questions": False,
                    "ncert_solutions": False,
                    "proof_or_hard": False,
                },
            }
        return by_slug[slug]

    total_non_public_playlists = 0
    for pl in raw.get("playlists") or []:
        privacy = str(pl.get("privacy_status") or "").lower()
        if privacy not in {"unlisted", "private"}:
            continue
        title = str(pl.get("title") or "")
        if not playlist_matcher(title, track_id):
            continue
        slugs = chapter_matcher(title, compiled_patterns)
        if not slugs:
            continue
        total_non_public_playlists += 1
        is_shorts_pl = bool(format_patterns["shorts"].search(title))
        for slug in slugs:
            entry = _ensure(slug)
            if privacy == "unlisted":
                entry["unlisted_playlist_count"] += 1
            else:
                entry["private_playlist_count"] += 1
            if is_shorts_pl:
                entry["formats_present"]["shorts"] = True
            else:
                entry["formats_present"]["main_playlist"] = True

    total_non_public_videos = 0
    for vid in raw.get("videos") or []:
        privacy = str(vid.get("privacy_status") or "").lower()
        if privacy not in {"unlisted", "private"}:
            continue
        title = str(vid.get("title") or "")
        if not playlist_matcher(title, track_id):
            continue
        slugs = chapter_matcher(title, compiled_patterns)
        if not slugs:
            continue
        total_non_public_videos += 1
        for slug in slugs:
            entry = _ensure(slug)
            if privacy == "unlisted":
                entry["unlisted_video_count"] += 1
            else:
                entry["private_video_count"] += 1
            for fmt_key in ("shorts", "one_shot", "important_questions", "ncert_solutions", "proof_or_hard"):
                if format_patterns[fmt_key].search(title):
                    entry["formats_present"][fmt_key] = True

    return {
        "synced_at": raw.get("synced_at"),
        "matched_non_public_playlists": total_non_public_playlists,
        "matched_non_public_videos": total_non_public_videos,
        "by_slug": by_slug,
    }


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync authenticated YouTube channel catalog to gitignored local JSON."
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_PRIVATE_CATALOG_PATH),
        help="Local gitignored output path (default: data/private/channel_catalog.local.json)",
    )
    parser.add_argument("--max-pages", type=int, default=20, help="Max API pages per resource")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    snap = sync_private_channel_catalog(output_path=args.output, max_pages=args.max_pages)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "channel_handle": snap["channel_handle"],
                "counts_by_privacy": snap["counts_by_privacy"],
                "playlists": len(snap["playlists"]),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
