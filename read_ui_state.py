#!/usr/bin/env python3
"""Read user notes, channel overrides, and track settings saved from the Researcher UI."""

from __future__ import annotations

import argparse
import json
import subprocess
import urllib.request
from pathlib import Path
from typing import Any, Dict, List


def _decode_value(val: Dict[str, Any]) -> Any:
    if "stringValue" in val:
        return val["stringValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "booleanValue" in val:
        return bool(val["booleanValue"])
    if "arrayValue" in val:
        return [_decode_value(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: _decode_value(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def _decode_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    out = {"_id": doc.get("name", "").rsplit("/", 1)[-1]}
    for k, v in doc.get("fields", {}).items():
        out[k] = _decode_value(v)
    return out


def fetch_collection(project_id: str, db_id: str, collection: str, token: str) -> List[Dict[str, Any]]:
    url = (
        f"https://firestore.googleapis.com/v1/projects/{project_id}"
        f"/databases/{db_id}/documents/{collection}?pageSize=200"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Goog-User-Project": project_id,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [_decode_doc(d) for d in data.get("documents", [])]


def main() -> None:
    parser = argparse.ArgumentParser(description="Read Researcher UI state (notes, channels, settings)")
    parser.add_argument("--track", default=None, help="Filter by trackId (e.g. class_9_maths)")
    parser.add_argument(
        "--collection",
        default="all",
        choices=["all", "research_notes", "channel_overrides", "track_settings"],
        help="Collection to read",
    )
    args = parser.parse_args()

    cfg = json.loads(Path("firebase-applet-config.json").read_text(encoding="utf-8"))
    project_id = cfg["projectId"]
    db_id = cfg["firestoreDatabaseId"]

    token = subprocess.check_output(
        ["gcloud", "auth", "print-access-token", "--quiet"], text=True
    ).strip()

    cols = (
        ["research_notes", "channel_overrides", "track_settings"]
        if args.collection == "all"
        else [args.collection]
    )
    result: Dict[str, Any] = {}
    for c in cols:
        docs = fetch_collection(project_id, db_id, c, token)
        if args.track:
            docs = [d for d in docs if d.get("trackId") == args.track]
        result[c] = docs
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
