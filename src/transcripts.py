"""Stage 4: Fetch token-minimal transcripts (no video download) and slice into chapters."""

from __future__ import annotations

import html
import json
import logging
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from src.db import ResearchDB

logger = logging.getLogger(__name__)

INNERTUBE_PLAYER_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
ANDROID_UA = "com.google.android.youtube/20.10.38"
ANDROID_CLIENT_VERSION = "20.10.38"

NOISE_TAG_RE = re.compile(r"\[[^\]]{1,30}\]|\([^\)]{0,20}(?:music|applause|laughter|cheer|sfx)[^\)]{0,20}\)", re.I)
ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
CHAPTER_LINE_RE = re.compile(
    r"(?:^|\s)((?:\d{1,2}:)?\d{1,2}:\d{2})\s*[-–—:|]?\s*(.+?)$"
)
VTT_TIME_RE = re.compile(
    r"(?P<sh>\d{2}):(?P<sm>\d{2}):(?P<ss>\d{2})\.(?P<sms>\d{3})\s*-->\s*"
    r"(?P<eh>\d{2}):(?P<em>\d{2}):(?P<es>\d{2})\.(?P<ems>\d{3})"
)


def clean_caption_text(text: str) -> str:
    """Strip HTML entities, sound tags, zero-width chars, and extra whitespace."""
    if not text:
        return ""
    s = html.unescape(text)
    s = ZERO_WIDTH_RE.sub("", s)
    s = s.replace("\n", " ").replace("\r", " ")
    s = NOISE_TAG_RE.sub(" ", s)
    s = re.sub(r"♪+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def deduplicate_rolling_segments(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove duplicate/overlapping text typical of YouTube auto-captions."""
    cleaned: List[Dict[str, Any]] = []
    prev_words: List[str] = []

    for seg in segments:
        txt = clean_caption_text(str(seg.get("text", "")))
        if not txt:
            continue
        words = txt.split()
        if not words:
            continue

        # Exact match or prefix of previous caption.
        lower_words = [w.lower() for w in words]
        lower_prev = [w.lower() for w in prev_words]
        if lower_words == lower_prev:
            continue

        # Trim longest suffix-prefix overlap (up to 12 words).
        overlap = 0
        max_k = min(len(lower_prev), len(lower_words), 12)
        for k in range(max_k, 0, -1):
            if lower_prev[-k:] == lower_words[:k]:
                overlap = k
                break
        trimmed_words = words[overlap:] if overlap > 0 else words
        if not trimmed_words:
            continue

        cleaned.append(
            {
                "start": float(seg.get("start", 0.0)),
                "duration": float(seg.get("duration", 0.0)),
                "text": " ".join(trimmed_words),
            }
        )
        prev_words = words

    return cleaned


def _timestamp_to_sec(ts: str) -> int:
    parts = [int(p) for p in ts.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def _format_sec(sec: int) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def parse_chapters_from_description(description: str, duration_sec: int) -> List[Tuple[int, str]]:
    """Extract monotonically increasing (start_sec, title) chapter markers from description."""
    if not description:
        return []
    found: List[Tuple[int, str]] = []
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = CHAPTER_LINE_RE.search(line)
        if not m:
            continue
        sec = _timestamp_to_sec(m.group(1))
        title = m.group(2).strip(" -–—:|•\t")
        if not title or len(title) > 140:
            continue
        if duration_sec > 0 and sec >= duration_sec:
            continue
        found.append((sec, title))

    # Deduplicate and enforce monotonic increasing timestamps.
    ordered: List[Tuple[int, str]] = []
    last_sec = -1
    for sec, title in found:
        if sec > last_sec:
            ordered.append((sec, title))
            last_sec = sec
    return ordered if len(ordered) >= 2 else []


def slice_transcript_into_chapters(
    segments: List[Dict[str, Any]],
    description: str,
    duration_sec: int,
    chunk_minutes: int = 10,
) -> List[Dict[str, Any]]:
    """Slice cleaned timed segments into description chapters or fixed N-minute chunks."""
    if not segments:
        return []

    max_end = max(
        duration_sec,
        int(max(s["start"] + max(s.get("duration", 0.0), 1.0) for s in segments)),
    )
    desc_chapters = parse_chapters_from_description(description, max_end)

    ranges: List[Tuple[int, int, str]] = []
    if desc_chapters:
        for i, (start_sec, title) in enumerate(desc_chapters):
            end_sec = desc_chapters[i + 1][0] if i + 1 < len(desc_chapters) else max_end
            if end_sec > start_sec:
                ranges.append((start_sec, end_sec, title))
    else:
        step = max(60, int(chunk_minutes) * 60)
        idx = 1
        cur = 0
        while cur < max_end:
            end_sec = min(cur + step, max_end)
            ranges.append((cur, end_sec, f"Chunk {idx} ({_format_sec(cur)}-{_format_sec(end_sec)})"))
            cur = end_sec
            idx += 1

    chapters: List[Dict[str, Any]] = []
    chapter_index = 0
    for start_sec, end_sec, title in ranges:
        texts = [
            s["text"]
            for s in segments
            if start_sec <= s["start"] < end_sec
        ]
        if not texts:
            continue
        body = " ".join(texts)
        word_count = len(body.split())
        chapters.append(
            {
                "chapter_index": chapter_index,
                "title": title,
                "start_sec": start_sec,
                "end_sec": end_sec,
                "word_count": word_count,
                "est_tokens": int(round(word_count * 1.3)),
                "text": body,
            }
        )
        chapter_index += 1
    return chapters


def _select_caption_track(
    tracks: List[Dict[str, Any]],
    preferred_langs: List[str],
) -> Optional[Dict[str, Any]]:
    if not tracks:
        return None

    def score_lang(track: Dict[str, Any]) -> Tuple[int, int, int]:
        lang = str(track.get("languageCode", "")).lower()
        is_auto = track.get("kind") == "asr"
        lang_rank = len(preferred_langs) + 1
        for i, pref in enumerate(preferred_langs):
            p = pref.lower()
            if lang == p:
                lang_rank = i
                break
            if lang.startswith(p + "-") or p.startswith(lang + "-"):
                lang_rank = i
                break
        return (lang_rank, 1 if is_auto else 0, 0)

    return sorted(tracks, key=score_lang)[0]


def _parse_timedtext_xml(xml_text: str) -> List[Dict[str, Any]]:
    segments: List[Dict[str, Any]] = []
    root = ET.fromstring(xml_text)
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "p":
            t_ms = int(elem.attrib.get("t", "0") or 0)
            d_ms = int(elem.attrib.get("d", "0") or 0)
            raw = "".join(elem.itertext())
            if raw.strip():
                segments.append({"start": t_ms / 1000.0, "duration": d_ms / 1000.0, "text": raw})
        elif tag == "text":
            start = float(elem.attrib.get("start", "0") or 0)
            dur = float(elem.attrib.get("dur", "0") or 0)
            raw = "".join(elem.itertext())
            if raw.strip():
                segments.append({"start": start, "duration": dur, "text": raw})
    return segments


def _parse_json3(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    segments: List[Dict[str, Any]] = []
    for ev in payload.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        raw = "".join(s.get("utf8", "") for s in segs)
        if not raw.strip():
            continue
        start = float(ev.get("tStartMs", 0)) / 1000.0
        dur = float(ev.get("dDurationMs", 0)) / 1000.0
        segments.append({"start": start, "duration": dur, "text": raw})
    return segments


def _parse_vtt(vtt_text: str) -> List[Dict[str, Any]]:
    segments: List[Dict[str, Any]] = []
    lines = vtt_text.splitlines()
    i = 0
    while i < len(lines):
        m = VTT_TIME_RE.search(lines[i])
        if not m:
            i += 1
            continue
        start = (
            int(m.group("sh")) * 3600
            + int(m.group("sm")) * 60
            + int(m.group("ss"))
            + int(m.group("sms")) / 1000.0
        )
        end = (
            int(m.group("eh")) * 3600
            + int(m.group("em")) * 60
            + int(m.group("es"))
            + int(m.group("ems")) / 1000.0
        )
        i += 1
        cue_lines: List[str] = []
        while i < len(lines) and lines[i].strip():
            clean_line = re.sub(r"<[^>]+>", "", lines[i]).strip()
            if clean_line:
                cue_lines.append(clean_line)
            i += 1
        if cue_lines:
            segments.append({"start": start, "duration": max(0.0, end - start), "text": " ".join(cue_lines)})
    return segments


def _fetch_via_innertube_android(
    session: requests.Session,
    video_id: str,
    preferred_langs: List[str],
    timeout: int = 20,
) -> Tuple[Optional[List[Dict[str, Any]]], str, Optional[bool], str]:
    """Primary method: YouTube InnerTube ANDROID player endpoint (verified on this VM)."""
    payload = {
        "context": {"client": {"clientName": "ANDROID", "clientVersion": ANDROID_CLIENT_VERSION}},
        "videoId": video_id,
    }
    resp = session.post(
        INNERTUBE_PLAYER_URL,
        json=payload,
        headers={"Content-Type": "application/json", "User-Agent": ANDROID_UA},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    tracks = (
        data.get("captions", {})
        .get("playerCaptionsTracklistRenderer", {})
        .get("captionTracks", [])
    )
    if not tracks:
        return None, "", None, "no_captions"

    track = _select_caption_track(tracks, preferred_langs)
    if not track:
        return None, "", None, "no_captions"
    base_url = track.get("baseUrl", "")
    lang = str(track.get("languageCode", ""))
    is_auto = track.get("kind") == "asr"
    if not base_url:
        return None, lang, is_auto, "empty_base_url"

    t_resp = session.get(base_url, headers={"User-Agent": ANDROID_UA}, timeout=timeout)
    t_resp.raise_for_status()
    body = t_resp.text.strip()
    if not body:
        return None, lang, is_auto, "empty_timedtext"

    if body.startswith("{"):
        segs = _parse_json3(json.loads(body))
    else:
        segs = _parse_timedtext_xml(body)

    if not segs:
        return None, lang, is_auto, "parsed_empty"
    return segs, lang, is_auto, "ok"


def _fetch_via_transcript_api(
    video_id: str,
    preferred_langs: List[str],
) -> Tuple[Optional[List[Dict[str, Any]]], str, Optional[bool], str]:
    """Fallback 1: youtube-transcript-api (v1.x)."""
    from youtube_transcript_api import YouTubeTranscriptApi

    api = YouTubeTranscriptApi()
    tlist = api.list(video_id)
    chosen = None
    for lang in preferred_langs:
        try:
            chosen = tlist.find_manually_created_transcript([lang])
            break
        except Exception:
            pass
    if chosen is None:
        for lang in preferred_langs:
            try:
                chosen = tlist.find_generated_transcript([lang])
                break
            except Exception:
                pass
    if chosen is None:
        for tr in tlist:
            chosen = tr
            break
    if chosen is None:
        return None, "", None, "no_captions"

    fetched = chosen.fetch()
    segs = [
        {"start": float(item.start), "duration": float(item.duration), "text": str(item.text)}
        for item in fetched
    ]
    return segs, str(chosen.language_code), bool(chosen.is_generated), "ok"


def _fetch_via_yt_dlp(
    video_id: str,
    preferred_langs: List[str],
) -> Tuple[Optional[List[Dict[str, Any]]], str, Optional[bool], str]:
    """Fallback 2: yt-dlp subtitle-only fetch (--skip-download)."""
    sub_langs = ",".join(preferred_langs)
    with tempfile.TemporaryDirectory() as tmpdir:
        out_tmpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            "yt-dlp",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            sub_langs,
            "--sub-format",
            "vtt",
            "-o",
            out_tmpl,
            f"https://www.youtube.com/watch?v={video_id}",
        ]
        subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=60)
        vtts = sorted(Path(tmpdir).glob(f"{video_id}*.vtt"))
        if not vtts:
            return None, "", None, "no_vtt"
        vtt_file = vtts[0]
        parts = vtt_file.name.split(".")
        lang = parts[-2] if len(parts) >= 3 else ""
        segs = _parse_vtt(vtt_file.read_text(encoding="utf-8", errors="ignore"))
        if not segs:
            return None, lang, True, "empty_vtt"
        return segs, lang, True, "ok"


def fetch_video_transcript(
    session: requests.Session,
    video_id: str,
    preferred_langs: List[str],
) -> Dict[str, Any]:
    errors: List[str] = []

    # 1. Primary: InnerTube ANDROID
    try:
        segs, lang, is_gen, status = _fetch_via_innertube_android(session, video_id, preferred_langs)
        if status == "ok" and segs:
            return {
                "status": "ok",
                "source": "innertube_android",
                "language": lang,
                "is_generated": is_gen,
                "segments": segs,
                "error": "",
            }
        if status == "no_captions":
            return {
                "status": "no_captions",
                "source": "innertube_android",
                "language": "",
                "is_generated": None,
                "segments": [],
                "error": "No caption tracks advertised",
            }
        errors.append(f"innertube_android:{status}")
    except Exception as exc:
        errors.append(f"innertube_android:{type(exc).__name__}:{str(exc)[:80]}")

    # 2. Fallback 1: youtube-transcript-api
    try:
        segs, lang, is_gen, status = _fetch_via_transcript_api(video_id, preferred_langs)
        if status == "ok" and segs:
            return {
                "status": "ok",
                "source": "youtube_transcript_api",
                "language": lang,
                "is_generated": is_gen,
                "segments": segs,
                "error": "",
            }
        errors.append(f"youtube_transcript_api:{status}")
    except Exception as exc:
        errors.append(f"youtube_transcript_api:{type(exc).__name__}:{str(exc)[:80]}")

    # 3. Fallback 2: yt-dlp subtitles only
    try:
        segs, lang, is_gen, status = _fetch_via_yt_dlp(video_id, preferred_langs)
        if status == "ok" and segs:
            return {
                "status": "ok",
                "source": "yt_dlp",
                "language": lang,
                "is_generated": is_gen,
                "segments": segs,
                "error": "",
            }
        errors.append(f"yt_dlp:{status}")
    except Exception as exc:
        errors.append(f"yt_dlp:{type(exc).__name__}:{str(exc)[:80]}")

    return {
        "status": "error",
        "source": "none",
        "language": "",
        "is_generated": None,
        "segments": [],
        "error": " | ".join(errors)[:500],
    }


def run_transcripts(
    db: ResearchDB,
    track_id: str,
    config: Dict[str, Any],
    refresh: bool = False,
    retry_no_captions: bool = False,
    sleep_sec: float = 0.5,
) -> Dict[str, Any]:
    preferred_langs: List[str] = config.get("transcript_langs", ["en", "en-IN", "hi", "hi-IN"])
    chunk_minutes = int(config.get("chunk_minutes", 10))
    videos = db.get_track_videos(track_id)
    if refresh:
        already_done = set()
    elif retry_no_captions:
        already_done = db.get_video_ids_by_transcript_status(track_id, ("ok", "error"))
    else:
        already_done = db.get_video_ids_with_transcripts(track_id)

    session = requests.Session()
    ok_count = 0
    no_cap_count = 0
    err_count = 0
    skipped = 0
    sources: Dict[str, int] = {}
    total_tokens = 0
    total_chapters = 0

    for i, v in enumerate(videos, start=1):
        vid = v["video_id"]
        if vid in already_done:
            skipped += 1
            continue

        result = fetch_video_transcript(session, vid, preferred_langs)
        status = result["status"]
        source = result["source"]

        if status == "ok":
            deduped = deduplicate_rolling_segments(result["segments"])
            full_text = " ".join(s["text"] for s in deduped)
            chapters = slice_transcript_into_chapters(
                deduped,
                description=v["description"] or "",
                duration_sec=int(v["duration_sec"] or 0),
                chunk_minutes=chunk_minutes,
            )
            db.upsert_transcript(
                vid,
                language=result["language"],
                is_generated=result["is_generated"],
                source=source,
                status="ok",
                full_text=full_text,
                error="",
                chapters=chapters,
            )
            ok_count += 1
            sources[source] = sources.get(source, 0) + 1
            total_tokens += int(round(len(full_text.split()) * 1.3))
            total_chapters += len(chapters)
        elif status == "no_captions":
            db.upsert_transcript(
                vid,
                source=source,
                status="no_captions",
                error=result["error"],
            )
            no_cap_count += 1
        else:
            db.upsert_transcript(
                vid,
                source=source,
                status="error",
                error=result["error"],
            )
            err_count += 1
            logger.warning("Transcript failed for %s: %s", vid, result["error"])

        if i % 10 == 0:
            logger.info(
                "Transcript progress (%d/%d): ok=%d no_captions=%d err=%d",
                i,
                len(videos),
                ok_count,
                no_cap_count,
                err_count,
            )
        if sleep_sec > 0:
            time.sleep(sleep_sec)

    logger.info(
        "Transcripts done for %s: ok=%d skipped=%d no_captions=%d err=%d est_tokens=%d chapters=%d",
        track_id,
        ok_count,
        skipped,
        no_cap_count,
        err_count,
        total_tokens,
        total_chapters,
    )
    return {
        "ok": ok_count,
        "skipped": skipped,
        "no_captions": no_cap_count,
        "errors": err_count,
        "sources": sources,
        "new_est_tokens": total_tokens,
        "new_chapters": total_chapters,
    }
