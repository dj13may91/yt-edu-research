"""Stage 3: Fetch, deduplicate, classify, and store top comments per video."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import re
from typing import Any, Dict, List

from src import yt_dlp_fallback
from src.comment_rules import classify_comment
from src.db import ResearchDB
from src.yt_client import YouTubeAPIError, YouTubeClient

logger = logging.getLogger(__name__)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _classify_and_rank(raw_comments: List[Dict[str, Any]], top_comments: int) -> List[Dict[str, Any]]:
    seen_texts = set()
    candidates: List[Dict[str, Any]] = []
    for item in raw_comments:
        cid = str(item.get("comment_id") or "")
        raw_text = str(item.get("text") or "")
        norm = _norm_text(raw_text)
        if not cid or not norm or norm in seen_texts:
            continue
        seen_texts.add(norm)
        like_count = int(item.get("like_count", 0) or 0)
        reply_count = int(item.get("reply_count", 0) or 0)
        cls = classify_comment(raw_text, like_count=like_count)
        candidates.append(
            {
                "comment_id": cid,
                "author": str(item.get("author") or ""),
                "text": raw_text.strip(),
                "like_count": like_count,
                "reply_count": reply_count,
                "published_at": str(item.get("published_at") or ""),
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
    return candidates[:top_comments]


def _extract_api_comments(threads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in threads:
        top = item.get("snippet", {}).get("topLevelComment", {})
        cid = top.get("id")
        cs = top.get("snippet", {})
        raw_text = cs.get("textDisplay") or cs.get("textOriginal") or ""
        if not cid or not raw_text:
            continue
        out.append(
            {
                "comment_id": cid,
                "author": cs.get("authorDisplayName", ""),
                "text": raw_text,
                "like_count": int(cs.get("likeCount", 0) or 0),
                "reply_count": int(item.get("snippet", {}).get("totalReplyCount", 0) or 0),
                "published_at": cs.get("publishedAt", ""),
            }
        )
    return out


def run_comments(
    client: YouTubeClient | None,
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
    refresh: bool = False,
) -> Dict[str, Any]:
    top_comments = int(config.get("top_comments", 50))
    fetch_pool = int(config.get("comments_fetch_pool", 150))

    videos = db.get_track_videos(track_id)
    already_done = set() if refresh else db.get_video_ids_with_comments(track_id)
    pending = [v for v in videos if v["video_id"] not in already_done]
    skipped = len(videos) - len(pending)

    processed = 0
    disabled = 0
    errors = 0
    total_comments = 0
    category_counts: Dict[str, int] = {"missing_or_request": 0, "liked": 0, "both": 0, "other": 0}
    use_yt_dlp = client is None
    yt_dlp_queue: List[Any] = []

    if not use_yt_dlp and client is not None:
        for idx, v in enumerate(pending):
            vid = v["video_id"]
            if use_yt_dlp:
                yt_dlp_queue.append(v)
                continue
            try:
                threads = client.get_comment_threads(vid, max_items=fetch_pool)
            except YouTubeAPIError as exc:
                if exc.reason == "quotaExceeded" or exc.status_code == 401:
                    logger.warning("YouTube API unavailable (%s); switching remaining videos to yt-dlp comments", exc)
                    use_yt_dlp = True
                    yt_dlp_queue.extend(pending[idx:])
                    break
                if exc.status_code == 403 and exc.reason in {"commentsDisabled", "forbidden"}:
                    logger.info("Comments disabled for video %s (%s)", vid, v["title"][:60])
                    disabled += 1
                    continue
                logger.warning("Failed fetching comments for %s: %s", vid, exc)
                errors += 1
                continue

            selected = _classify_and_rank(_extract_api_comments(threads), top_comments)
            db.replace_video_comments(vid, selected)
            processed += 1
            total_comments += len(selected)
            for c in selected:
                category_counts[c["category"]] = category_counts.get(c["category"], 0) + 1
            if processed % 10 == 0:
                logger.info("Comments progress (API): %d processed, %d saved total", processed, total_comments)
    else:
        yt_dlp_queue = pending

    if yt_dlp_queue:
        logger.info("Fetching comments via zero-quota yt-dlp for %d videos (3 workers)", len(yt_dlp_queue))

        def _worker(vid: str) -> List[Dict[str, Any]]:
            return yt_dlp_fallback.fetch_video_comments(vid, max_comments=fetch_pool)

        with ThreadPoolExecutor(max_workers=3) as pool:
            future_map = {pool.submit(_worker, v["video_id"]): v for v in yt_dlp_queue}
            for fut in as_completed(future_map):
                v = future_map[fut]
                vid = v["video_id"]
                try:
                    raw = fut.result()
                except Exception as exc:
                    msg = str(exc).lower()
                    if "disabled" in msg or "turned off" in msg:
                        disabled += 1
                    else:
                        logger.warning("yt-dlp comments failed for %s: %s", vid, exc)
                        errors += 1
                    continue

                selected = _classify_and_rank(raw, top_comments)
                db.replace_video_comments(vid, selected)
                processed += 1
                total_comments += len(selected)
                for c in selected:
                    category_counts[c["category"]] = category_counts.get(c["category"], 0) + 1
                if processed % 10 == 0:
                    logger.info("Comments progress (yt-dlp): %d processed, %d saved total", processed, total_comments)

    logger.info(
        "Comments done for %s: processed=%d skipped=%d disabled=%d errors=%d saved=%d (yt_dlp=%s)",
        track_id,
        processed,
        skipped,
        disabled,
        errors,
        total_comments,
        use_yt_dlp,
    )
    return {
        "videos_processed": processed,
        "videos_skipped": skipped,
        "comments_disabled": disabled,
        "errors": errors,
        "comments_saved": total_comments,
        "used_yt_dlp_fallback": use_yt_dlp,
        "categories": category_counts,
    }
