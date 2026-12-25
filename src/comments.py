"""Stage 3: Fetch, deduplicate, classify, and store top comments per video."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from src.comment_rules import classify_comment
from src.db import ResearchDB
from src.yt_client import YouTubeAPIError, YouTubeClient

logger = logging.getLogger(__name__)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def run_comments(
    client: YouTubeClient,
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
    refresh: bool = False,
) -> Dict[str, Any]:
    top_comments = int(config.get("top_comments", 50))
    fetch_pool = int(config.get("comments_fetch_pool", 150))

    videos = db.get_track_videos(track_id)
    already_done = set() if refresh else db.get_video_ids_with_comments(track_id)

    processed = 0
    skipped = 0
    disabled = 0
    errors = 0
    total_comments = 0
    category_counts: Dict[str, int] = {"missing_or_request": 0, "liked": 0, "both": 0, "other": 0}

    for v in videos:
        vid = v["video_id"]
        if vid in already_done:
            skipped += 1
            continue

        try:
            threads = client.get_comment_threads(vid, max_items=fetch_pool)
        except YouTubeAPIError as exc:
            if exc.status_code == 403 and exc.reason in {"commentsDisabled", "forbidden"}:
                logger.info("Comments disabled for video %s (%s)", vid, v["title"][:60])
                disabled += 1
                continue
            logger.warning("Failed fetching comments for %s: %s", vid, exc)
            errors += 1
            continue

        seen_texts = set()
        candidates: List[Dict[str, Any]] = []
        for item in threads:
            top = item.get("snippet", {}).get("topLevelComment", {})
            cid = top.get("id")
            cs = top.get("snippet", {})
            raw_text = cs.get("textDisplay") or cs.get("textOriginal") or ""
            norm = _norm_text(raw_text)
            if not cid or not norm or norm in seen_texts:
                continue
            seen_texts.add(norm)
            like_count = int(cs.get("likeCount", 0) or 0)
            reply_count = int(item.get("snippet", {}).get("totalReplyCount", 0) or 0)
            cls = classify_comment(raw_text, like_count=like_count)
            candidates.append(
                {
                    "comment_id": cid,
                    "author": cs.get("authorDisplayName", ""),
                    "text": raw_text.strip(),
                    "like_count": like_count,
                    "reply_count": reply_count,
                    "published_at": cs.get("publishedAt", ""),
                    "category": str(cls["category"]),
                    "matched_signals": str(cls["matched_signals"]),
                    "signal_score": float(cls["signal_score"]),
                }
            )

        candidates.sort(
            key=lambda c: (
                1 if c["category"] != "other" else 0,
                c["signal_score"],
                c["like_count"],
            ),
            reverse=True,
        )
        selected = candidates[:top_comments]
        db.replace_video_comments(vid, selected)

        processed += 1
        total_comments += len(selected)
        for c in selected:
            category_counts[c["category"]] = category_counts.get(c["category"], 0) + 1

        if processed % 10 == 0:
            logger.info("Comments progress: %d processed, %d saved total", processed, total_comments)

    logger.info(
        "Comments done for %s: processed=%d skipped=%d disabled=%d errors=%d saved=%d",
        track_id,
        processed,
        skipped,
        disabled,
        errors,
        total_comments,
    )
    return {
        "videos_processed": processed,
        "videos_skipped": skipped,
        "comments_disabled": disabled,
        "errors": errors,
        "comments_saved": total_comments,
        "categories": category_counts,
    }
