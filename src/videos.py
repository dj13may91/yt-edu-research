"""Stage 2: Fetch video metadata for top channels in a track."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Set

from src import yt_dlp_fallback
from src.db import ResearchDB
from src.discover import _compile_patterns, matches_track
from src.yt_client import YouTubeAPIError, YouTubeClient

logger = logging.getLogger(__name__)

ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def parse_iso_duration(iso_str: str) -> int:
    """Parse ISO-8601 duration (e.g. PT2H15M30S) into total seconds."""
    if not iso_str:
        return 0
    m = ISO_DURATION_RE.match(iso_str.strip())
    if not m:
        return 0
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = int(m.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _normalize_video_row(item: Dict[str, Any], track_id: str) -> Dict[str, Any]:
    snippet = item.get("snippet", {})
    content = item.get("contentDetails", {})
    stats = item.get("statistics", {})
    return {
        "video_id": item["id"],
        "channel_id": snippet.get("channelId", ""),
        "track_id": track_id,
        "title": snippet.get("title", ""),
        "description": snippet.get("description", ""),
        "published_at": snippet.get("publishedAt", ""),
        "duration_sec": parse_iso_duration(content.get("duration", "")),
        "view_count": int(stats.get("viewCount", 0) or 0),
        "like_count": int(stats.get("likeCount", 0) or 0),
        "comment_count": int(stats.get("commentCount", 0) or 0),
        "tags": snippet.get("tags", []) or [],
        "default_audio_lang": snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage") or "",
    }


def _existing_channel_video_counts(db: ResearchDB, track_id: str) -> Dict[str, int]:
    rows = db.conn.execute(
        "SELECT channel_id, COUNT(*) AS cnt FROM videos WHERE track_id = ? GROUP BY channel_id",
        (track_id,),
    ).fetchall()
    return {str(r["channel_id"]): int(r["cnt"]) for r in rows}


def _fetch_channel_videos_yt_dlp(
    db: ResearchDB,
    cid: str,
    title: str,
    track_id: str,
    fallback_query: str,
    grade_res: List[re.Pattern[str]],
    subject_res: List[re.Pattern[str]],
    other_grade_res: List[re.Pattern[str]],
    max_uploads_scan: int,
    min_duration_sec: int,
    per_channel: int,
) -> tuple[int, int]:
    cands = yt_dlp_fallback.fetch_channel_video_candidates(
        channel_id=cid,
        query=fallback_query,
        grade_res=grade_res,
        subject_res=subject_res,
        other_grade_res=other_grade_res,
        max_uploads_scan=max_uploads_scan,
        min_duration_sec=min_duration_sec,
        target_count=per_channel,
    )
    saved = 0
    long_lectures = 0
    for c in cands:
        vid = c["video_id"]
        try:
            v = yt_dlp_fallback.fetch_video_metadata(vid, channel_id=cid, track_id=track_id)
        except Exception as exc:
            logger.warning("yt-dlp metadata failed for %s (%s): %s", vid, title, exc)
            continue
        if v["duration_sec"] < min_duration_sec:
            continue
        db.upsert_video(v)
        saved += 1
        if v["duration_sec"] >= 3600:
            long_lectures += 1
    db.conn.commit()
    logger.info("Channel %s (yt-dlp): saved %d videos (%d candidates)", title, saved, len(cands))
    return saved, long_lectures


def run_videos(
    client: YouTubeClient | None,
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
    videos_per_channel_override: int | None = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    per_channel = int(videos_per_channel_override or config.get("videos_per_channel", 15))
    max_uploads_scan = int(config.get("max_uploads_scan", 200))
    min_duration_sec = int(config.get("min_duration_sec", 300))
    queries: List[str] = config.get("queries", [])
    fallback_query = queries[0] if queries else track_id.replace("_", " ")

    grade_res = _compile_patterns(config.get("grade_patterns", []))
    subject_res = _compile_patterns(config.get("subject_patterns", []))
    other_grade_res = _compile_patterns(config.get("other_grade_patterns", []))

    top_channels = db.get_track_channels(track_id, role="top")
    if not top_channels:
        raise RuntimeError(f"No top channels found for track {track_id}. Run discover stage first.")

    existing_counts = {} if refresh else _existing_channel_video_counts(db, track_id)
    use_yt_dlp = client is None

    total_saved = 0
    long_lectures = 0
    skipped_channels = 0
    per_channel_counts: Dict[str, int] = {}

    for ch in top_channels:
        cid = ch["channel_id"]
        title = ch["title"]
        uploads_pid = ch["uploads_playlist_id"]

        already = existing_counts.get(cid, 0)
        if not refresh and already >= per_channel:
            logger.info("Channel %s already has %d videos saved; skipping", title, already)
            per_channel_counts[title] = already
            skipped_channels += 1
            continue

        if not use_yt_dlp and client is not None:
            try:
                candidate_ids: List[str] = []
                seen_ids: Set[str] = set()

                if uploads_pid:
                    playlist_items = client.get_playlist_items(uploads_pid, max_items=max_uploads_scan)
                    for item in playlist_items:
                        snippet = item.get("snippet", {})
                        vid = item.get("contentDetails", {}).get("videoId") or snippet.get("resourceId", {}).get("videoId")
                        if not vid or vid in seen_ids:
                            continue
                        text = f"{snippet.get('title', '')} {snippet.get('description', '')}"
                        if matches_track(text, grade_res, subject_res, other_grade_res):
                            seen_ids.add(vid)
                            candidate_ids.append(vid)

                # Fallback targeted search inside channel (useful for multi-grade channels).
                if len(candidate_ids) < per_channel:
                    logger.info(
                        "Channel %s matched %d/%d videos in recent uploads; running targeted channel search",
                        title,
                        len(candidate_ids),
                        per_channel,
                    )
                    search_items = client.search_videos(
                        query=fallback_query,
                        max_results=50,
                        region_code="IN",
                        channel_id=cid,
                        order="viewCount",
                    )
                    for item in search_items:
                        vid = item.get("id", {}).get("videoId")
                        snippet = item.get("snippet", {})
                        if not vid or vid in seen_ids:
                            continue
                        text = f"{snippet.get('title', '')} {snippet.get('description', '')}"
                        if matches_track(text, grade_res, subject_res, other_grade_res):
                            seen_ids.add(vid)
                            candidate_ids.append(vid)

                if not candidate_ids:
                    logger.warning("No matching videos found for channel %s (%s)", title, cid)
                    per_channel_counts[title] = 0
                    continue

                video_items = client.get_videos(candidate_ids)
                normalized = [_normalize_video_row(item, track_id) for item in video_items]
                eligible = [
                    v
                    for v in normalized
                    if v["duration_sec"] >= min_duration_sec
                    and matches_track(f"{v['title']} {v['description']}", grade_res, subject_res, other_grade_res)
                ]
                # Fall back to duration-filtered candidates if strict description match removed too many.
                if len(eligible) < min(3, len(normalized)):
                    eligible = [v for v in normalized if v["duration_sec"] >= min_duration_sec]

                eligible.sort(key=lambda v: (-v["view_count"], -v["duration_sec"]))
                selected = eligible[:per_channel]

                for v in selected:
                    db.upsert_video(v)
                    total_saved += 1
                    if v["duration_sec"] >= 3600:
                        long_lectures += 1
                db.conn.commit()
                per_channel_counts[title] = len(selected)
                logger.info("Channel %s: saved %d videos (%d candidates)", title, len(selected), len(normalized))
                continue
            except YouTubeAPIError as exc:
                if exc.reason == "quotaExceeded" or exc.status_code in {401, 403}:
                    logger.warning("YouTube API unavailable (%s); switching to zero-quota yt-dlp fallback", exc)
                    use_yt_dlp = True
                else:
                    raise

        saved, long_cnt = _fetch_channel_videos_yt_dlp(
            db=db,
            cid=cid,
            title=title,
            track_id=track_id,
            fallback_query=fallback_query,
            grade_res=grade_res,
            subject_res=subject_res,
            other_grade_res=other_grade_res,
            max_uploads_scan=max_uploads_scan,
            min_duration_sec=min_duration_sec,
            per_channel=per_channel,
        )
        total_saved += saved
        long_lectures += long_cnt
        per_channel_counts[title] = saved

    return {
        "videos_saved": total_saved,
        "skipped_channels": skipped_channels,
        "long_lectures_1h_plus": long_lectures,
        "used_yt_dlp_fallback": use_yt_dlp,
        "per_channel": per_channel_counts,
    }
