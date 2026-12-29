"""Zero-API-quota yt-dlp fallback for video metadata and comments (never downloads media)."""

from __future__ import annotations

import logging
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Optional, Any, Dict, List, Set

import yt_dlp

from src.discover import matches_track

logger = logging.getLogger(__name__)


def _is_video_id(item_id: str | None) -> bool:
    return bool(item_id) and len(item_id) == 11 and not item_id.startswith("PL")


def _is_playlist_id(item_id: str | None) -> bool:
    return bool(item_id) and item_id.startswith("PL")


def format_upload_date(upload_date: str | None) -> str:
    """Convert yt-dlp upload_date (YYYYMMDD) to YYYY-MM-DD."""
    s = (upload_date or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def _epoch_to_iso(ts: Any) -> str:
    try:
        if ts is None:
            return ""
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds")
    except (ValueError, TypeError, OSError):
        return ""


def normalize_yt_dlp_video(info: Dict[str, Any], channel_id: str, track_id: str) -> Dict[str, Any]:
    """Normalize a yt-dlp video info dict for ResearchDB.upsert_video."""
    return {
        "video_id": str(info.get("id", "")),
        "channel_id": str(info.get("channel_id") or channel_id),
        "track_id": track_id,
        "title": str(info.get("title") or ""),
        "description": str(info.get("description") or ""),
        "published_at": format_upload_date(info.get("upload_date")),
        "duration_sec": int(info.get("duration") or 0),
        "view_count": int(info.get("view_count") or 0),
        "like_count": int(info.get("like_count") or 0),
        "comment_count": int(info.get("comment_count") or 0),
        "tags": list(info.get("tags") or []),
        "default_audio_lang": str(info.get("language") or ""),
    }


def normalize_yt_dlp_comments(raw_comments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep top-level comments and normalize them for classification/storage."""
    out: List[Dict[str, Any]] = []
    for c in raw_comments or []:
        parent = c.get("parent")
        if parent and parent != "root":
            continue
        cid = str(c.get("id") or "")
        text = str(c.get("text") or "").strip()
        if not cid or not text:
            continue
        out.append(
            {
                "comment_id": cid,
                "author": str(c.get("author") or ""),
                "text": text,
                "like_count": int(c.get("like_count") or 0),
                "reply_count": int(c.get("reply_count") or 0),
                "published_at": _epoch_to_iso(c.get("timestamp")),
            }
        )
    return out


def _flat_extract(url: str, playlist_end: int) -> List[Dict[str, Any]]:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "playlistend": playlist_end,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            return []
        return list(info.get("entries") or [])


def fetch_channel_video_candidates(
    channel_id: str,
    query: str,
    grade_res: List[re.Pattern[str]],
    subject_res: List[re.Pattern[str]],
    other_grade_res: List[re.Pattern[str]],
    max_uploads_scan: int = 200,
    min_duration_sec: int = 300,
    target_count: int = 15,
    exclude_res: Optional[List[re.Pattern[str]]] = None,
) -> List[Dict[str, Any]]:
    """Discover track-matching videos from a channel using yt-dlp flat extraction."""
    candidates: Dict[str, Dict[str, Any]] = {}

    def consider_entry(entry: Dict[str, Any]) -> None:
        if not entry:
            return
        vid = str(entry.get("id") or "")
        if not _is_video_id(vid) or vid in candidates:
            return
        title = str(entry.get("title") or "")
        dur = int(entry.get("duration") or 0)
        if dur and dur < min_duration_sec:
            return
        if not matches_track(title, grade_res, subject_res, other_grade_res, exclude_res):
            return
        candidates[vid] = {
            "video_id": vid,
            "title": title,
            "description": str(entry.get("description") or ""),
            "duration_sec": dur,
            "view_count": int(entry.get("view_count") or 0),
        }

    # 1. Recent uploads tab.
    try:
        entries = _flat_extract(
            f"https://www.youtube.com/channel/{channel_id}/videos",
            playlist_end=max_uploads_scan,
        )
        for e in entries:
            consider_entry(e)
    except Exception as exc:
        logger.warning("yt-dlp channel videos failed for %s: %s", channel_id, exc)

    # 2. Targeted channel search if fewer than target_count matched.
    matched_playlists: List[str] = []
    if len(candidates) < target_count:
        encoded = urllib.parse.quote_plus(query)
        try:
            search_entries = _flat_extract(
                f"https://www.youtube.com/channel/{channel_id}/search?query={encoded}",
                playlist_end=50,
            )
            for e in search_entries:
                if not e:
                    continue
                eid = str(e.get("id") or "")
                etitle = str(e.get("title") or "")
                if _is_video_id(eid):
                    consider_entry(e)
                elif (
                    _is_playlist_id(eid)
                    and len(matched_playlists) < 2
                    and matches_track(etitle, grade_res, subject_res, other_grade_res, exclude_res)
                ):
                    matched_playlists.append(eid)
        except Exception as exc:
            logger.warning("yt-dlp channel search failed for %s: %s", channel_id, exc)

    # 3. Expand up to 2 matching playlists if still short.
    if len(candidates) < target_count and matched_playlists:
        seen_pl: Set[str] = set()
        for pl_id in matched_playlists[:2]:
            if pl_id in seen_pl:
                continue
            seen_pl.add(pl_id)
            try:
                pl_entries = _flat_extract(
                    f"https://www.youtube.com/playlist?list={pl_id}",
                    playlist_end=40,
                )
                for e in pl_entries:
                    consider_entry(e)
            except Exception as exc:
                logger.warning("yt-dlp playlist %s failed: %s", pl_id, exc)

    ordered = sorted(
        candidates.values(),
        key=lambda x: (-x["view_count"], -x["duration_sec"]),
    )
    return ordered[:target_count]


def fetch_channel_shorts_and_micro_candidates(
    channel_id: str,
    channel_title: str,
    grade_res: List[re.Pattern[str]],
    subject_res: List[re.Pattern[str]],
    other_grade_res: List[re.Pattern[str]],
    max_uploads_scan: int = 120,
    max_shorts_scan: int = 60,
    shorts_target: int = 5,
    micro_target: int = 5,
    exclude_res: Optional[List[re.Pattern[str]]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Discover track-matching Shorts (<=180s on /shorts) and micro videos (61-300s) via yt-dlp."""
    channel_is_single_grade = (
        any(p.search(channel_title or "") for p in grade_res)
        and not any(p.search(channel_title or "") for p in other_grade_res)
    )

    def _matches_item(title: str) -> bool:
        if matches_track(title, grade_res, subject_res, other_grade_res, exclude_res):
            return True
        if exclude_res and any(p.search(title) for p in exclude_res):
            return False
        if channel_is_single_grade:
            if any(p.search(title) for p in other_grade_res):
                return False
            if any(p.search(title) for p in subject_res):
                return True
        return False

    shorts: Dict[str, Dict[str, Any]] = {}
    micro: Dict[str, Dict[str, Any]] = {}

    if shorts_target > 0:
        try:
            entries = _flat_extract(
                f"https://www.youtube.com/channel/{channel_id}/shorts",
                playlist_end=max_shorts_scan,
            )
            for e in entries:
                if not e:
                    continue
                vid = str(e.get("id") or "")
                if not _is_video_id(vid) or vid in shorts:
                    continue
                title = str(e.get("title") or "")
                if not _matches_item(title):
                    continue
                dur = int(e.get("duration") or 0)
                if dur and dur > 180:
                    continue
                shorts[vid] = {
                    "video_id": vid,
                    "title": title,
                    "duration_sec": dur,
                    "view_count": int(e.get("view_count") or 0),
                }
        except Exception as exc:
            logger.warning("yt-dlp channel shorts failed for %s: %s", channel_id, exc)

    if micro_target > 0:
        try:
            entries = _flat_extract(
                f"https://www.youtube.com/channel/{channel_id}/videos",
                playlist_end=max_uploads_scan,
            )
            for e in entries:
                if not e:
                    continue
                vid = str(e.get("id") or "")
                if not _is_video_id(vid) or vid in micro or vid in shorts:
                    continue
                dur = int(e.get("duration") or 0)
                if dur <= 60 or dur > 300:
                    continue
                title = str(e.get("title") or "")
                if not _matches_item(title):
                    continue
                micro[vid] = {
                    "video_id": vid,
                    "title": title,
                    "duration_sec": dur,
                    "view_count": int(e.get("view_count") or 0),
                }
        except Exception as exc:
            logger.warning("yt-dlp channel micro scan failed for %s: %s", channel_id, exc)

    ordered_shorts = sorted(shorts.values(), key=lambda x: (-x["view_count"], -x["duration_sec"]))[:shorts_target]
    ordered_micro = sorted(micro.values(), key=lambda x: (-x["view_count"], -x["duration_sec"]))[:micro_target]
    return {"shorts": ordered_shorts, "micro": ordered_micro}


def fetch_video_metadata(video_id: str, channel_id: str, track_id: str) -> Dict[str, Any]:
    """Fetch full single-video metadata (including description) without downloading media."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "getcomments": False,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        if not info:
            raise RuntimeError(f"Empty yt-dlp info for video {video_id}")
        return normalize_yt_dlp_video(info, channel_id=channel_id, track_id=track_id)


def fetch_video_comments(video_id: str, max_comments: int = 150) -> List[Dict[str, Any]]:
    """Fetch top-level comments via yt-dlp without downloading media."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "getcomments": True,
        "extractor_args": {
            "youtube": {
                "max_comments": [str(max_comments), str(max_comments), "0", "0"],
                "comment_sort": ["top"],
            }
        },
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        raw = (info or {}).get("comments") or []
        return normalize_yt_dlp_comments(raw)


def search_videos_yt_dlp(query: str, max_results: int = 30) -> List[Dict[str, Any]]:
    """Search YouTube videos via yt-dlp ytsearch without using YouTube Data API quota."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
        return list((info or {}).get("entries") or [])


def fetch_channel_basic_info(channel_id_or_handle: str) -> Dict[str, Any]:
    """Fetch channel title, handle, and follower count (best-effort) via yt-dlp."""
    clean = channel_id_or_handle.strip()
    if clean.startswith("UC") and len(clean) >= 20:
        url = f"https://www.youtube.com/channel/{clean}/videos"
    else:
        handle = clean if clean.startswith("@") else f"@{clean}"
        url = f"https://www.youtube.com/{handle}/videos"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "playlistend": 1,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}
        cid = str(info.get("channel_id") or (clean if clean.startswith("UC") else ""))
        return {
            "channel_id": cid,
            "handle": str(info.get("uploader_id") or ""),
            "title": str(info.get("channel") or info.get("uploader") or info.get("title") or cid),
            "description": str(info.get("description") or ""),
            "country": "",
            "subscriber_count": int(info.get("channel_follower_count") or 0),
            "view_count": 0,
            "video_count": 0,
            "uploads_playlist_id": "",
        }
