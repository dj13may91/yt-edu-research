"""Stage 5: Export compact Markdown summary and AI-friendly JSON index."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List

import query_db
from src.db import ResearchDB, utc_now
from src.seo_brief import build_seo_brief

logger = logging.getLogger(__name__)


def _fmt_subs(v) -> str:
    """Zero-quota (yt-dlp) discovery cannot read subscriber counts; show unknown, not 0."""
    n = int(v or 0)
    return f"{n:,}" if n > 0 else "—"


def _fmt_duration(sec: int) -> str:
    sec = max(0, int(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h{m:02d}m"
    return f"{m}m{s:02d}s"


def run_export(
    db: ResearchDB,
    track_id: str,
    exports_root: str | Path = "data/exports",
) -> Dict[str, Any]:
    out_dir = Path(exports_root) / track_id
    out_dir.mkdir(parents=True, exist_ok=True)

    top_channels = db.get_track_channels(track_id, role="top")
    similar_channels = db.get_track_channels(track_id, role="similar")
    videos = db.get_track_videos(track_id)

    # Comment stats per video and overall.
    comment_rows = db.conn.execute(
        """
        SELECT c.video_id, c.category, COUNT(*) AS cnt
        FROM comments c
        JOIN videos v ON v.video_id = c.video_id
        WHERE v.track_id = ?
        GROUP BY c.video_id, c.category
        """,
        (track_id,),
    ).fetchall()
    comment_by_video: Dict[str, Dict[str, int]] = {}
    comment_totals: Dict[str, int] = {"missing_or_request": 0, "liked": 0, "both": 0, "other": 0}
    for r in comment_rows:
        vid = r["video_id"]
        cat = r["category"]
        cnt = int(r["cnt"])
        comment_by_video.setdefault(vid, {})[cat] = cnt
        comment_totals[cat] = comment_totals.get(cat, 0) + cnt

    # Transcript stats.
    tr_rows = db.conn.execute(
        """
        SELECT t.video_id, t.language, t.is_generated, t.source, t.status,
               t.word_count, t.est_tokens
        FROM transcripts t
        JOIN videos v ON v.video_id = t.video_id
        WHERE v.track_id = ?
        """,
        (track_id,),
    ).fetchall()
    tr_by_video = {r["video_id"]: dict(r) for r in tr_rows}

    ch_rows = db.conn.execute(
        """
        SELECT tc.video_id, tc.chapter_index, tc.title, tc.start_sec, tc.end_sec,
               tc.word_count, tc.est_tokens
        FROM transcript_chapters tc
        JOIN videos v ON v.video_id = tc.video_id
        WHERE v.track_id = ?
        ORDER BY tc.video_id, tc.chapter_index
        """,
        (track_id,),
    ).fetchall()
    chapters_by_video: Dict[str, List[Dict[str, Any]]] = {}
    for r in ch_rows:
        chapters_by_video.setdefault(r["video_id"], []).append(dict(r))

    # Optional video_chapters mapping (from WS-3/WS-5).
    chapter_slugs_by_video: Dict[str, List[str]] = {}
    has_vc = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_chapters'"
    ).fetchone()
    if has_vc:
        vc_rows = db.conn.execute(
            """
            SELECT vc.video_id, vc.chapter_slug
            FROM video_chapters vc
            JOIN videos v ON v.video_id = vc.video_id
            WHERE v.track_id = ?
            ORDER BY vc.video_id, vc.chapter_slug
            """,
            (track_id,),
        ).fetchall()
        for r in vc_rows:
            chapter_slugs_by_video.setdefault(r["video_id"], [])
            if r["chapter_slug"] not in chapter_slugs_by_video[r["video_id"]]:
                chapter_slugs_by_video[r["video_id"]].append(r["chapter_slug"])

    subtag_breakdown = query_db.get_subtag_breakdown(db.conn, track_id)
    chapter_coverage = query_db.get_chapter_coverage(db.conn, track_id) if has_vc else None

    dur_buckets = {"under_30m": 0, "30m_to_1h": 0, "1h_to_2h": 0, "over_2h": 0}
    video_index: List[Dict[str, Any]] = []
    tr_ok = 0
    tr_no_cap = 0
    tr_err = 0
    total_est_tokens = 0

    for v in videos:
        vid = v["video_id"]
        dur = int(v["duration_sec"] or 0)
        if dur < 1800:
            dur_buckets["under_30m"] += 1
        elif dur < 3600:
            dur_buckets["30m_to_1h"] += 1
        elif dur < 7200:
            dur_buckets["1h_to_2h"] += 1
        else:
            dur_buckets["over_2h"] += 1

        tr = tr_by_video.get(vid)
        if tr:
            if tr["status"] == "ok":
                tr_ok += 1
                total_est_tokens += int(tr["est_tokens"] or 0)
            elif tr["status"] == "no_captions":
                tr_no_cap += 1
            else:
                tr_err += 1

        video_index.append(
            {
                "video_id": vid,
                "channel_id": v["channel_id"],
                "channel_title": v["channel_title"],
                "title": v["title"],
                "published_at": v["published_at"],
                "duration_sec": dur,
                "duration_bucket": query_db.duration_bucket(dur),
                "format_bucket": (
                    "short" if 0 < dur <= 60 else ("micro" if 60 < dur <= 300 else "long")
                ),
                "view_count": int(v["view_count"] or 0),
                "views_per_day": query_db.compute_views_per_day(
                    int(v["view_count"] or 0), v["published_at"], v["fetched_at"]
                ),
                "like_count": int(v["like_count"] or 0),
                "comment_count": int(v["comment_count"] or 0),
                "title_patterns": query_db.extract_title_patterns(v["title"]),
                "thumbnail_url": query_db.thumbnail_url(vid),
                "chapter_slugs": chapter_slugs_by_video.get(vid, []),
                "comment_buckets": comment_by_video.get(vid, {}),
                "transcript": (
                    {
                        "status": tr["status"],
                        "language": tr["language"],
                        "is_generated": bool(tr["is_generated"]) if tr["is_generated"] is not None else None,
                        "source": tr["source"],
                        "word_count": int(tr["word_count"] or 0),
                        "est_tokens": int(tr["est_tokens"] or 0),
                        "chapter_count": len(chapters_by_video.get(vid, [])),
                        "chapters": chapters_by_video.get(vid, []),
                    }
                    if tr
                    else {"status": "missing"}
                ),
            }
        )

    dataset_index = {
        "track_id": track_id,
        "exported_at": utc_now(),
        "stats": {
            "top_channels": len(top_channels),
            "similar_channels": len(similar_channels),
            "videos": len(videos),
            "duration_buckets": dur_buckets,
            "comments_total": sum(comment_totals.values()),
            "comment_categories": comment_totals,
            "transcripts_ok": tr_ok,
            "transcripts_no_captions": tr_no_cap,
            "transcripts_error": tr_err,
            "transcripts_missing": max(0, len(videos) - tr_ok - tr_no_cap - tr_err),
            "total_transcript_est_tokens": total_est_tokens,
        },
        "subtag_breakdown": subtag_breakdown,
        "chapter_coverage": chapter_coverage,
        "top_channels": [
            {
                "rank": r["rank"],
                "channel_id": r["channel_id"],
                "handle": r["handle"],
                "title": r["title"],
                "subscriber_count": r["subscriber_count"],
                "view_count": r["view_count"],
                "video_count": r["video_count"],
                "relevance_score": r["relevance_score"],
            }
            for r in top_channels
        ],
        "similar_channels": [
            {
                "rank": r["rank"],
                "channel_id": r["channel_id"],
                "handle": r["handle"],
                "title": r["title"],
                "subscriber_count": r["subscriber_count"],
                "view_count": r["view_count"],
                "relevance_score": r["relevance_score"],
            }
            for r in similar_channels
        ],
        "videos": video_index,
    }

    index_path = out_dir / "dataset_index.json"
    index_path.write_text(json.dumps(dataset_index, indent=2, ensure_ascii=False), encoding="utf-8")

    # Compact Markdown summary.
    lines = [
        f"# Track Summary: `{track_id}`",
        "",
        f"Exported at: {dataset_index['exported_at']}",
        "",
        "## Overview",
        f"- **Top channels:** {len(top_channels)}",
        f"- **Similar channels:** {len(similar_channels)}",
        f"- **Videos:** {len(videos)} (`<30m`: {dur_buckets['under_30m']}, `30m-1h`: {dur_buckets['30m_to_1h']}, `1h-2h`: {dur_buckets['1h_to_2h']}, `>2h`: {dur_buckets['over_2h']})",
        f"- **Comments stored:** {sum(comment_totals.values())} (`missing_or_request`: {comment_totals['missing_or_request']}, `liked`: {comment_totals['liked']}, `both`: {comment_totals['both']}, `other`: {comment_totals['other']})",
        f"- **Transcripts:** {tr_ok} ok, {tr_no_cap} no captions, {tr_err} errors, {max(0, len(videos) - tr_ok - tr_no_cap - tr_err)} not fetched (~{total_est_tokens:,} est. tokens total across full transcripts)",
        "",
        "## Top Channels",
        "| Rank | Channel | Handle | Subscribers | Views | Score |",
        "| ---: | --- | --- | ---: | ---: | ---: |",
    ]
    for r in top_channels:
        lines.append(
            f"| {r['rank']} | {r['title']} | {r['handle']} | {_fmt_subs(r['subscriber_count'])} | {int(r['view_count']):,} | {r['relevance_score']:.1f} |"
        )

    lines.extend(
        [
            "",
            "## Similar / Competitor Channels",
            "| Rank | Channel | Handle | Subscribers | Score |",
            "| ---: | --- | --- | ---: | ---: |",
        ]
    )
    for r in similar_channels:
        lines.append(
            f"| {r['rank']} | {r['title']} | {r['handle']} | {_fmt_subs(r['subscriber_count'])} | {r['relevance_score']:.1f} |"
        )

    lines.extend(
        [
            "",
            "## Top 15 Videos by Views",
            "| Video ID | Channel | Title | Duration | Views | Transcript | Chapters |",
            "| --- | --- | --- | ---: | ---: | --- | ---: |",
        ]
    )
    for vi in video_index[:15]:
        tinfo = vi["transcript"]
        t_label = (
            f"{tinfo['status']} ({tinfo.get('est_tokens', 0):,} tok)"
            if tinfo["status"] == "ok"
            else tinfo["status"]
        )
        title_short = (vi["title"] or "").replace("|", "/")[:60]
        lines.append(
            f"| `{vi['video_id']}` | {vi['channel_title']} | {title_short} | {_fmt_duration(vi['duration_sec'])} | {vi['view_count']:,} | {t_label} | {tinfo.get('chapter_count', 0)} |"
        )

    summary_path = out_dir / "summary.md"
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    repo_root = Path(__file__).resolve().parent.parent
    seo_brief = build_seo_brief(
        track_id,
        exports_root=exports_root,
        chapters_path=repo_root / "config" / "chapters.yaml",
        patterns_path=repo_root / "data" / "papers" / "patterns.json",
        playlists_path=repo_root / "data" / "channel_playlists.json",
        write_file=True,
    )
    seo_brief_path = out_dir / "seo_brief.json"

    logger.info("Exported %s, %s, and %s", summary_path, index_path, seo_brief_path)
    return {
        "summary_path": str(summary_path),
        "index_path": str(index_path),
        "seo_brief_path": str(seo_brief_path),
        "seo_brief_summary": seo_brief["summary"],
        "stats": dataset_index["stats"],
    }
