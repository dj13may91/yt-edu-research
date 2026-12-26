"""Low-token verification helpers for flagged (`needs_review`) exam questions.

Verification priority:
1. 0-token SymPy symbolic math verification (when `sympy` is installed).
2. Optional single-key Gemini API free-tier check (`GEMINI_API_KEY`, default model
   `models/gemini-flash-lite-latest`), ONLY on individual `needs_review` snippets:
   - Never sends full PDFs or cropped images.
   - Caches responses by SHA-256 so repeated questions cost 0 calls.
   - Uses polite backoff on HTTP 429; never rotates across multiple accounts.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_GEMINI_MODEL = "models/gemini-flash-lite-latest"
DEFAULT_CACHE_PATH = Path("data/papers/ai_cache.json")


def sympy_verify_equation(lhs_expr: str, rhs_expected: str) -> dict[str, Any]:
    """Zero-token symbolic equivalence check using SymPy (gracefully reports unavailable)."""
    try:
        import sympy as sp  # type: ignore
    except ImportError:
        return {"status": "sympy_unavailable", "verified": None}

    try:
        lhs = sp.sympify(lhs_expr)
        rhs = sp.sympify(rhs_expected)
        diff = sp.simplify(lhs - rhs)
        ok = diff == 0
        return {"status": "verified_sympy" if ok else "mismatch_sympy", "verified": bool(ok), "diff": str(diff)}
    except Exception as exc:
        return {"status": f"sympy_error:{type(exc).__name__}", "verified": None}


def _cache_key(snippet: str, model: str) -> str:
    return hashlib.sha256(f"{model}::{snippet.strip()}".encode("utf-8")).hexdigest()[:16]


def load_ai_cache(path: Path = DEFAULT_CACHE_PATH) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_ai_cache(cache: dict[str, Any], path: Path = DEFAULT_CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def verify_snippet_with_gemini(
    snippet: str,
    model: str = DEFAULT_GEMINI_MODEL,
    cache_path: Path = DEFAULT_CACHE_PATH,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Classify/sanity-check a single short question snippet using GEMINI_API_KEY (cached)."""
    snippet = snippet.strip()
    if not snippet:
        return {"status": "skipped_empty"}

    cache = load_ai_cache(cache_path)
    ck = _cache_key(snippet, model)
    if ck in cache:
        return {**cache[ck], "cached": True}

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"status": "skipped_no_key"}

    prompt = (
        "Return compact JSON only with keys: "
        '{"valid_question": bool, "archetype": "mcq|assertion_reason|case_study|subjective", '
        '"needs_diagram": bool, "notes": "<=12 words"}. '
        f"Question snippet:\n{snippet[:600]}"
    )
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 96, "temperature": 0},
        }
    ).encode("utf-8")

    url = f"https://generativelanguage.googleapis.com/v1beta/{model}:generateContent"
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                raw_text = (
                    body.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                usage = body.get("usageMetadata", {})
                result = {
                    "status": "verified_ai_free",
                    "model": model,
                    "response": raw_text,
                    "total_tokens": usage.get("totalTokenCount"),
                    "cached": False,
                }
                cache[ck] = result
                save_ai_cache(cache, cache_path)
                return result
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries:
                time.sleep(2 ** (attempt + 1))
                continue
            return {"status": f"http_error:{exc.code}"}
        except Exception as exc:
            return {"status": f"error:{type(exc).__name__}"}

    return {"status": "http_error:429"}
