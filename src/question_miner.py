"""Deterministic, 0-AI-token miner for reference books and question types across videos, Shorts, transcripts, comments, and autocomplete."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests
import yaml

from src.autocomplete import fetch_suggestions
from src.db import ResearchDB, utc_now

logger = logging.getLogger(__name__)

DEFAULT_TAXONOMY_PATH = Path("config/question_taxonomy.yaml")

REQUEST_HINT_RE = re.compile(
    r"(\?|\b(please|pls|plz|chahiye|banao|upload|solve|karwa\s*do|bata\s*do|which\s*book|best\s*book|should\s*i\s*(buy|do|solve)|suggest|recommend|need|want|kaha\s*se|konsi\s*book|kaun\s*si\s*book)\b)",
    re.I,
)
SHORTS_HINT_RE = re.compile(r"#\s*shorts?\b|\byoutube\s*shorts\b", re.I)


def classify_format_bucket(
    duration_sec: int,
    title: str = "",
    description: str = "",
    tags: Sequence[str] = (),
) -> str:
    """Classify a video into 'short', 'micro' (1-5 min), or 'long' (>5 min)."""
    dur = int(duration_sec or 0)
    if 0 < dur <= 60:
        return "short"
    if 0 < dur <= 180:
        tag_text = " ".join(str(t) for t in (tags or ()))
        if SHORTS_HINT_RE.search(f"{title} {description} {tag_text}"):
            return "short"
    if 60 < dur <= 300:
        return "micro"
    return "long"


def load_taxonomy(path: str | Path = DEFAULT_TAXONOMY_PATH) -> Dict[str, Any]:
    """Load and compile regex patterns from config/question_taxonomy.yaml."""
    p = Path(path)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    def _compile_group(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        compiled: List[Dict[str, Any]] = []
        for item in items or []:
            slug = str(item["slug"]).strip()
            label = str(item.get("label") or slug).strip()
            patterns = [re.compile(pat, re.I) for pat in (item.get("patterns") or [])]
            compiled.append({"slug": slug, "label": label, "patterns": patterns})
        return compiled

    return {
        "books": _compile_group(raw.get("books", [])),
        "question_types": _compile_group(raw.get("question_types", [])),
        "autocomplete_question_modifiers": list(raw.get("autocomplete_question_modifiers") or []),
    }


def match_taxonomy_text(
    text: str,
    compiled_group: Sequence[Dict[str, Any]],
) -> List[Tuple[str, int]]:
    """Return list of (slug, hit_count) for every taxonomy entry matching text."""
    if not text:
        return []
    hits: List[Tuple[str, int]] = []
    for entry in compiled_group:
        total = 0
        for pat in entry["patterns"]:
            total += len(pat.findall(text))
        if total > 0:
            hits.append((entry["slug"], total))
    return hits


def _track_base_query(track_id: str, config: Dict[str, Any]) -> str:
    """Derive a clean base search phrase like 'class 9 maths' from track_id."""
    return str(config.get("base_query") or track_id.replace("_", " ")).strip()


def fetch_question_autocomplete(
    track_id: str,
    config: Dict[str, Any],
    taxonomy: Dict[str, Any],
    *,
    delay_sec: float = 0.2,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Run zero-quota YouTube autocomplete for question/book demand queries."""
    base = _track_base_query(track_id, config)
    modifiers = list(
        config.get("question_autocomplete_modifiers")
        or taxonomy.get("autocomplete_question_modifiers")
        or []
    )
    queries = [f"{base} {m}".strip() for m in modifiers]
    # Also add generic book-choice queries students type directly.
    queries.extend(
        [
            f"best book for {base}",
            f"{base} best reference book",
            f"{base} which book is best",
        ]
    )

    session = requests.Session()
    results: List[Dict[str, Any]] = []
    book_hits: Counter[str] = Counter()
    qtype_hits: Counter[str] = Counter()

    for idx, q in enumerate(queries):
        try:
            suggestions = fetch_suggestions(session, q, timeout=timeout)
        except Exception as exc:
            logger.warning("Autocomplete failed for %r: %s", q, exc)
            suggestions = []
        results.append({"query": q, "suggestions": suggestions})
        for s in suggestions:
            for slug, _ in match_taxonomy_text(s, taxonomy["books"]):
                book_hits[slug] += 1
            for slug, _ in match_taxonomy_text(s, taxonomy["question_types"]):
                qtype_hits[slug] += 1
        if delay_sec > 0 and idx + 1 < len(queries):
            time.sleep(delay_sec)

    return {
        "captured_at": utc_now(),
        "base_query": base,
        "queries": results,
        "book_suggestion_hits": dict(book_hits.most_common()),
        "question_type_suggestion_hits": dict(qtype_hits.most_common()),
    }


