"""Stage 1: Discover top and similar YouTube channels for a track."""

from __future__ import annotations

import logging
import math
import re
from typing import Any, Dict, List, Set

from src.db import ResearchDB
from src.yt_client import YouTubeClient

logger = logging.getLogger(__name__)


def _compile_patterns(patterns: List[str]) -> List[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns]


def matches_track(
    text: str,
    grade_res: List[re.Pattern[str]],
    subject_res: List[re.Pattern[str]],
    other_grade_res: List[re.Pattern[str]],
) -> bool:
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


def run_discover(
    client: YouTubeClient,
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
) -> Dict[str, Any]:
    queries: List[str] = config.get("queries", [])
    seed_channels: List[str] = config.get("seed_channels", []) or []
    top_n = int(config.get("top_channels", 5))
    similar_limit = int(config.get("similar_channels_limit", 20))

    grade_res = _compile_patterns(config.get("grade_patterns", []))
    subject_res = _compile_patterns(config.get("subject_patterns", []))
    other_grade_res = _compile_patterns(config.get("other_grade_patterns", []))

    channel_stats: Dict[str, Dict[str, Any]] = {}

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
            if matches_track(text, grade_res, subject_res, other_grade_res):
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
    }
