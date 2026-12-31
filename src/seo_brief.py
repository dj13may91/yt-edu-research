"""Deterministic 0-token SEO Brief & Frame Sutra Playlist Gap exporter.

Combines:
- config/chapters.yaml (canonical chapter taxonomy)
- data/exports/<track_id>/autocomplete.json (real YouTube search suggestions)
- data/exports/<track_id>/question_research.json (book & question-type demand)
- data/exports/<track_id>/dataset_index.json (chapter coverage, velocity, request subtags)
- data/papers/patterns.json (exam weightage & archetype mix, when available)
- data/channel_playlists.json (Frame Sutra @motionpadhai live playlists, synced via yt-dlp)

Outputs:
- data/exports/<track_id>/seo_brief.json (compact, chapter-indexed JSON for UI + youtube-seo-optimizer)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from src.db import utc_now

logger = logging.getLogger(__name__)

# Competitor channel/teacher names to strip from SEO tag seeds & primary keywords
# (youtube-seo-optimizer rule: never stuff competitor names into tags/metadata).
COMPETITOR_NAME_RE = re.compile(
    r"\b("
    r"pw|physics\s*wallah|magnet\s*brains?|dear\s*sir|vedantu|byju'?s?|unacademy|"
    r"next\s*toppers?|shobhit\s*nirwan|prashant\s*kirad|ritik\s*sir|mkr|green\s*board|"
    r"learnohub|ranveer\s*maths|ashish\s*4\s*students|science\s*and\s*fun|just\s*padhle|"
    r"padhle|exphub|digraj\s*sir|gyaani\s*keeda|cbse\s*class\s*videos|edumantra|"
    r"ignite\s*india|bkp|bhai\s*ki\s*padhai|simran\s*sahni|kullu\s*sir|alakh\s*pandey|"
    r"[a-z]+\s+(?:sir|ma'?am|mam)"
    r")\b",
    re.I,
)

FORMAT_PATTERNS = {
    "shorts": re.compile(r"#?shorts?\b|\b1\s*min\b|\b60\s*sec\b", re.I),
    "one_shot": re.compile(r"\bone\s*shot\b|\bfull\s*chapter\b|\brevision\b|\bmarathon\b", re.I),
    "important_questions": re.compile(
        r"\bimportant\b|\bpyq\b|\bprevious\s*year\b|\bexpected\b|\bexam\b|\bexemplar\b|"
        r"\bmcq\b|\bcase\s*based\b|\bassertion\b|\btrap\b",
        re.I,
    ),
    "ncert_solutions": re.compile(
        r"\bex(ercise)?\.?\s*\d+|\bq\s*\d+|\bexample\s*\d+|\bncert\s*sol",
        re.I,
    ),
    "proof_or_hard": re.compile(
        r"\bprove\b|\bproof\b|\btheorem\b|\bwhy\b|\bhots\b|\btricky\b|\bhard\b",
        re.I,
    ),
}

SUBJECT_PATTERNS = {
    "maths": re.compile(r"\b(math|maths|mathematics|ganit|ganita)\b", re.I),
    "science": re.compile(r"\b(science|vigyan)\b", re.I),
    "physics": re.compile(r"\b(physics|bhautik)\b", re.I),
}

QUESTION_TYPE_LABELS = {
    "ncert_exercise": "NCERT Exercise Solutions",
    "proof_theorem": "Visual Proofs & Theorems",
    "sample_paper_exam": "Sample Paper / Exam Qs",
    "important_repeated": "Most Repeated / Important Qs",
    "hots_tricky": "HOTS / Tricky Questions",
    "pyq": "Previous Year Questions (PYQs)",
    "case_study": "Case-Based Questions",
    "assertion_reason": "Assertion-Reason MCQs",
    "mcq": "MCQs / Objective Practice",
    "numericals": "Numericals & Calculations",
    "word_problems": "Word Problems",
}


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read %s: %s", path, exc)
        return None


def _sanitize_seo_text(text: str) -> str:
    """Clean text for YouTube metadata safety (strip < > \", preserve apostrophes, collapse whitespace)."""
    cleaned = re.sub(r"[<>\"]", " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _build_dynamic_competitor_re(dataset_index: Dict[str, Any]) -> Optional[re.Pattern[str]]:
    """Derive a regex from discovered competitor channel titles/handles in dataset_index."""
    generic = {"class", "maths", "math", "science", "physics", "ncert", "cbse", "board", "official", "hindi", "english"}
    terms: List[str] = []
    for key in ("top_channels", "similar_channels"):
        for ch in dataset_index.get(key) or []:
            for field in (ch.get("title"), str(ch.get("handle") or "").lstrip("@")):
                val = re.sub(r"\s+", " ", str(field or "")).strip()
                if len(val) < 4 or val.lower() in generic:
                    continue
                if "frame sutra" in val.lower() or "motionpadhai" in val.lower() or "framesutrastudy" in val.lower():
                    continue
                terms.append(re.escape(val))
    if not terms:
        return None
    return re.compile(r"\b(?:" + "|".join(dict.fromkeys(terms)) + r")\b", re.I)


def is_clean_seo_query(query: str, extra_competitor_re: Optional[re.Pattern[str]] = None) -> bool:
    """Return True if query is non-empty, safe, and free of competitor channel names."""
    raw = str(query or "").strip()
    if COMPETITOR_NAME_RE.search(raw):
        return False
    if extra_competitor_re and extra_competitor_re.search(raw):
        return False
    q = _sanitize_seo_text(raw)
    if len(q) < 4 or len(q) > 95:
        return False
    return True


def _safe_tag_total_len(tags: List[str]) -> int:
    """Match youtube-seo-optimizer Section 2C safe tag-length formula."""
    if not tags:
        return 0
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


def parse_track_id(track_id: str) -> Tuple[Optional[int], Optional[str]]:
    """Parse 'class_9_maths' -> (9, 'maths')."""
    m = re.match(r"^class_(\d+)_([a-z]+)$", track_id.strip().lower())
    if not m:
        return None, None
    return int(m.group(1)), m.group(2)


def playlist_matches_track(title: str, track_id: str) -> bool:
    """Check whether a YouTube playlist title belongs to the given track."""
    cls_num, subject = parse_track_id(track_id)
    if cls_num is None or not subject:
        return False
    clean = str(title or "")
    # Match class number strictly (e.g. "Class 9", "Grade 9", "9th", but not "Class 10").
    cls_re = re.compile(rf"\b(class|grade)\s*{cls_num}\b|\b{cls_num}th\b", re.I)
    if not cls_re.search(clean):
        return False
    subj_re = SUBJECT_PATTERNS.get(subject)
    if subj_re and subj_re.search(clean):
        return True
    # Ganita Manjari / Ganita Prakash are NCERT Maths series.
    if subject == "maths" and re.search(r"\bganita\s*(manjari|prakash)\b", clean, re.I):
        return True
    return False


def _compile_chapter_patterns(chapter_defs: List[Dict[str, Any]]) -> List[Tuple[str, List[re.Pattern[str]]]]:
    compiled: List[Tuple[str, List[re.Pattern[str]]]] = []
    for ch in chapter_defs:
        slug = ch["slug"]
        pats: List[re.Pattern[str]] = []
        for p in ch.get("match_patterns") or []:
            try:
                pats.append(re.compile(p, re.I))
            except re.error:
                logger.warning("Invalid regex pattern %r in chapter %s", p, slug)
        # Also allow matching by exact chapter title words if >= 5 chars.
        title = str(ch.get("title") or "").strip()
        if len(title) >= 5:
            pats.append(re.compile(re.escape(title), re.I))
        compiled.append((slug, pats))
    return compiled


def match_chapter_slugs(text: str, compiled_patterns: List[Tuple[str, List[re.Pattern[str]]]]) -> List[str]:
    """Return matching canonical chapter slugs for a playlist or video title."""
    clean = str(text or "")
    if not clean:
        return []
    matched: List[str] = []
    for slug, pats in compiled_patterns:
        if any(p.search(clean) for p in pats):
            matched.append(slug)
    return matched


def _fetch_playlist_videos(pid: str, timeout_sec: int) -> Tuple[List[Dict[str, Any]], str]:
    pl_url = f"https://www.youtube.com/playlist?list={pid}"
    videos: List[Dict[str, Any]] = []
    try:
        vproc = subprocess.run(
            ["yt-dlp", "--flat-playlist", "--dump-single-json", pl_url],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Timed out fetching playlist %s after %ss", pid, timeout_sec)
        return videos, "timeout"
    if vproc.returncode != 0 or not vproc.stdout.strip():
        logger.warning("yt-dlp failed for playlist %s (rc=%s)", pid, vproc.returncode)
        return videos, "error"
    try:
        pl_data = json.loads(vproc.stdout)
        for ve in pl_data.get("entries") or []:
            vid = str(ve.get("id") or "").strip()
            vtitle = str(ve.get("title") or "").strip()
            if not vid or not vtitle or vtitle in {"[Deleted video]", "[Private video]"}:
                continue
            dur = ve.get("duration")
            videos.append(
                {
                    "video_id": vid,
                    "title": vtitle,
                    "duration_sec": int(dur) if isinstance(dur, (int, float)) else None,
                }
            )
    except json.JSONDecodeError:
        logger.warning("Could not parse yt-dlp JSON for playlist %s", pid)
        return videos, "error"
    return videos, "ok"


def sync_channel_playlists(
    channel_handle: str = "@framesutrastudy",
    output_path: str | Path = "data/channel_playlists.json",
    timeout_sec: int = 60,
    max_workers: int = 4,
) -> Dict[str, Any]:
    """Fetch public playlists and their video titles for a YouTube handle with 0 API quota via yt-dlp."""
    handle = channel_handle.strip()
    if not handle.startswith("@"):
        handle = f"@{handle}"
    if not re.match(r"^@[A-Za-z0-9._-]+$", handle):
        raise ValueError(f"Invalid YouTube channel handle: {channel_handle!r}")

    playlists_url = f"https://www.youtube.com/{handle}/playlists"
    proc = subprocess.run(
        ["yt-dlp", "--flat-playlist", "--dump-single-json", playlists_url],
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(
            f"yt-dlp failed fetching {playlists_url} (rc={proc.returncode}): {proc.stderr.strip()[:300]}"
        )

    root = json.loads(proc.stdout)
    entries = root.get("entries") or []
    channel_title = root.get("channel") or root.get("uploader") or handle
    channel_id = root.get("channel_id") or root.get("uploader_id") or ""

    valid_entries: List[Tuple[str, str]] = []
    for entry in entries:
        pid = str(entry.get("id") or "").strip()
        ptitle = str(entry.get("title") or "").strip()
        if pid and ptitle and re.match(r"^[A-Za-z0-9_-]+$", pid):
            valid_entries.append((pid, ptitle))

    results_by_pid: Dict[str, Tuple[List[Dict[str, Any]], str]] = {}
    if valid_entries:
        workers = max(1, min(int(max_workers or 1), len(valid_entries)))
        if workers == 1:
            for pid, _ in valid_entries:
                results_by_pid[pid] = _fetch_playlist_videos(pid, timeout_sec)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                future_map = {
                    pool.submit(_fetch_playlist_videos, pid, timeout_sec): pid
                    for pid, _ in valid_entries
                }
                for fut in concurrent.futures.as_completed(future_map):
                    pid = future_map[fut]
                    try:
                        results_by_pid[pid] = fut.result()
                    except Exception as exc:
                        logger.warning("Playlist fetch failed for %s: %s", pid, exc)
                        results_by_pid[pid] = ([], "error")

    playlists_out: List[Dict[str, Any]] = []
    total_videos = 0
    failed_fetches = 0
    for pid, ptitle in valid_entries:
        videos, fetch_status = results_by_pid.get(pid, ([], "error"))
        if fetch_status == "ok":
            total_videos += len(videos)
        else:
            failed_fetches += 1
        playlists_out.append(
            {
                "playlist_id": pid,
                "title": ptitle,
                "url": f"https://www.youtube.com/playlist?list={pid}",
                "is_shorts_playlist": bool(FORMAT_PATTERNS["shorts"].search(ptitle)),
                "fetch_status": fetch_status,
                "video_count": len(videos) if fetch_status == "ok" else None,
                "videos": videos,
            }
        )

    snapshot = {
        "schema_version": 1,
        "visibility_scope": "public_only",
        "synced_at": utc_now(),
        "channel_handle": handle,
        "channel_id": channel_id,
        "channel_title": channel_title,
        "playlist_count": len(playlists_out),
        "failed_playlist_fetches": failed_fetches,
        "total_videos": total_videos,
        "playlists": playlists_out,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("Synced %d playlists (%d videos) for %s -> %s", len(playlists_out), total_videos, handle, out)
    return snapshot


def _load_track_chapters(chapters_path: Path, track_id: str) -> List[Dict[str, Any]]:
    if not chapters_path.exists():
        return []
    raw = yaml.safe_load(chapters_path.read_text(encoding="utf-8")) or {}
    tracks = raw.get("tracks") or {}
    track_block = tracks.get(track_id) or {}
    chapters = track_block.get("chapters") or []
    return [dict(c) for c in chapters if isinstance(c, dict) and c.get("slug")]


def _index_exam_patterns(patterns_data: Optional[Dict[str, Any]], track_id: str) -> Dict[str, Dict[str, Any]]:
    if not patterns_data:
        return {}
    by_slug: Dict[str, Dict[str, Any]] = {}
    for group in patterns_data.get("groups") or []:
        if group.get("track_id") != track_id:
            continue
        for row in group.get("chapter_heatmap") or []:
            slug = row.get("slug")
            if not slug or slug == "unmapped":
                continue
            existing = by_slug.get(slug)
            if existing is None:
                by_slug[slug] = {
                    "question_count": int(row.get("question_count") or 0),
                    "marks": int(row.get("marks") or 0),
                    "marks_share_pct": float(row.get("marks_share_pct") or 0.0),
                    "redraw_count": int(row.get("redraw_count") or 0),
                    "exam_types": [group.get("exam_type") or "exam"],
                }
            else:
                existing["question_count"] += int(row.get("question_count") or 0)
                existing["marks"] += int(row.get("marks") or 0)
                existing["marks_share_pct"] = round(
                    max(existing["marks_share_pct"], float(row.get("marks_share_pct") or 0.0)), 1
                )
                existing["redraw_count"] += int(row.get("redraw_count") or 0)
                et = group.get("exam_type") or "exam"
                if et not in existing["exam_types"]:
                    existing["exam_types"].append(et)
    return by_slug


def _build_tag_seeds(
    track_id: str,
    chapter_title: str,
    chapter_no: Optional[int],
    clean_queries: List[str],
    top_q_types: List[str],
    extra_competitor_re: Optional[re.Pattern[str]] = None,
) -> List[str]:
    cls_num, subject = parse_track_id(track_id)
    subject_label = "Maths" if subject == "maths" else (subject or "").title()
    candidates: List[str] = []

    if cls_num and subject_label:
        candidates.append(f"class {cls_num} {subject_label.lower()} {chapter_title.lower()}")
        # Omit ambiguous numeric chapter tag for class_9_maths because Ganita Manjari 2026-27
        # renumbered chapters (Ch 1 = Coordinates, Ch 3 = World of Numbers) vs old NCERT.
        if chapter_no is not None and track_id != "class_9_maths":
            candidates.append(f"class {cls_num} {subject_label.lower()} ch {chapter_no}")
        if track_id == "class_9_maths":
            candidates.append(f"ganita manjari {chapter_title.lower()}")
            candidates.append("class 9 maths new ncert 2026-27")
        else:
            candidates.append(f"ncert class {cls_num} {subject_label.lower()}")

    for q in clean_queries[:8]:
        candidates.append(q.lower())

    for qt in top_q_types[:3]:
        label = QUESTION_TYPE_LABELS.get(qt, qt.replace("_", " "))
        if cls_num:
            candidates.append(f"class {cls_num} {chapter_title.lower()} {label.lower()}")

    # Deduplicate case-insensitively and enforce youtube-seo-optimizer <= 450 safe buffer.
    tags: List[str] = []
    seen = set()
    for raw in candidates:
        raw_str = str(raw or "").strip()
        if COMPETITOR_NAME_RE.search(raw_str):
            continue
        if extra_competitor_re and extra_competitor_re.search(raw_str):
            continue
        t = _sanitize_seo_text(raw_str).replace(",", "").strip()
        if len(t) < 2 or len(t) > 95:
            continue
        key = t.lower()
        if key in seen:
            continue
        if _safe_tag_total_len(tags + [t]) > 450 or len(tags) >= 14:
            break
        seen.add(key)
        tags.append(t)
    return tags


def build_seo_brief(
    track_id: str,
    *,
    exports_root: str | Path = "data/exports",
    chapters_path: str | Path = "config/chapters.yaml",
    patterns_path: str | Path = "data/papers/patterns.json",
    playlists_path: str | Path = "data/channel_playlists.json",
    private_catalog_path: Optional[str | Path] = "data/private/channel_catalog.local.json",
    write_file: bool = True,
) -> Dict[str, Any]:
    """Compile a compact, chapter-indexed SEO & Playlist Gap brief for a single track."""
    exports_dir = Path(exports_root) / track_id
    dataset_index = _read_json(exports_dir / "dataset_index.json") or {}
    autocomplete = _read_json(exports_dir / "autocomplete.json") or {}
    question_research = _read_json(exports_dir / "question_research.json") or {}
    studio_feedback_data = _read_json(exports_dir / "studio_feedback.json") or {}
    patterns_data = _read_json(Path(patterns_path))
    playlists_data = _read_json(Path(playlists_path)) or {}

    chapter_defs = _load_track_chapters(Path(chapters_path), track_id)
    compiled_patterns = _compile_chapter_patterns(chapter_defs)
    dynamic_competitor_re = _build_dynamic_competitor_re(dataset_index)

    # Index dataset_index chapter_coverage by canonical chapter_slug (query_db.get_chapter_coverage schema).
    cov_by_slug: Dict[str, Dict[str, Any]] = {}
    cov_block = dataset_index.get("chapter_coverage") or {}
    for row in cov_block.get("chapters") or []:
        c_slug = row.get("chapter_slug") or row.get("slug")
        if c_slug:
            cov_by_slug[c_slug] = row

    # Index question_research chapter_matrix by slug.
    qr_by_slug: Dict[str, Dict[str, Any]] = {}
    for row in question_research.get("chapter_matrix") or []:
        if row.get("chapter_slug"):
            qr_by_slug[row["chapter_slug"]] = row

    # Autocomplete chapters dict: slug -> list[str].
    ac_by_slug: Dict[str, List[str]] = autocomplete.get("chapters") or {}

    # Studio feedback chapters dict: slug -> metrics/flags.
    studio_by_slug: Dict[str, Dict[str, Any]] = studio_feedback_data.get("chapters") or {}

    # Exam patterns heatmap by slug.
    exam_by_slug = _index_exam_patterns(patterns_data, track_id)

    # Optional privacy-safe reconciliation with local gitignored private/unlisted catalog.
    from src.channel_private import summarize_private_coverage

    private_summary = summarize_private_coverage(
        private_catalog_path,
        track_id,
        compiled_patterns,
        FORMAT_PATTERNS,
        playlist_matches_track,
        match_chapter_slugs,
    )
    private_by_slug: Dict[str, Dict[str, Any]] = (private_summary or {}).get("by_slug") or {}

    # Filter Frame Sutra playlists to those belonging to this track.
    visibility_scope = (
        "public_plus_private_counts"
        if private_summary is not None
        else (playlists_data.get("visibility_scope") or "public_only")
    )
    track_playlists: List[Dict[str, Any]] = []
    playlists_by_slug: Dict[str, List[Dict[str, Any]]] = {}
    videos_by_slug: Dict[str, List[Dict[str, Any]]] = {}

    for pl in playlists_data.get("playlists") or []:
        ptitle = str(pl.get("title") or "")
        if not playlist_matches_track(ptitle, track_id):
            continue
        matched_slugs = match_chapter_slugs(ptitle, compiled_patterns)
        pl_videos = pl.get("videos") or []
        fetch_status = pl.get("fetch_status") or "ok"
        pl_video_count = pl.get("video_count")
        if pl_video_count is None and fetch_status == "ok":
            pl_video_count = len(pl_videos)

        pl_summary = {
            "playlist_id": pl.get("playlist_id"),
            "title": ptitle,
            "url": pl.get("url"),
            "is_shorts_playlist": bool(pl.get("is_shorts_playlist")),
            "fetch_status": fetch_status,
            "video_count": pl_video_count,
            "matched_chapters": matched_slugs,
        }
        track_playlists.append(pl_summary)

        # Attribute each video by its own title first; only inherit playlist chapter when
        # the playlist resolves unambiguously to a single chapter slug.
        attributed_slugs_from_videos: set[str] = set()
        for v in pl_videos:
            vtitle = str(v.get("title") or "")
            v_slugs = match_chapter_slugs(vtitle, compiled_patterns)
            if not v_slugs and len(matched_slugs) == 1:
                v_slugs = matched_slugs
            if not v_slugs:
                continue
            vid_entry = {
                "video_id": v.get("video_id"),
                "title": vtitle,
                "duration_sec": v.get("duration_sec"),
                "playlist_id": pl.get("playlist_id"),
                "is_short": bool(pl.get("is_shorts_playlist"))
                or bool(FORMAT_PATTERNS["shorts"].search(vtitle))
                or (isinstance(v.get("duration_sec"), int) and 0 < v["duration_sec"] <= 180),
            }
            for slug in v_slugs:
                attributed_slugs_from_videos.add(slug)
                videos_by_slug.setdefault(slug, []).append(vid_entry)

        # Attach playlist summary only to unambiguous single-chapter playlists or chapters
        # actually matched by at least one video inside the playlist.
        pl_target_slugs = set(matched_slugs) if len(matched_slugs) == 1 else attributed_slugs_from_videos
        for slug in sorted(pl_target_slugs):
            playlists_by_slug.setdefault(slug, []).append(pl_summary)

    # If chapter_defs is empty (track not in chapters.yaml), synthesize from available slugs.
    if not chapter_defs:
        all_slugs = sorted(set(cov_by_slug) | set(ac_by_slug) | set(qr_by_slug) | set(exam_by_slug))
        chapter_defs = [
            {"slug": s, "title": s.replace("_", " ").title(), "ncert_chapter_no": i + 1}
            for i, s in enumerate(all_slugs)
        ]

    chapters_out: Dict[str, Dict[str, Any]] = {}
    chapters_by_no: Dict[str, str] = {}
    status_counts = {"covered": 0, "partial": 0, "missing": 0, "unknown": 0}

    for ch in chapter_defs:
        slug = ch["slug"]
        title = str(ch.get("title") or slug.replace("_", " ").title())
        ch_no = ch.get("ncert_chapter_no")
        legacy_no = ch.get("legacy_ncert_chapter_no")
        legacy_only = ch_no is None and legacy_no is not None
        if ch_no is not None:
            chapters_by_no[str(ch_no)] = slug

        raw_ac = ac_by_slug.get(slug) or []
        clean_queries = [
            _sanitize_seo_text(q)
            for q in raw_ac
            if is_clean_seo_query(q, extra_competitor_re=dynamic_competitor_re)
        ]
        # Deduplicate preserving order.
        clean_queries = list(dict.fromkeys(clean_queries))[:12]

        # Separate queries that explicitly reference a mismatched legacy NCERT chapter number
        # so they do not leak into current-syllabus primary_keywords or tag_seeds.
        legacy_queries: List[str] = []
        active_queries: List[str] = clean_queries
        if ch_no is not None and legacy_no is not None and legacy_no != ch_no:
            legacy_no_re = re.compile(rf"\b(?:ch(?:apter)?\.?\s*0*{int(legacy_no)})\b", re.I)
            active_queries = []
            for q in clean_queries:
                if legacy_no_re.search(q):
                    legacy_queries.append(q)
                else:
                    active_queries.append(q)

        qr = qr_by_slug.get(slug) or {}
        q_types_dict: Dict[str, int] = qr.get("question_types") or {}
        books_dict: Dict[str, int] = qr.get("books") or {}
        top_q_types = [k for k, _ in sorted(q_types_dict.items(), key=lambda kv: kv[1], reverse=True)][:5]
        top_books = [k for k, _ in sorted(books_dict.items(), key=lambda kv: kv[1], reverse=True)][:4]

        cov = cov_by_slug.get(slug) or {}
        comp_video_count = int(cov.get("videos") if cov.get("videos") is not None else (cov.get("video_count") or 0))
        comp_captions_ok = cov.get("captions_ok")
        if comp_video_count > 0 and comp_captions_ok is not None:
            comp_caption_pct: Optional[float] = round(100.0 * int(comp_captions_ok) / comp_video_count, 1)
        else:
            comp_caption_pct = cov.get("caption_coverage_pct")

        subtags = cov.get("top_subtags") or cov.get("top_request_subtags") or {}
        if isinstance(subtags, dict):
            subtags_list = [k for k, _ in sorted(subtags.items(), key=lambda kv: kv[1], reverse=True)][:5]
        else:
            subtags_list = list(subtags)[:5]

        exam = exam_by_slug.get(slug)

        fs_pls = playlists_by_slug.get(slug, [])
        fs_vids = videos_by_slug.get(slug, [])
        # Deduplicate videos across playlists by video_id.
        dedup_vids: List[Dict[str, Any]] = []
        seen_vids = set()
        for v in fs_vids:
            vid = v.get("video_id")
            if vid and vid not in seen_vids:
                seen_vids.add(vid)
                dedup_vids.append(v)

        fetch_incomplete = any(p.get("fetch_status", "ok") != "ok" for p in fs_pls)

        all_fs_titles_blob = " \n ".join(
            [p["title"] for p in fs_pls] + [str(v.get("title") or "") for v in dedup_vids]
        )

        priv = private_by_slug.get(slug) or {}
        priv_fmts = priv.get("formats_present") or {}
        unlisted_vid_count = int(priv.get("unlisted_video_count") or 0)
        private_vid_count = int(priv.get("private_video_count") or 0)
        unlisted_pl_count = int(priv.get("unlisted_playlist_count") or 0)
        private_pl_count = int(priv.get("private_playlist_count") or 0)
        non_public_vids = unlisted_vid_count + private_vid_count
        non_public_pls = unlisted_pl_count + private_pl_count

        has_main_playlist = any(not p.get("is_shorts_playlist") for p in fs_pls) or bool(priv_fmts.get("main_playlist"))
        has_shorts = (
            any(p.get("is_shorts_playlist") for p in fs_pls)
            or any(v.get("is_short") for v in dedup_vids)
            or bool(priv_fmts.get("shorts"))
        )
        has_one_shot = bool(FORMAT_PATTERNS["one_shot"].search(all_fs_titles_blob)) or bool(priv_fmts.get("one_shot"))
        has_important_qs = bool(FORMAT_PATTERNS["important_questions"].search(all_fs_titles_blob)) or bool(
            priv_fmts.get("important_questions")
        )
        has_ncert_sol = bool(FORMAT_PATTERNS["ncert_solutions"].search(all_fs_titles_blob)) or bool(
            priv_fmts.get("ncert_solutions")
        )
        has_proof_hard = bool(FORMAT_PATTERNS["proof_or_hard"].search(all_fs_titles_blob)) or bool(
            priv_fmts.get("proof_or_hard")
        )

        total_reconciled_vids = len(dedup_vids) + non_public_vids
        if fetch_incomplete and not dedup_vids and non_public_vids == 0:
            status = "unknown"
        elif not fs_pls and not dedup_vids and non_public_pls == 0 and non_public_vids == 0:
            status = "missing"
        elif has_main_playlist and total_reconciled_vids >= 3 and (has_one_shot or has_important_qs or has_shorts):
            status = "covered"
        else:
            status = "partial"
        if not legacy_only:
            status_counts[status] += 1

        # Build prioritized actionable recommendations (what is NOT added yet & can/should be added).
        recommended: List[Dict[str, str]] = []
        cls_num, _ = parse_track_id(track_id)
        ch_studio = studio_by_slug.get(slug)
        if legacy_only:
            pass
        elif fetch_incomplete:
            recommended.append(
                {
                    "priority": "medium",
                    "kind": "resync_playlist",
                    "label": "Re-sync Playlist (Fetch Timed Out / Failed)",
                    "reason": "Playlist item fetch did not complete cleanly; re-run --sync-playlists before assuming missing formats.",
                }
            )
        else:
            if ch_studio and ch_studio.get("needs_refresh"):
                st_flags = ch_studio.get("flags") or {}
                if st_flags.get("high_impressions_low_ctr") or st_flags.get("low_ctr"):
                    recommended.append(
                        {
                            "priority": "high",
                            "kind": "refresh_title_thumbnail",
                            "label": f"Refresh Title/Thumbnail (Studio CTR {ch_studio.get('avg_ctr_pct')}%)",
                            "reason": "YouTube Studio flagged low CTR on existing video(s) in this chapter.",
                        }
                    )
                if st_flags.get("low_avd"):
                    recommended.append(
                        {
                            "priority": "high",
                            "kind": "improve_hook_retention",
                            "label": f"Tighten Hook / Pacing (Studio AVD {ch_studio.get('avg_pct_viewed')}%)",
                            "reason": "YouTube Studio flagged low average percentage viewed on video(s) in this chapter.",
                        }
                    )
            if not has_main_playlist:
                pub_label = (
                    f"Create or Publish Chapter Playlist ({title})"
                    if visibility_scope == "public_only"
                    else f"Create Chapter Playlist ({title})"
                )
                pub_reason = (
                    "No public Frame Sutra long-form playlist found for this chapter (unlisted/draft playlists are excluded)."
                    if visibility_scope == "public_only"
                    else "No dedicated Frame Sutra long-form playlist exists for this chapter yet."
                )
                recommended.append(
                    {
                        "priority": "high",
                        "kind": "playlist",
                        "label": pub_label,
                        "reason": pub_reason,
                    }
                )
            if not has_one_shot and (
                any(FORMAT_PATTERNS["one_shot"].search(q) for q in clean_queries) or comp_video_count > 0
            ):
                recommended.append(
                    {
                        "priority": "high",
                        "kind": "one_shot",
                        "label": "Add One-Shot / Revision Lesson",
                        "reason": "High autocomplete & competitor search demand for One-Shot revision.",
                    }
                )
            if not has_important_qs and (
                any(k in q_types_dict for k in ("important_repeated", "pyq", "sample_paper_exam", "mcq", "case_study"))
                or (exam and exam.get("marks_share_pct", 0) >= 4.0)
                or any(FORMAT_PATTERNS["important_questions"].search(q) for q in clean_queries)
            ):
                extra = f" ({exam['marks_share_pct']}% exam marks)" if exam and exam.get("marks_share_pct") else ""
                recommended.append(
                    {
                        "priority": "high",
                        "kind": "important_questions",
                        "label": f"Add Important Qs / PYQ / Exam Traps{extra}",
                        "reason": "Strong student demand for exam-focused & repeated questions.",
                    }
                )
            if not has_proof_hard and any(k in q_types_dict for k in ("proof_theorem", "hots_tricky")):
                recommended.append(
                    {
                        "priority": "medium",
                        "kind": "hard_questions",
                        "label": "Add Single Hard Q / Visual Proof (Tier 1)",
                        "reason": "Tier-1 beachhead queries where small channels outrank 10M-sub lectures.",
                    }
                )
            if not has_ncert_sol and "ncert_exercise" in q_types_dict:
                recommended.append(
                    {
                        "priority": "medium",
                        "kind": "ncert_solutions",
                        "label": "Add NCERT Exercise / Solved Examples",
                        "reason": f"{q_types_dict['ncert_exercise']} student/competitor mentions of NCERT exercises.",
                    }
                )
            if not has_shorts:
                recommended.append(
                    {
                        "priority": "medium",
                        "kind": "shorts_funnel",
                        "label": "Add Shorts Funnel (1-min visual hook / trap)",
                        "reason": "No Shorts linked to this chapter yet to drive discovery into long-form.",
                    }
                )

        # Find top autocomplete queries not clearly echoed in current FS video titles.
        lower_blob = all_fs_titles_blob.lower()
        uncovered_queries: List[str] = []
        if not fetch_incomplete:
            for q in active_queries:
                tokens = [
                    tok
                    for tok in re.findall(r"[a-z0-9]+", q.lower())
                    if len(tok) >= 4 and tok not in {"class", "maths", "ncert", "chapter", "cbse"}
                ]
                if not tokens or not any(tok in lower_blob for tok in tokens[:2]):
                    uncovered_queries.append(q)
            uncovered_queries = uncovered_queries[:5]

        # Deterministic priority score (0-100) for sorting gaps.
        score = 0
        if status == "missing":
            score += 35
        elif status == "partial":
            score += 18
        elif status == "unknown":
            score += 10
        score += min(20, len(clean_queries) * 2)
        score += min(20, sum(q_types_dict.values()))
        if exam:
            score += min(25, int(round(exam.get("marks_share_pct", 0.0) * 2.0)))
        elif comp_video_count > 0:
            score += min(15, comp_video_count)
        priority_score = min(100, score)

        tag_seeds = _build_tag_seeds(
            track_id,
            title,
            ch_no,
            active_queries,
            top_q_types,
            extra_competitor_re=dynamic_competitor_re,
        )
        quiz_ideas = [
            f"10-sec visual check on {QUESTION_TYPE_LABELS.get(qt, qt.replace('_', ' '))} ({title})"
            for qt in top_q_types[:3]
        ]
        research_status = (
            "not_researched"
            if (comp_video_count == 0 and not clean_queries and not q_types_dict and not exam)
            else "researched"
        )

        fs_cov_entry: Dict[str, Any] = {
            "playlist_count": len(fs_pls) + non_public_pls,
            "video_count": None if (fetch_incomplete and not dedup_vids and non_public_vids == 0) else total_reconciled_vids,
            "public_video_count": None if (fetch_incomplete and not dedup_vids) else len(dedup_vids),
            "unlisted_video_count": unlisted_vid_count,
            "private_video_count": private_vid_count,
            "fetch_incomplete": fetch_incomplete,
            "playlists": [
                {
                    "playlist_id": p["playlist_id"],
                    "title": p["title"],
                    "url": p["url"],
                    "is_shorts_playlist": p["is_shorts_playlist"],
                    "fetch_status": p.get("fetch_status", "ok"),
                    "video_count": p["video_count"],
                }
                for p in fs_pls
            ],
            "sample_videos": [
                {"video_id": v["video_id"], "title": v["title"]}
                for v in dedup_vids[:5]
            ],
            "formats_present": {
                "main_playlist": has_main_playlist,
                "shorts": has_shorts,
                "one_shot": has_one_shot,
                "important_questions": has_important_qs,
                "ncert_solutions": has_ncert_sol,
            },
        }

        chapters_out[slug] = {
            "slug": slug,
            "title": title,
            "ncert_chapter_no": ch_no,
            "legacy_ncert_chapter_no": legacy_no,
            "legacy_only": legacy_only,
            "research_status": research_status,
            "status": status,
            "priority_score": 0 if legacy_only else priority_score,
            "fs_coverage": fs_cov_entry,
            "recommended_additions": recommended,
            "uncovered_queries": uncovered_queries,
            "autocomplete_queries": active_queries,
            "legacy_queries": legacy_queries,
            "top_question_types": [
                {"type": qt, "label": QUESTION_TYPE_LABELS.get(qt, qt.replace("_", " ").title()), "count": q_types_dict[qt]}
                for qt in top_q_types
            ],
            "top_books": [{"book": b, "count": books_dict[b]} for b in top_books],
            "student_request_subtags": subtags_list,
            "exam_weightage": exam,
            "studio_feedback": ch_studio,
            "competitor_metrics": {
                "video_count": comp_video_count,
                "avg_views_per_day": cov.get("avg_views_per_day"),
                "caption_coverage_pct": comp_caption_pct,
                "request_comments": int(cov.get("request_comments") or 0),
            },
            "seo_packaging_hints": {
                "primary_keywords": active_queries[:5] or ([f"Class {cls_num} {title}"] if cls_num else [title]),
                "tag_seeds": tag_seeds,
                "tag_seeds_safe_len": _safe_tag_total_len(tag_seeds),
                "quiz_or_short_ideas": quiz_ideas,
            },
        }

    active_chapters = [ch for ch in chapters_out.values() if not ch.get("legacy_only")]

    # Build top priority gaps list sorted by priority_score desc (active syllabus chapters only).
    top_gaps = sorted(
        [
            {
                "slug": ch["slug"],
                "title": ch["title"],
                "ncert_chapter_no": ch["ncert_chapter_no"],
                "status": ch["status"],
                "priority_score": ch["priority_score"],
                "top_action": ch["recommended_additions"][0]["label"] if ch["recommended_additions"] else "Expand depth",
            }
            for ch in active_chapters
            if ch["status"] != "covered" or ch["recommended_additions"]
        ],
        key=lambda x: (-x["priority_score"], x["ncert_chapter_no"] or 999),
    )[:8]

    brief = {
        "schema_version": 1,
        "track_id": track_id,
        "generated_at": utc_now(),
        "channel_snapshot": {
            "channel_handle": playlists_data.get("channel_handle") or "@framesutrastudy",
            "channel_title": playlists_data.get("channel_title") or "Frame Sutra",
            "visibility_scope": visibility_scope,
            "synced_at": playlists_data.get("synced_at"),
            "private_reconciled_at": (private_summary or {}).get("synced_at"),
            "matched_playlist_count": len(track_playlists),
            "matched_video_count": sum(int(p["video_count"] or 0) for p in track_playlists),
            "matched_non_public_videos": (private_summary or {}).get("matched_non_public_videos", 0),
            "failed_playlist_fetches": sum(1 for p in track_playlists if p.get("fetch_status", "ok") != "ok"),
            "playlists": track_playlists,
        },
        "summary": {
            "total_chapters": len(active_chapters),
            "covered_chapters": status_counts["covered"],
            "partial_chapters": status_counts["partial"],
            "missing_chapters": status_counts["missing"],
            "unknown_chapters": status_counts["unknown"],
            "total_recommended_additions": sum(len(c["recommended_additions"]) for c in active_chapters),
            "studio_feedback_summary": studio_feedback_data.get("summary") if studio_feedback_data else None,
            "top_priority_gaps": top_gaps,
        },
        "chapters_by_no": chapters_by_no,
        "chapters": chapters_out,
    }

    if write_file:
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_path = exports_dir / "seo_brief.json"
        out_path.write_text(json.dumps(brief, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        logger.info("Exported SEO brief -> %s (%d chapters)", out_path, len(chapters_out))

    return brief


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build 0-token SEO briefs & Frame Sutra playlist gap reports.")
    parser.add_argument("--track", default=None, help="Single track ID (e.g. class_9_maths)")
    parser.add_argument("--all-tracks", action="store_true", help="Build seo_brief.json for all configured tracks")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync live @framesutrastudy playlists via yt-dlp first")
    parser.add_argument(
        "--sync-private",
        action="store_true",
        help="Sync authenticated private/unlisted catalog to gitignored data/private/channel_catalog.local.json",
    )
    parser.add_argument("--channel-handle", default="@framesutrastudy", help="YouTube channel handle to sync")
    parser.add_argument("--config", default="config/tracks.yaml", help="Path to tracks.yaml")
    parser.add_argument("--exports-root", default="data/exports", help="Exports root directory")
    parser.add_argument("--playlists-path", default="data/channel_playlists.json", help="Playlist snapshot JSON path")
    parser.add_argument(
        "--private-catalog-path",
        default="data/private/channel_catalog.local.json",
        help="Optional local gitignored private/unlisted catalog path",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    repo_root = Path(__file__).resolve().parent.parent
    playlists_path = Path(args.playlists_path)
    if not playlists_path.is_absolute():
        playlists_path = repo_root / playlists_path

    private_catalog_path = Path(args.private_catalog_path)
    if not private_catalog_path.is_absolute():
        private_catalog_path = repo_root / private_catalog_path

    if args.sync_playlists:
        sync_channel_playlists(channel_handle=args.channel_handle, output_path=playlists_path)

    if args.sync_private:
        from src.channel_private import sync_private_channel_catalog

        sync_private_channel_catalog(output_path=private_catalog_path)

    exports_root = Path(args.exports_root)
    if not exports_root.is_absolute():
        exports_root = repo_root / exports_root

    tracks: List[str] = []
    if args.track:
        tracks = [args.track]
    elif args.all_tracks:
        cfg_path = Path(args.config)
        if not cfg_path.is_absolute():
            cfg_path = repo_root / cfg_path
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        tracks = sorted((raw.get("tracks") or {}).keys())
    else:
        if not args.sync_playlists and not args.sync_private:
            raise SystemExit("Specify --track <id>, --all-tracks, --sync-playlists, or --sync-private.")

    results = {}
    for tid in tracks:
        brief = build_seo_brief(
            tid,
            exports_root=exports_root,
            chapters_path=repo_root / "config" / "chapters.yaml",
            patterns_path=repo_root / "data" / "papers" / "patterns.json",
            playlists_path=playlists_path,
            private_catalog_path=private_catalog_path,
            write_file=True,
        )
        results[tid] = brief["summary"]

    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