def _compute_gap_score(
    demand_requests: int,
    demand_likes: int,
    autocomplete_hits: int,
    supply_videos: int,
) -> float:
    """Deterministic demand-vs-supply gap indicator (higher = stronger unmet demand)."""
    demand_weight = demand_requests * 2.0 + math.log1p(max(demand_likes, 0)) * 1.5 + autocomplete_hits * 1.2
    if demand_weight <= 0:
        return 0.0
    return round(demand_weight / (1.0 + math.log1p(max(supply_videos, 0))), 2)


def run_question_mining(
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
    *,
    taxonomy_path: str | Path = DEFAULT_TAXONOMY_PATH,
    exports_root: str | Path = "data/exports",
    fetch_autocomplete: bool = True,
) -> Dict[str, Any]:
    """Mine books & question types across videos, Shorts, transcripts, comments, and autocomplete."""
    taxonomy = load_taxonomy(taxonomy_path)
    book_labels = {b["slug"]: b["label"] for b in taxonomy["books"]}
    qtype_labels = {q["slug"]: q["label"] for q in taxonomy["question_types"]}

    videos = db.get_track_videos(track_id)
    video_by_id: Dict[str, Dict[str, Any]] = {}
    format_by_video: Dict[str, str] = {}
    format_counts: Counter[str] = Counter()

    # Load transcripts (concatenating transcript_chapters or full_text).
    tr_text_by_vid: Dict[str, str] = {}
    for row in db.conn.execute(
        """
        SELECT t.video_id, t.full_text
        FROM transcripts t
        JOIN videos v ON v.video_id = t.video_id
        WHERE v.track_id = ? AND t.status = 'ok' AND t.full_text != ''
        """,
        (track_id,),
    ).fetchall():
        tr_text_by_vid[row["video_id"]] = str(row["full_text"] or "")

    ch_texts: Dict[str, List[str]] = defaultdict(list)
    for row in db.conn.execute(
        """
        SELECT tc.video_id, tc.text
        FROM transcript_chapters tc
        JOIN videos v ON v.video_id = tc.video_id
        WHERE v.track_id = ?
        ORDER BY tc.video_id, tc.chapter_index
        """,
        (track_id,),
    ).fetchall():
        ch_texts[row["video_id"]].append(str(row["text"] or ""))
    for vid, parts in ch_texts.items():
        if vid not in tr_text_by_vid:
            tr_text_by_vid[vid] = " ".join(parts)

    # Load chapter mappings if available.
    chapters_by_vid: Dict[str, List[str]] = defaultdict(list)
    has_vc = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_chapters'"
    ).fetchone()
    if has_vc:
        for row in db.conn.execute(
            """
            SELECT vc.video_id, vc.chapter_slug
            FROM video_chapters vc
            JOIN videos v ON v.video_id = vc.video_id
            WHERE v.track_id = ?
            """,
            (track_id,),
        ).fetchall():
            if row["chapter_slug"] not in chapters_by_vid[row["video_id"]]:
                chapters_by_vid[row["video_id"]].append(row["chapter_slug"])

    video_signals: List[Dict[str, Any]] = []
    # In-memory aggregations for rollup.
    supply_videos: Dict[Tuple[str, str], set[str]] = defaultdict(set)
    supply_title_desc_videos: Dict[Tuple[str, str], set[str]] = defaultdict(set)
    supply_transcript_only_videos: Dict[Tuple[str, str], set[str]] = defaultdict(set)
    supply_by_format: Dict[Tuple[str, str], Counter[str]] = defaultdict(Counter)
    supply_channels: Dict[Tuple[str, str], set[str]] = defaultdict(set)
    supply_views: Dict[Tuple[str, str], int] = defaultdict(int)

    channel_stats: Dict[str, Dict[str, Any]] = {}
    chapter_signals: Dict[str, Dict[str, Counter[str]]] = defaultdict(
        lambda: {"books": Counter(), "question_types": Counter()}
    )
    video_matched_summary: Dict[str, Dict[str, List[str]]] = {}

    for v in videos:
        vid = v["video_id"]
        v_dict = dict(v)
        try:
            tags = json.loads(v_dict.get("tags_json") or "[]")
        except (ValueError, TypeError):
            tags = []
        fmt = classify_format_bucket(
            int(v_dict.get("duration_sec") or 0),
            v_dict.get("title") or "",
            v_dict.get("description") or "",
            tags,
        )
        v_dict["format_bucket"] = fmt
        video_by_id[vid] = v_dict
        format_by_video[vid] = fmt
        format_counts[fmt] += 1

        ch_title = v_dict.get("channel_title") or v_dict["channel_id"]
        c_entry = channel_stats.setdefault(
            ch_title,
            {
                "channel_id": v_dict["channel_id"],
                "channel_title": ch_title,
                "videos_total": 0,
                "formats": Counter(),
                "views_total": 0,
                "books": Counter(),
                "question_types": Counter(),
            },
        )
        c_entry["videos_total"] += 1
        c_entry["formats"][fmt] += 1
        c_entry["views_total"] += int(v_dict.get("view_count") or 0)

        sources = {
            "title": str(v_dict.get("title") or ""),
            "description": str(v_dict.get("description") or ""),
            "tags": " ".join(str(t) for t in tags),
            "transcript": tr_text_by_vid.get(vid, ""),
        }

        matched_books_this_vid: set[str] = set()
        matched_qtypes_this_vid: set[str] = set()
        meta_books_this_vid: set[str] = set()
        meta_qtypes_this_vid: set[str] = set()

        for src_name, text in sources.items():
            if not text:
                continue
            for kind, group in (("book", taxonomy["books"]), ("question_type", taxonomy["question_types"])):
                for slug, hit_cnt in match_taxonomy_text(text, group):
                    video_signals.append(
                        {
                            "video_id": vid,
                            "signal_kind": kind,
                            "signal_slug": slug,
                            "match_source": src_name,
                            "hit_count": hit_cnt,
                            "format_bucket": fmt,
                        }
                    )
                    if kind == "book":
                        matched_books_this_vid.add(slug)
                        if src_name != "transcript":
                            meta_books_this_vid.add(slug)
                    else:
                        matched_qtypes_this_vid.add(slug)
                        if src_name != "transcript":
                            meta_qtypes_this_vid.add(slug)

        video_matched_summary[vid] = {
            "books": sorted(matched_books_this_vid),
            "question_types": sorted(matched_qtypes_this_vid),
            "meta_books": sorted(meta_books_this_vid),
            "meta_question_types": sorted(meta_qtypes_this_vid),
        }

        views = int(v_dict.get("view_count") or 0)
        for kind, slugs, meta_slugs in (
            ("book", matched_books_this_vid, meta_books_this_vid),
            ("question_type", matched_qtypes_this_vid, meta_qtypes_this_vid),
        ):
            for slug in slugs:
                key = (kind, slug)
                supply_videos[key].add(vid)
                supply_by_format[key][fmt] += 1
                supply_channels[key].add(ch_title)
                supply_views[key] += views
                if slug in meta_slugs:
                    supply_title_desc_videos[key].add(vid)
                else:
                    supply_transcript_only_videos[key].add(vid)
                if kind == "book":
                    c_entry["books"][slug] += 1
                    for ch_slug in chapters_by_vid.get(vid, ()):
                        chapter_signals[ch_slug]["books"][slug] += 1
                else:
                    c_entry["question_types"][slug] += 1
                    for ch_slug in chapters_by_vid.get(vid, ()):
                        chapter_signals[ch_slug]["question_types"][slug] += 1

    # Scan all comments in track.
    comment_rows = db.conn.execute(
        """
        SELECT c.comment_id, c.video_id, c.author, c.text, c.like_count,
               c.category, c.signal_score, v.title AS video_title, ch.title AS channel_title
        FROM comments c
        JOIN videos v ON v.video_id = c.video_id
        JOIN channels ch ON ch.channel_id = v.channel_id
        WHERE v.track_id = ?
        """,
        (track_id,),
    ).fetchall()

    comment_signals: List[Dict[str, Any]] = []
    demand_total: Counter[Tuple[str, str]] = Counter()
    demand_requests: Counter[Tuple[str, str]] = Counter()
    demand_likes: Counter[Tuple[str, str]] = Counter()

    tagged_request_comments: List[Dict[str, Any]] = []
    untagged_request_comments: List[Dict[str, Any]] = []

    for c in comment_rows:
        txt = str(c["text"] or "")
        likes = int(c["like_count"] or 0)
        is_req = c["category"] in ("missing_or_request", "both") or bool(REQUEST_HINT_RE.search(txt))

        b_hits = match_taxonomy_text(txt, taxonomy["books"])
        q_hits = match_taxonomy_text(txt, taxonomy["question_types"])

        for slug, _ in b_hits:
            comment_signals.append(
                {
                    "comment_id": c["comment_id"],
                    "video_id": c["video_id"],
                    "signal_kind": "book",
                    "signal_slug": slug,
                    "is_request": is_req,
                }
            )
            key = ("book", slug)
            demand_total[key] += 1
            if is_req:
                demand_requests[key] += 1
                demand_likes[key] += likes

        for slug, _ in q_hits:
            comment_signals.append(
                {
                    "comment_id": c["comment_id"],
                    "video_id": c["video_id"],
                    "signal_kind": "question_type",
                    "signal_slug": slug,
                    "is_request": is_req,
                }
            )
            key = ("question_type", slug)
            demand_total[key] += 1
            if is_req:
                demand_requests[key] += 1
                demand_likes[key] += likes

        if is_req and (b_hits or q_hits):
            tagged_request_comments.append(
                {
                    "comment_id": c["comment_id"],
                    "video_id": c["video_id"],
                    "channel_title": c["channel_title"],
                    "video_title": c["video_title"],
                    "like_count": likes,
                    "signal_score": float(c["signal_score"] or 0.0),
                    "books": [slug for slug, _ in b_hits],
                    "question_types": [slug for slug, _ in q_hits],
                    "text": txt[:320],
                }
            )
        elif c["category"] in ("missing_or_request", "both") and not b_hits and not q_hits:
            untagged_request_comments.append(
                {
                    "comment_id": c["comment_id"],
                    "video_id": c["video_id"],
                    "channel_title": c["channel_title"],
                    "like_count": likes,
                    "signal_score": float(c["signal_score"] or 0.0),
                    "text": txt[:280],
                }
            )

    db.replace_track_question_signals(track_id, video_signals, comment_signals)

    autocomplete_data: Optional[Dict[str, Any]] = None
    if fetch_autocomplete:
        autocomplete_data = fetch_question_autocomplete(track_id, config, taxonomy)
    ac_book_hits = (autocomplete_data or {}).get("book_suggestion_hits", {})
    ac_qtype_hits = (autocomplete_data or {}).get("question_type_suggestion_hits", {})

    def _build_summary_rows(kind: str, group: Sequence[Dict[str, Any]], ac_hits: Dict[str, int]) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for item in group:
            slug = item["slug"]
            key = (kind, slug)
            s_vids = len(supply_videos.get(key, set()))
            s_meta = len(supply_title_desc_videos.get(key, set()))
            s_tr_only = len(supply_transcript_only_videos.get(key, set()))
            d_tot = int(demand_total.get(key, 0))
            d_req = int(demand_requests.get(key, 0))
            d_likes = int(demand_likes.get(key, 0))
            ac_cnt = int(ac_hits.get(slug, 0))
            if s_vids == 0 and d_tot == 0 and ac_cnt == 0:
                continue
            rows.append(
                {
                    "slug": slug,
                    "label": item["label"],
                    "supply_videos": s_vids,
                    "supply_explicit_meta": s_meta,
                    "supply_transcript_only": s_tr_only,
                    "supply_by_format": {
                        "long": int(supply_by_format[key].get("long", 0)),
                        "micro": int(supply_by_format[key].get("micro", 0)),
                        "short": int(supply_by_format[key].get("short", 0)),
                    },
                    "supply_channels": len(supply_channels.get(key, set())),
                    "supply_views": int(supply_views.get(key, 0)),
                    "demand_comments": d_tot,
                    "demand_requests": d_req,
                    "demand_request_likes": d_likes,
                    "autocomplete_hits": ac_cnt,
                    "gap_score": _compute_gap_score(d_req, d_likes, ac_cnt, s_meta),
                }
            )
        rows.sort(key=lambda r: (-r["supply_videos"], -r["demand_requests"], -r["autocomplete_hits"]))
        return rows

    books_summary = _build_summary_rows("book", taxonomy["books"], ac_book_hits)
    qtypes_summary = _build_summary_rows("question_type", taxonomy["question_types"], ac_qtype_hits)

    # Sort evidence slices deterministically.
    tagged_request_comments.sort(
        key=lambda c: (-int(bool(c["books"])), -c["like_count"], -c["signal_score"])
    )
    untagged_request_comments.sort(key=lambda c: (-c["like_count"], -c["signal_score"]))

    top_question_videos: List[Dict[str, Any]] = []
    for vid, matched in video_matched_summary.items():
        if not matched["meta_books"] and not matched["meta_question_types"]:
            continue
        v = video_by_id[vid]
        top_question_videos.append(
            {
                "video_id": vid,
                "channel_title": v.get("channel_title") or "",
                "title": v.get("title") or "",
                "format_bucket": v["format_bucket"],
                "duration_sec": int(v.get("duration_sec") or 0),
                "view_count": int(v.get("view_count") or 0),
                "books": matched["meta_books"],
                "question_types": matched["meta_question_types"],
            }
        )
    top_question_videos.sort(key=lambda x: -x["view_count"])

    channel_matrix = []
    for ch in sorted(channel_stats.values(), key=lambda x: (-x["videos_total"], -x["views_total"])):
        channel_matrix.append(
            {
                "channel_id": ch["channel_id"],
                "channel_title": ch["channel_title"],
                "videos_total": ch["videos_total"],
                "formats": {
                    "long": int(ch["formats"].get("long", 0)),
                    "micro": int(ch["formats"].get("micro", 0)),
                    "short": int(ch["formats"].get("short", 0)),
                },
                "views_total": ch["views_total"],
                "top_books": [
                    {"slug": s, "label": book_labels.get(s, s), "videos": n}
                    for s, n in ch["books"].most_common(5)
                ],
                "top_question_types": [
                    {"slug": s, "label": qtype_labels.get(s, s), "videos": n}
                    for s, n in ch["question_types"].most_common(6)
                ],
            }
        )

    chapter_matrix = [
        {
            "chapter_slug": ch_slug,
            "books": dict(vals["books"].most_common(5)),
            "question_types": dict(vals["question_types"].most_common(6)),
        }
        for ch_slug, vals in sorted(chapter_signals.items())
    ]

    rollup = {
        "track_id": track_id,
        "generated_at": utc_now(),
        "overview": {
            "channels_with_videos": len(channel_stats),
            "videos_scanned": len(videos),
            "formats": {
                "long": int(format_counts.get("long", 0)),
                "micro": int(format_counts.get("micro", 0)),
                "short": int(format_counts.get("short", 0)),
            },
            "transcripts_scanned": len(tr_text_by_vid),
            "comments_scanned": len(comment_rows),
            "video_signal_rows": len(video_signals),
            "comment_signal_rows": len(comment_signals),
        },
        "books_summary": books_summary,
        "question_types_summary": qtypes_summary,
        "channel_matrix": channel_matrix,
        "chapter_matrix": chapter_matrix,
        "autocomplete_demand": autocomplete_data,
        "evidence": {
            "top_book_and_question_requests": tagged_request_comments[:50],
            "top_question_videos": top_question_videos[:40],
            "untagged_high_demand_requests": untagged_request_comments[:25],
        },
    }

    out_dir = Path(exports_root) / track_id
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "question_research.json"
    md_path = out_dir / "question_research.md"
    json_path.write_text(json.dumps(rollup, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(render_question_research_markdown(rollup), encoding="utf-8")

    logger.info(
        "Question mining complete for %s: %d channels, %d videos (%d long / %d micro / %d short), %d comments",
        track_id,
        rollup["overview"]["channels_with_videos"],
        rollup["overview"]["videos_scanned"],
        rollup["overview"]["formats"]["long"],
        rollup["overview"]["formats"]["micro"],
        rollup["overview"]["formats"]["short"],
        rollup["overview"]["comments_scanned"],
    )
    return {
        "json_path": str(json_path),
        "md_path": str(md_path),
        "overview": rollup["overview"],
        "books_found": len(books_summary),
        "question_types_found": len(qtypes_summary),
    }


def render_question_research_markdown(rollup: Dict[str, Any]) -> str:
    """Render a compact, human- and AI-readable Markdown rollup for Stage 4 synthesis."""
    ov = rollup["overview"]
    lines = [
        f"# Question & Reference Book Research: `{rollup['track_id']}`",
        "",
        f"Generated at: {rollup['generated_at']}",
        "",
        "## Coverage Overview",
        f"- **Channels with videos:** {ov['channels_with_videos']}",
        f"- **Videos scanned:** {ov['videos_scanned']} (`long >5m`: {ov['formats']['long']}, `micro 1-5m`: {ov['formats']['micro']}, `short <=60s`: {ov['formats']['short']})",
        f"- **Transcripts scanned:** {ov['transcripts_scanned']}",
        f"- **Comments scanned:** {ov['comments_scanned']}",
        "",
        "## Reference Books: Platform Supply vs. Student Demand",
        "| Book | Videos (Meta / Tr-Only) | Formats (L/M/S) | Channels | Views | Comment Requests (Likes) | Search Hits | Gap Score |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in rollup.get("books_summary", []):
        f = b["supply_by_format"]
        lines.append(
            f"| {b['label']} | {b['supply_videos']} ({b['supply_explicit_meta']}/{b['supply_transcript_only']}) | "
            f"{f['long']}/{f['micro']}/{f['short']} | {b['supply_channels']} | {b['supply_views']:,} | "
            f"{b['demand_requests']} ({b['demand_request_likes']:,}) | {b['autocomplete_hits']} | {b['gap_score']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Question Types: Platform Supply vs. Student Demand",
            "| Question Type | Videos (Meta / Tr-Only) | Formats (L/M/S) | Channels | Views | Comment Requests (Likes) | Search Hits | Gap Score |",
            "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for q in rollup.get("question_types_summary", []):
        f = q["supply_by_format"]
        lines.append(
            f"| {q['label']} | {q['supply_videos']} ({q['supply_explicit_meta']}/{q['supply_transcript_only']}) | "
            f"{f['long']}/{f['micro']}/{f['short']} | {q['supply_channels']} | {q['supply_views']:,} | "
            f"{q['demand_requests']} ({q['demand_request_likes']:,}) | {q['autocomplete_hits']} | {q['gap_score']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Channel Coverage Matrix",
            "| Channel | Videos (L/M/S) | Total Views | Top Books | Top Question Types |",
            "| --- | --- | ---: | --- | --- |",
        ]
    )
    for ch in rollup.get("channel_matrix", []):
        f = ch["formats"]
        top_b = ", ".join(f"{x['label']} ({x['videos']})" for x in ch["top_books"][:3]) or "—"
        top_q = ", ".join(f"{x['label']} ({x['videos']})" for x in ch["top_question_types"][:3]) or "—"
        lines.append(
            f"| {ch['channel_title']} | {ch['videos_total']} ({f['long']}/{f['micro']}/{f['short']}) | "
            f"{ch['views_total']:,} | {top_b} | {top_q} |"
        )

    top_reqs = rollup.get("evidence", {}).get("top_book_and_question_requests", [])[:20]
    if top_reqs:
        lines.extend(["", "## Top Student Book & Question Requests (Comments)"])
        for c in top_reqs:
            tags = ", ".join(c["books"] + c["question_types"])
            clean_txt = " ".join(c["text"].split())
            lines.append(f"- **[{c['like_count']} likes | {c['channel_title']} | {tags}]** {clean_txt}")

    lines.append("")
    return "\n".join(lines)
