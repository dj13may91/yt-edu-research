"""Tier-A past/sample question paper link discoverer and polite PDF fetcher.

Strictly obeys config/paper_sources.yaml policy:
- Never downloads or extracts cropped images from source PDFs.
- Raw PDF binaries are written only under gitignored data/papers/raw/.
- Only lightweight, diffable metadata is saved to data/papers/manifest.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

DEFAULT_CONFIG = Path("config/paper_sources.yaml")
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; yt-edu-research/1.0)"

SUBJECT_PATTERNS: list[tuple[str, str]] = [
    ("mathematics", r"(?:math|maths|mathematics|ganita)"),
    ("social_science", r"(?:social\s*science|\bsst\b|history|geography|civics|economics|\bss[-_])"),
    ("home_science", r"home[\s_-]*science"),
    ("science", r"(?:science|physics|chemistry|biology|\bsci\b)"),
    ("english", r"(?:english|\beng\b|engcomm)"),
    ("hindi", r"(?:hindi|\bhin\b)"),
    ("sanskrit", r"(?:sanskrit|\bskt\b|sans)"),
    ("computer_it", r"(?:information\s*technology|\b402\b|computer|artificial\s*intell|\b417\b|data\s*science|\b419\b)"),
    ("french", r"french"),
    ("german", r"german"),
]

HIGH_PRIORITY_YEARS = {"2021-22", "2022-23", "2023-24", "2024-25", "2025-26", "2026-27"}


class PDFLinkExtractor(HTMLParser):
    """Extract (href, anchor_text) pairs for .pdf links using stdlib HTMLParser."""

    def __init__(self) -> None:
        super().__init__()
        self._current_href: str | None = None
        self._text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = attr_map.get("href")
            if href and re.search(r"\.pdf(?:\?|$)", href, re.I):
                self._current_href = href.strip()
                self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current_href is not None:
            label = re.sub(r"\s+", " ", "".join(self._text_parts)).strip()
            self.links.append((self._current_href, label))
            self._current_href = None
            self._text_parts = []


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if yaml is None:
        raise RuntimeError("PyYAML is required to load config/paper_sources.yaml; install with `pip install pyyaml`.")
    return yaml.safe_load(raw)


def _ssl_context(insecure: bool = False) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if insecure:
        # Opt-in only for legacy .nic.in / .gov.in hosts missing intermediate CA chains.
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def fetch_url_bytes(url: str, timeout: int = 20, insecure_ssl: bool = False) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(insecure=insecure_ssl)) as resp:
        ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        return resp.read(), ctype


def infer_class(url: str, label: str, source_classes: list[int]) -> int | None:
    """Infer grade (7-10) from URL path or link label."""
    combined = f"{url} {label}"
    # Explicit /X/ or /XII/ in CBSE paths
    if re.search(r"/XII(?:/|_|\b)", combined):
        return 12
    if re.search(r"/XI(?:/|_|\b)", combined):
        return 11
    if re.search(r"/(?:10|X)(?:/|_|\b)|class[\s_-]*(?:10|x)\b|std[\s_-]*x\b", combined, re.I):
        return 10
    if re.search(r"/(?:9|IX)(?:/|_|\b)|class[\s_-]*(?:9|ix)\b|std[\s_-]*ix\b", combined, re.I):
        return 9
    if re.search(r"/(?:8|VIII)(?:/|_|\b)|class[\s_-]*(?:8|viii)\b|std[\s_-]*viii\b", combined, re.I):
        return 8
    if re.search(r"/(?:7|VII)(?:/|_|\b)|class[\s_-]*(?:7|vii)\b|std[\s_-]*vii\b", combined, re.I):
        return 7
    match = re.search(r"/([3-6])(?:/|_)", url)
    if match:
        return int(match.group(1))
    if len(source_classes) == 1:
        return source_classes[0]
    return None


def infer_subject(url: str, label: str) -> str:
    combined = f"{urllib.parse.unquote(url)} {label}"
    for slug, pattern in SUBJECT_PATTERNS:
        if re.search(pattern, combined, re.I):
            return slug
    return "unknown"


def infer_academic_year(url: str, label: str, default_year: str) -> str:
    combined = f"{url} {label}"
    m = re.search(r"(20\d{2})[_-](2\d)", combined)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m2 = re.search(r"/(20\d{2})/", combined)
    if m2:
        y = int(m2.group(1))
        return f"{y - 1}-{str(y)[-2:]}"
    return default_year


def infer_language(url: str, label: str) -> str:
    combined = f"{urllib.parse.unquote(url)} {label}"
    if re.search(r"(?:[-_]hi(?![a-z])|\(hindi\)|\bhindi\b|उत्तरमाला|[\u0900-\u097F]{2,})", combined, re.I):
        return "hi"
    return "en"


def infer_variant(url: str, label: str) -> str:
    combined = f"{urllib.parse.unquote(url)} {label}".lower()
    parts: list[str] = []
    if re.search(r"basic", combined):
        parts.append("basic")
    elif re.search(r"standard|\bstd\b", combined):
        parts.append("standard")
    if re.search(r"vic(?![a-z])", combined):
        parts.append("vic")
    if infer_language(url, label) == "hi":
        parts.append("hi")
    return "_".join(parts)


def infer_exam_type(url: str, label: str, default_type: str) -> str:
    combined = f"{urllib.parse.unquote(url)} {label}"
    if re.search(r"(?:[-_]ms(?![a-z])|marking[\s_-]*scheme|\bms\b)", combined, re.I):
        return "marking_scheme"
    if re.search(r"(?:\banswers?\b|answer[\s_-]*key|उत्तरमाला)", combined, re.I):
        return "answer_key"
    if default_type == "exemplar":
        return "exemplar"
    if re.search(r"(?:-pq\b|additional.*practice)", combined, re.I):
        return "apq"
    if re.search(r"sahodaya|pre[\s_-]*board", combined, re.I):
        return "pre_board"
    if re.search(r"half[\s_-]*yearly|mid[\s_-]*term", combined, re.I):
        return "half_yearly"
    if re.search(r"\bpt[\s_-]*1\b|quarterly|pa[\s_-]*1", combined, re.I):
        return "quarterly_pt1"
    if re.search(r"sqp|sample[\s_-]*question", combined, re.I):
        return "sqp"
    return default_type


def infer_priority(academic_year: str, default_priority: str) -> str:
    if academic_year in HIGH_PRIORITY_YEARS:
        return "high"
    if re.match(r"^20(1[6-9]|20)-", academic_year):
        return "low"
    return default_priority


def discover_source_entries(
    source: dict[str, Any],
    html: str,
    target_classes: set[int],
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Parse HTML of a source index page into normalized manifest records."""
    parser = PDFLinkExtractor()
    parser.feed(html)
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    index_url = source["index_url"]
    source_classes = list(source.get("classes", []))

    for href, label in parser.links:
        abs_url = urllib.parse.urljoin(index_url, href)
        if abs_url in seen:
            continue
        seen.add(abs_url)

        grade = infer_class(abs_url, label, source_classes)
        if grade is None or grade not in target_classes:
            continue

        year = infer_academic_year(abs_url, label, str(source.get("academic_year", "unknown")))
        entry_id = hashlib.sha256(abs_url.encode("utf-8")).hexdigest()[:12]
        entries.append(
            {
                "id": f"{source['id']}_{entry_id}",
                "source_id": source["id"],
                "source_name": source["name"],
                "source_tier": source.get("tier", "official"),
                "class": grade,
                "subject": infer_subject(abs_url, label),
                "academic_year": year,
                "exam_type": infer_exam_type(abs_url, label, str(source.get("exam_type", "unknown"))),
                "language": infer_language(abs_url, label),
                "variant": infer_variant(abs_url, label),
                "priority": infer_priority(year, str(source.get("priority", "high"))),
                "index_url": index_url,
                "download_url": abs_url,
                "label": label or Path(urllib.parse.urlparse(abs_url).path).name,
                "diagram_mode": "redraw_spec_only",
                "status": "discovered",
                "local_path": None,
                "sha256": None,
                "fetched_at": None,
            }
        )
        if limit is not None and len(entries) >= limit:
            break

    return entries


