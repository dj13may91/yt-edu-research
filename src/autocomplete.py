"""Zero-quota YouTube autocomplete capture for chapter and track seed queries."""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests
import yaml

from src.db import utc_now

logger = logging.getLogger(__name__)

SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
DEFAULT_CHAPTERS_CONFIG = Path("config/chapters.yaml")
DEFAULT_TRACKS_CONFIG = Path("config/tracks.yaml")
DEFAULT_EXPORTS_ROOT = Path("data/exports")
DEFAULT_MODIFIERS: Tuple[str, ...] = (
    "",
    "one shot",
    "important questions",
    "ncert",
    "class notes",
)


def parse_suggest_payload(payload: Any) -> List[str]:
    """Extract cleaned, order-preserving unique suggestions from a Firefox-client suggest payload."""
    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return []

    if not isinstance(payload, (list, tuple)) or len(payload) < 2:
        return []

    raw_suggestions = payload[1]
    if not isinstance(raw_suggestions, (list, tuple)):
        return []

    cleaned: List[str] = []
    seen: set[str] = set()
    for item in raw_suggestions:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split()).strip()
        if text and text not in seen:
            seen.add(text)
            cleaned.append(text)
    return cleaned


def fetch_suggestions(
    session: requests.Session,
    query: str,
    *,
    hl: str = "en",
    gl: str = "IN",
    timeout: float = 10.0,
) -> List[str]:
    """Fetch autocomplete suggestions for a single query from YouTube's public suggest endpoint."""
    resp = session.get(
        SUGGEST_URL,
        params={
            "client": "firefox",
            "ds": "yt",
            "hl": hl,
            "gl": gl,
            "q": query,
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    try:
        payload: Any = resp.json()
    except ValueError:
        payload = resp.text
    return parse_suggest_payload(payload)


def _load_yaml_dict(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def expand_seed_queries(
    seed_queries: Sequence[str],
    modifiers: Sequence[str] = DEFAULT_MODIFIERS,
) -> List[str]:
    """Expand base seed queries with Hinglish/exam modifier suffixes without redundant duplication."""
    expanded: List[str] = []
    seen_lower: set[str] = set()

    for raw_seed in seed_queries:
        base = " ".join(str(raw_seed).split()).strip()
        if not base:
            continue
        base_lower = base.lower()
        for raw_mod in modifiers:
            mod = " ".join(str(raw_mod).split()).strip()
            if not mod:
                candidate = base
            else:
                if mod.lower() in base_lower:
                    continue
                candidate = f"{base} {mod}"
            cand_lower = candidate.lower()
            if cand_lower not in seen_lower:
                seen_lower.add(cand_lower)
                expanded.append(candidate)

    return expanded


def load_track_seed_chapters(
    track_id: str,
    *,
    chapters_config: Optional[Dict[str, Any]] = None,
    tracks_config: Optional[Dict[str, Any]] = None,
    chapters_config_path: Path = DEFAULT_CHAPTERS_CONFIG,
    tracks_config_path: Path = DEFAULT_TRACKS_CONFIG,
    limit_chapters: Optional[int] = None,
) -> List[Tuple[str, List[str]]]:
    """Load (chapter_slug, seed_queries) pairs from chapters.yaml, falling back to tracks.yaml."""
    if limit_chapters is not None and limit_chapters < 0:
        raise ValueError("limit_chapters must be non-negative")

    ch_cfg = chapters_config if chapters_config is not None else _load_yaml_dict(chapters_config_path)
    track_chapters = ((ch_cfg.get("tracks") or {}).get(track_id) or {}).get("chapters") or []

    chapter_seeds: List[Tuple[str, List[str]]] = []
    if track_chapters:
        for ch in track_chapters:
            slug = str(ch["slug"])
            queries = [str(q).strip() for q in (ch.get("queries") or []) if str(q).strip()]
            chapter_seeds.append((slug, queries))
    else:
        tr_cfg = tracks_config if tracks_config is not None else _load_yaml_dict(tracks_config_path)
        track_entry = (tr_cfg.get("tracks") or {}).get(track_id)
        if not track_entry:
            raise ValueError(f"Track '{track_id}' not found in chapters or tracks config")
        queries = [str(q).strip() for q in (track_entry.get("queries") or []) if str(q).strip()]
        chapter_seeds.append(("general", queries))

    if limit_chapters is not None:
        chapter_seeds = chapter_seeds[:limit_chapters]
    return chapter_seeds


def capture_track_autocomplete(
    track_id: str,
    *,
    chapters_config: Optional[Dict[str, Any]] = None,
    tracks_config: Optional[Dict[str, Any]] = None,
    chapters_config_path: Path = DEFAULT_CHAPTERS_CONFIG,
    tracks_config_path: Path = DEFAULT_TRACKS_CONFIG,
    exports_root: str | Path = DEFAULT_EXPORTS_ROOT,
    modifiers: Sequence[str] = DEFAULT_MODIFIERS,
    sleep_sec: float = 0.25,
    limit_chapters: Optional[int] = None,
    dry_run: bool = False,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Capture YouTube autocomplete suggestions per chapter and export diffable JSON."""
    chapter_seeds = load_track_seed_chapters(
        track_id,
        chapters_config=chapters_config,
        tracks_config=tracks_config,
        chapters_config_path=chapters_config_path,
        tracks_config_path=tracks_config_path,
        limit_chapters=limit_chapters,
    )

    planned: List[Tuple[str, List[str]]] = [
        (slug, expand_seed_queries(seeds, modifiers=modifiers))
        for slug, seeds in chapter_seeds
    ]
    seed_count = sum(len(queries) for _, queries in planned)
    out_path = Path(exports_root) / track_id / "autocomplete.json"

    if dry_run:
        return {
            "track_id": track_id,
            "dry_run": True,
            "output_path": str(out_path),
            "chapters_count": len(planned),
            "seed_count": seed_count,
            "planned_queries": {slug: queries for slug, queries in planned},
        }

    own_session = session is None
    sess = session if session is not None else requests.Session()
    chapters_out: Dict[str, List[str]] = {}
    errors = 0
    query_idx = 0

    try:
        for slug, queries in planned:
            collected: set[str] = set()
            for q in queries:
                if query_idx > 0 and sleep_sec > 0:
                    time.sleep(sleep_sec)
                query_idx += 1
                try:
                    suggestions = fetch_suggestions(sess, q)
                    collected.update(suggestions)
                except Exception as exc:
                    errors += 1
                    logger.warning(
                        "Autocomplete fetch failed for track=%s chapter=%s query=%r: %s",
                        track_id,
                        slug,
                        q,
                        exc,
                    )
            chapters_out[slug] = sorted(collected)
    finally:
        if own_session:
            sess.close()

    fetched_at = utc_now()
    export_doc = {
        "track_id": track_id,
        "fetched_at": fetched_at,
        "seed_count": seed_count,
        "chapters": chapters_out,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(export_doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    logger.info(
        "Wrote autocomplete export %s (%d chapters, %d seed queries, %d errors)",
        out_path,
        len(chapters_out),
        seed_count,
        errors,
    )
    return {
        **export_doc,
        "errors": errors,
        "output_path": str(out_path),
    }


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Zero-quota YouTube autocomplete capture for chapter/track seeds"
    )
    parser.add_argument("--track", required=True, help="Track ID (e.g. class_9_maths)")
    parser.add_argument(
        "--chapters-config",
        default=str(DEFAULT_CHAPTERS_CONFIG),
        help="Path to chapters.yaml",
    )
    parser.add_argument(
        "--tracks-config",
        default=str(DEFAULT_TRACKS_CONFIG),
        help="Path to tracks.yaml fallback config",
    )
    parser.add_argument(
        "--exports-root",
        default=str(DEFAULT_EXPORTS_ROOT),
        help="Exports root directory (writes <exports-root>/<track>/autocomplete.json)",
    )
    parser.add_argument(
        "--modifiers",
        default=None,
        help="Optional comma-separated modifier suffixes (e.g. ',one shot,ncert')",
    )
    parser.add_argument(
        "--sleep-sec",
        type=float,
        default=0.25,
        help="Seconds to sleep between suggest requests (default: 0.25)",
    )
    parser.add_argument(
        "--limit-chapters",
        type=int,
        default=None,
        help="Limit capture to first N chapters",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned chapter queries without making HTTP calls or writing files",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    repo_root = Path(__file__).resolve().parent.parent

    def _resolve(p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else repo_root / path

    modifiers: Sequence[str] = DEFAULT_MODIFIERS
    if args.modifiers is not None:
        modifiers = [m.strip() for m in args.modifiers.split(",")]

    result = capture_track_autocomplete(
        args.track,
        chapters_config_path=_resolve(args.chapters_config),
        tracks_config_path=_resolve(args.tracks_config),
        exports_root=_resolve(args.exports_root),
        modifiers=modifiers,
        sleep_sec=args.sleep_sec,
        limit_chapters=args.limit_chapters,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
