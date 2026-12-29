"""Stage 1: Discover top and similar YouTube channels for a track."""

from __future__ import annotations

import logging
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Set

import yaml

from src.db import ResearchDB
from src.yt_client import YouTubeAPIError, YouTubeClient

logger = logging.getLogger(__name__)

SEARCH_QUERY_QUOTA_UNITS = 100
DEFAULT_CHAPTERS_CONFIG = Path("config/chapters.yaml")


def load_chapter_queries(
    track_id: str,
    chapter_slug: str,
    chapters_path: Path = DEFAULT_CHAPTERS_CONFIG,
) -> List[str]:
    """Return search queries for a specific canonical chapter slug from config/chapters.yaml."""
    if not chapters_path.exists():
        raise FileNotFoundError(f"Chapters config not found: {chapters_path}")
    raw = yaml.safe_load(chapters_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Expected a YAML mapping in {chapters_path}, got {type(raw).__name__}")
    chapters = (raw.get("tracks", {}).get(track_id) or {}).get("chapters") or []
    for ch in chapters:
        if str(ch.get("slug")) == chapter_slug:
            return [str(q) for q in (ch.get("queries") or []) if q]
    available = ", ".join(str(ch.get("slug")) for ch in chapters)
    raise ValueError(f"Unknown chapter '{chapter_slug}' for track '{track_id}'. Available: {available}")


def plan_gap_discovery(
    queries: List[str],
    *,
    max_quota_units: int | None = None,
    use_api: bool = True,
) -> Dict[str, Any]:
    """Cap discovery queries to stay within an optional YouTube API quota budget."""
    unit_cost = SEARCH_QUERY_QUOTA_UNITS if use_api else 0
    if max_quota_units is not None and use_api and unit_cost > 0:
        max_queries = max(0, max_quota_units // unit_cost)
        selected = queries[:max_queries]
        if queries and not selected:
            logger.warning(
                "max_quota_units=%d is below %d units/query; 0 discovery queries selected",
                max_quota_units,
                unit_cost,
            )
    else:
        selected = list(queries)
    return {
        "selected_queries": selected,
        "skipped_queries": queries[len(selected) :],
        "estimated_quota_units": len(selected) * unit_cost,
        "max_quota_units": max_quota_units,
    }


def _compile_patterns(patterns: List[str]) -> List[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns]


def matches_track(
    text: str,
    grade_res: List[re.Pattern[str]],
    subject_res: List[re.Pattern[str]],
    other_grade_res: List[re.Pattern[str]],
    exclude_res: Optional[List[re.Pattern[str]]] = None,
) -> bool:
    if exclude_res and any(r.search(text) for r in exclude_res):
        return False
    grade_hit = any(r.search(text) for r in grade_res) if grade_res else True
    subject_hit = any(r.search(text) for r in subject_res) if subject_res else True
    if not grade_hit and other_grade_res and any(r.search(text) for r in other_grade_res):
        return False
    return grade_hit and subject_hit


def _normalize_channel_row(item: Dict[str, Any]) -> Dict[str, Any]:
    snippet = item.get("snippet", {})
    stats = item.get("statistics", {})
    content = item.get("contentDetails", {})
    related = content.get("relatedPlaylists", {})
    return {
        "channel_id": item["id"],
        "handle": snippet.get("customUrl", ""),
        "title": snippet.get("title", ""),
        "description": snippet.get("description", ""),
        "country": snippet.get("country", ""),
        "subscriber_count": int(stats.get("subscriberCount", 0) or 0),
        "view_count": int(stats.get("viewCount", 0) or 0),
        "video_count": int(stats.get("videoCount", 0) or 0),
        "uploads_playlist_id": related.get("uploads", ""),
    }


def _run_discover_yt_dlp(
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
) -> Dict[str, Any]:
    from src import yt_dlp_fallback
    queries: List[str] = config.get("queries", [])
    seed_channels: List[str] = config.get("seed_channels", []) or []
    top_n = int(config.get("top_channels", 5))
    similar_limit = int(config.get("similar_channels_limit", 20))

    grade_res = _compile_patterns(config.get("grade_patterns", []))
    subject_res = _compile_patterns(config.get("subject_patterns", []))
    other_grade_res = _compile_patterns(config.get("other_grade_patterns", []))
    exclude_res = _compile_patterns(config.get("exclude_patterns", []))

    channel_stats: Dict[str, Dict[str, Any]] = {}
    for query in queries:
        logger.info("Searching channels via zero-quota yt-dlp for query: %r", query)
        entries = yt_dlp_fallback.search_videos_yt_dlp(query=query, max_results=30)
        for e in entries:
            if not e:
                continue
            cid = str(e.get("channel_id") or "")
            if not cid:
                continue
            entry = channel_stats.setdefault(
                cid,
                {
                    "title": str(e.get("channel") or e.get("uploader") or cid),
                    "matched_queries": set(),
                    "video_hits": 0,
                    "search_views": 0,
                    "is_seed": False,
                },
            )
            entry["matched_queries"].add(query)
            title = str(e.get("title") or "")
            if matches_track(title, grade_res, subject_res, other_grade_res, exclude_res):
                entry["video_hits"] += 1
                entry["search_views"] += int(e.get("view_count") or 0)

    for seed in seed_channels:
        try:
            info = yt_dlp_fallback.fetch_channel_basic_info(seed)
            cid = info.get("channel_id")
            if cid:
                entry = channel_stats.setdefault(
                    cid,
                    {
                        "title": info.get("title", seed),
                        "matched_queries": set(),
                        "video_hits": 0,
                        "search_views": 0,
                        "is_seed": True,
                    },
                )
                entry["is_seed"] = True
                entry["matched_queries"].add(f"seed:{seed}")
        except Exception as exc:
            logger.warning("Could not resolve seed channel %s via yt-dlp: %s", seed, exc)

    scored: List[Dict[str, Any]] = []
    for cid, st in channel_stats.items():
        if not st["is_seed"] and st["video_hits"] == 0:
            continue
        query_hits = len([q for q in st["matched_queries"] if not q.startswith("seed:")])
        video_hits = int(st["video_hits"])
        sviews = max(int(st["search_views"]), 1000)
        score = query_hits * 25.0 + min(video_hits, 20) * 6.0 + math.log10(sviews) * 10.0
        if st["is_seed"]:
            score += 1000.0
        scored.append(
            {
                "channel_id": cid,
                "title": st["title"],
                "score": round(score, 3),
                "matched_queries": sorted(st["matched_queries"]),
                "search_views": int(st["search_views"]),
            }
        )

    scored.sort(key=lambda x: (-x["score"], -x["search_views"]))
    keep = scored[: top_n + similar_limit]

    track_entries: List[Dict[str, Any]] = []
    for idx, entry in enumerate(keep, start=1):
        cid = entry["channel_id"]
        try:
            ch_row = yt_dlp_fallback.fetch_channel_basic_info(cid)
            if not ch_row.get("title"):
                ch_row["title"] = entry["title"]
        except Exception:
            ch_row = {
                "channel_id": cid,
                "handle": "",
                "title": entry["title"],
                "description": "",
                "country": "",
                "subscriber_count": 0,
                "view_count": entry["search_views"],
                "video_count": 0,
                "uploads_playlist_id": "",
            }
        if not ch_row.get("view_count"):
            ch_row["view_count"] = entry["search_views"]
        db.upsert_channel(ch_row)
        role = "top" if idx <= top_n else "similar"
        track_entries.append(
            {
                "channel_id": cid,
                "role": role,
                "rank": idx,
                "relevance_score": entry["score"],
                "matched_queries": entry["matched_queries"],
            }
        )

    db.replace_track_channels(track_id, track_entries)
    top_count = sum(1 for e in track_entries if e["role"] == "top")
    sim_count = sum(1 for e in track_entries if e["role"] == "similar")
    logger.info(
        "Track %s (yt-dlp): saved %d top channels and %d similar channels",
        track_id,
        top_count,
        sim_count,
    )
    return {
        "discovered_candidates": len(channel_stats),
        "top_channels": top_count,
        "similar_channels": sim_count,
        "used_yt_dlp_fallback": True,
    }


def run_discover(
    client: YouTubeClient | None,
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
) -> Dict[str, Any]:
    if client is None:
        return _run_discover_yt_dlp(db, track_id, config)

    queries: List[str] = config.get("queries", [])
    seed_channels: List[str] = config.get("seed_channels", []) or []
    top_n = int(config.get("top_channels", 5))
    similar_limit = int(config.get("similar_channels_limit", 20))

    grade_res = _compile_patterns(config.get("grade_patterns", []))
    subject_res = _compile_patterns(config.get("subject_patterns", []))
    other_grade_res = _compile_patterns(config.get("other_grade_patterns", []))
    exclude_res = _compile_patterns(config.get("exclude_patterns", []))

    channel_stats: Dict[str, Dict[str, Any]] = {}

    try:
        for query in queries:
            logger.info("Searching channels for query: %r", query)
            items = client.search_videos(query=query, max_results=50, region_code="IN")
            for item in items:
                snippet = item.get("snippet", {})
                cid = snippet.get("channelId")
                if not cid:
                    continue
                entry = channel_stats.setdefault(
                    cid,
                    {"matched_queries": set(), "video_hits": 0, "is_seed": False},
                )
                entry["matched_queries"].add(query)
                text = f"{snippet.get('title', '')} {snippet.get('description', '')}"
                if matches_track(text, grade_res, subject_res, other_grade_res, exclude_res):
                    entry["video_hits"] += 1

        # Resolve optional seed channels (IDs or @handles).
        seed_ids: Set[str] = set()
        for seed in seed_channels:
            item = client.resolve_channel_handle(seed)
            if item:
                cid = item["id"]
                seed_ids.add(cid)
                entry = channel_stats.setdefault(
                    cid,
                    {"matched_queries": set(), "video_hits": 0, "is_seed": True},
                )
                entry["is_seed"] = True
                entry["matched_queries"].add(f"seed:{seed}")
            else:
                logger.warning("Could not resolve seed channel: %s", seed)

        all_ids = list(channel_stats.keys())
        if not all_ids:
            logger.warning("No channels discovered for track %s", track_id)
            return {"top_channels": 0, "similar_channels": 0}

        channel_items = client.get_channels(all_ids)
    except YouTubeAPIError as exc:
        if exc.reason == "quotaExceeded" or exc.status_code in {401, 403}:
            logger.warning("YouTube API unavailable during discover (%s); switching to zero-quota yt-dlp", exc)
            return _run_discover_yt_dlp(db, track_id, config)
        raise

    scored: List[Dict[str, Any]] = []
    for item in channel_items:
        row = _normalize_channel_row(item)
        cid = row["channel_id"]
        st = channel_stats[cid]
        query_hits = len([q for q in st["matched_queries"] if not q.startswith("seed:")])
        video_hits = int(st["video_hits"])
        subs = max(row["subscriber_count"], 100)
        views = max(row["view_count"], 1000)
        base_score = (
            query_hits * 25.0
            + min(video_hits, 20) * 5.0
            + math.log10(subs) * 8.0
            + math.log10(views) * 3.0
        )
        if st["is_seed"] or cid in seed_ids:
            base_score += 1000.0
        scored.append(
            {
                "channel": row,
                "score": round(base_score, 3),
                "matched_queries": sorted(st["matched_queries"]),
                "video_hits": video_hits,
                "is_seed": bool(st["is_seed"]),
            }
        )

    # Prefer channels with >= 5,000 subscribers if enough exist to fill top_channels.
    strong = [s for s in scored if s["is_seed"] or s["channel"]["subscriber_count"] >= 5000]
    if len(strong) >= top_n:
        rest = [s for s in scored if s not in strong]
        strong.sort(key=lambda x: (-x["score"], -x["channel"]["subscriber_count"]))
        rest.sort(key=lambda x: (-x["score"], -x["channel"]["subscriber_count"]))
        ordered = strong + rest
    else:
        ordered = sorted(scored, key=lambda x: (-x["score"], -x["channel"]["subscriber_count"]))

    keep = ordered[: top_n + similar_limit]
    track_entries: List[Dict[str, Any]] = []
    for idx, entry in enumerate(keep, start=1):
        db.upsert_channel(entry["channel"])
        role = "top" if idx <= top_n else "similar"
        track_entries.append(
            {
                "channel_id": entry["channel"]["channel_id"],
                "role": role,
                "rank": idx,
                "relevance_score": entry["score"],
                "matched_queries": entry["matched_queries"],
            }
        )

    db.replace_track_channels(track_id, track_entries)

    top_count = sum(1 for e in track_entries if e["role"] == "top")
    sim_count = sum(1 for e in track_entries if e["role"] == "similar")
    logger.info("Track %s: saved %d top channels and %d similar channels", track_id, top_count, sim_count)
    return {
        "discovered_candidates": len(channel_items),
        "top_channels": top_count,
        "similar_channels": sim_count,
        "used_yt_dlp_fallback": False,
    }