def download_entry_pdf(entry: dict[str, Any], raw_dir: Path, timeout: int = 30) -> dict[str, Any]:
    """Download one PDF to gitignored raw_dir, verifying content-type and computing sha256."""
    data, ctype = fetch_url_bytes(entry["download_url"], timeout=timeout)
    if "pdf" not in ctype and not data.startswith(b"%PDF"):
        entry["status"] = f"skipped_non_pdf:{ctype or 'unknown'}"
        return entry

    digest = hashlib.sha256(data).hexdigest()
    target_dir = raw_dir / entry["source_id"] / f"class_{entry['class']}"
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{digest[:12]}.pdf"
    if not out_path.exists():
        out_path.write_bytes(data)

    entry["local_path"] = str(out_path)
    entry["sha256"] = digest
    entry["bytes"] = len(data)
    entry["status"] = "downloaded"
    entry["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return entry


def load_manifest(path: Path) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "schema_version": 1,
        "policy": {
            "allow_cropped_images": False,
            "diagram_mode": "redraw_spec_only",
        },
        "updated_at": None,
        "entries": [],
    }


def pair_marking_schemes(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pair each SQP entry with its matching official Marking Scheme PDF by metadata + variant key."""
    ms_index: dict[tuple[str, int, str, str, str], dict[str, Any]] = {}
    for e in entries:
        e.pop("paired_ms_id", None)
        e.pop("paired_ms_url", None)
        class_val = e.get("class")
        if e.get("exam_type") == "marking_scheme" and class_val is not None:
            variant = str(e.get("variant") if e.get("variant") is not None else infer_variant(str(e.get("download_url") or ""), str(e.get("label") or "")))
            key = (e["source_id"], int(class_val), e["subject"], e["academic_year"], variant)
            ms_index[key] = e
    for e in entries:
        class_val = e.get("class")
        if e.get("exam_type") == "sqp" and class_val is not None:
            variant = str(e.get("variant") if e.get("variant") is not None else infer_variant(str(e.get("download_url") or ""), str(e.get("label") or "")))
            key = (e["source_id"], int(class_val), e["subject"], e["academic_year"], variant)
            match = ms_index.get(key)
            if match:
                e["paired_ms_id"] = match["id"]
                e["paired_ms_url"] = match["download_url"]
    return entries


_IMMUTABLE_FILE_FIELDS = ("status", "local_path", "sha256", "bytes", "fetched_at", "drive_file_id", "drive_folder_id")


def merge_manifest(existing: dict[str, Any], new_entries: list[dict[str, Any]]) -> dict[str, Any]:
    by_url = {e["download_url"]: e for e in existing.get("entries", [])}
    for entry in new_entries:
        prev = by_url.get(entry["download_url"])
        if prev and prev.get("status") == "downloaded":
            merged_entry = dict(entry)
            for field in _IMMUTABLE_FILE_FIELDS:
                if field in prev:
                    merged_entry[field] = prev[field]
            by_url[entry["download_url"]] = merged_entry
        else:
            by_url[entry["download_url"]] = entry
    merged = sorted(
        by_url.values(),
        key=lambda e: (e["priority"] != "high", e.get("class") or 0, e["academic_year"], e["subject"], e["id"]),
    )
    pair_marking_schemes(merged)
    existing["updated_at"] = datetime.now(timezone.utc).isoformat()
    existing["entries"] = merged
    return existing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Discover and politely fetch Tier-A CBSE/NCERT PDF papers.")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--source", action="append", help="Limit to specific source id(s).")
    ap.add_argument("--class", dest="target_class", type=int, action="append", help="Filter class(es) 7-10.")
    ap.add_argument("--limit", type=int, default=None, help="Max PDFs discovered per source.")
    ap.add_argument("--download", action="store_true", help="Actually download PDFs to gitignored raw dir.")
    ap.add_argument("--insecure-ssl", action="store_true", help="Disable TLS verification for legacy .nic.in/.gov.in hosts.")
    ap.add_argument("--dry-run", action="store_true", help="Print summary without writing manifest.")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    policy = cfg.get("policy", {})
    raw_dir = Path(policy.get("raw_download_dir", "data/papers/raw"))
    manifest_path = Path(policy.get("manifest_path", "data/papers/manifest.json"))
    delay_sec = float(policy.get("request_delay_sec", 1.0))
    target_classes = set(args.target_class or policy.get("target_classes", [7, 8, 9, 10]))
    source_filter = set(args.source or [])

    discovered: list[dict[str, Any]] = []
    for src in cfg.get("sources", []):
        if source_filter and src["id"] not in source_filter:
            continue
        print(f"[discover] {src['id']} -> {src['index_url']}")
        try:
            body, _ = fetch_url_bytes(src["index_url"], insecure_ssl=args.insecure_ssl)
            html = body.decode("utf-8", errors="ignore")
            entries = discover_source_entries(src, html, target_classes=target_classes, limit=args.limit)
            print(f"  found {len(entries)} PDF links for classes {sorted(target_classes)}")
            discovered.extend(entries)
        except Exception as exc:
            print(f"  ERROR: {type(exc).__name__}: {exc}")
        time.sleep(delay_sec)

    if args.download:
        for i, entry in enumerate(discovered, 1):
            print(f"[download {i}/{len(discovered)}] {entry['class']} | {entry['subject']} | {entry['label'][:60]}")
            try:
                download_entry_pdf(entry, raw_dir=raw_dir)
                print(f"  -> {entry['status']} ({entry.get('bytes', 0)} bytes)")
            except Exception as exc:
                entry["status"] = f"error:{type(exc).__name__}"
                print(f"  ERROR: {exc}")
            time.sleep(delay_sec)

    if args.dry_run:
        print(f"[dry-run] total discovered: {len(discovered)} (manifest not modified)")
        return 0

    manifest = load_manifest(manifest_path)
    manifest = merge_manifest(manifest, discovered)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[saved] {manifest_path} ({len(manifest['entries'])} total entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
