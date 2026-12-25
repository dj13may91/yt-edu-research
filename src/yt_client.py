"""YouTube Data API v3 client with token rotation, quota tracking, and retries."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

API_BASE = "https://www.googleapis.com/youtube/v3"

TOKEN_ENV_ORDER = [
    "YOUTUBE_CH3_TOKEN",
    "YOUTUBE_ACCESS_TOKEN",
    "YOUTUBE_ACCESS_TOKEN2",
    "YOUTUBE_MOTIONPADHAI_TOKEN",
    "YOUTUBE_OWN_ACCESS_TOKEN",
]

QUOTA_COSTS = {
    "search": 100,
    "channels": 1,
    "playlistItems": 1,
    "videos": 1,
    "commentThreads": 1,
}


class YouTubeAPIError(RuntimeError):
    """Raised on non-recoverable YouTube Data API errors."""

    def __init__(self, status_code: int, message: str, reason: str = "") -> None:
        super().__init__(f"YouTube API HTTP {status_code} ({reason}): {message}")
        self.status_code = status_code
        self.reason = reason


class YouTubeClient:
    """Thin YouTube Data API v3 wrapper.

    Never logs or exposes secret token or API key values.
    """

    def __init__(
        self,
        timeout: int = 20,
        max_retries: int = 4,
        token_env_order: Optional[List[str]] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.quota_units = 0
        self.session = requests.Session()
        self._auth_candidates: List[Dict[str, str]] = []
        self._auth_index = 0

        env_vars = token_env_order or TOKEN_ENV_ORDER
        for var in env_vars:
            val = os.environ.get(var, "").strip()
            if val:
                self._auth_candidates.append({"kind": "bearer", "name": var, "value": val})

        api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
        if api_key:
            self._auth_candidates.append({"kind": "key", "name": "YOUTUBE_API_KEY", "value": api_key})

        if not self._auth_candidates:
            raise RuntimeError(
                "No YouTube credentials found in environment. "
                f"Checked Bearer vars {env_vars} and YOUTUBE_API_KEY."
            )

        self._select_working_credential()

    def _current_auth(self) -> Dict[str, str]:
        return self._auth_candidates[self._auth_index]

    def _select_working_credential(self) -> None:
        errors: List[str] = []
        for idx, cand in enumerate(self._auth_candidates):
            self._auth_index = idx
            try:
                self._raw_get("videos", {"part": "id", "id": "dQw4w9WgXcQ"}, count_quota=False)
                self.quota_units += 1
                logger.info("Authenticated YouTube API using %s (%s)", cand["name"], cand["kind"])
                return
            except YouTubeAPIError as exc:
                errors.append(f"{cand['name']}: HTTP {exc.status_code} {exc.reason}")
                if exc.status_code == 401 or exc.reason in {"authError", "invalidCredentials", "keyInvalid"}:
                    continue
                if exc.reason == "quotaExceeded":
                    continue
                # Any other error still means try next if available.
                continue
        raise RuntimeError("All YouTube API credentials failed: " + "; ".join(errors))

    def _rotate_credential(self) -> bool:
        if len(self._auth_candidates) <= 1:
            return False
        start = self._auth_index
        for offset in range(1, len(self._auth_candidates)):
            next_idx = (start + offset) % len(self._auth_candidates)
            self._auth_index = next_idx
            cand = self._current_auth()
            try:
                self._raw_get("videos", {"part": "id", "id": "dQw4w9WgXcQ"}, count_quota=False)
                self.quota_units += 1
                logger.info("Rotated YouTube API credential to %s", cand["name"])
                return True
            except YouTubeAPIError:
                continue
        self._auth_index = start
        return False

    def _extract_error(self, resp: requests.Response) -> tuple[str, str]:
        try:
            payload = resp.json()
            err = payload.get("error", {})
            msg = err.get("message", resp.text[:200])
            reasons = err.get("errors", [])
            reason = reasons[0].get("reason", "") if reasons else ""
            return str(msg), str(reason)
        except ValueError:
            return resp.text[:200], ""

    def _raw_get(
        self,
        endpoint: str,
        params: Dict[str, Any],
        count_quota: bool = True,
    ) -> Dict[str, Any]:
        url = f"{API_BASE}/{endpoint}"
        req_params = dict(params)
        headers: Dict[str, str] = {"Accept": "application/json"}
        auth = self._current_auth()
        if auth["kind"] == "bearer":
            headers["Authorization"] = f"Bearer {auth['value']}"
        else:
            req_params["key"] = auth["value"]

        resp = self.session.get(url, params=req_params, headers=headers, timeout=self.timeout)
        if count_quota:
            self.quota_units += QUOTA_COSTS.get(endpoint, 1)

        if resp.status_code >= 400:
            msg, reason = self._extract_error(resp)
            raise YouTubeAPIError(resp.status_code, msg, reason)
        return resp.json()

    def get(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a GET request with retries on 429/5xx and rotation on 401/quotaExceeded."""
        rotated_once = False
        backoff = 1.5
        for attempt in range(1, self.max_retries + 1):
            try:
                return self._raw_get(endpoint, params, count_quota=True)
            except YouTubeAPIError as exc:
                if (exc.status_code == 401 or exc.reason == "quotaExceeded") and not rotated_once:
                    rotated_once = True
                    if self._rotate_credential():
                        continue
                    raise
                if exc.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    sleep_s = backoff * attempt
                    logger.warning(
                        "YouTube API %s returned HTTP %s (%s); retrying in %.1fs",
                        endpoint,
                        exc.status_code,
                        exc.reason,
                        sleep_s,
                    )
                    time.sleep(sleep_s)
                    continue
                raise
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    sleep_s = backoff * attempt
                    logger.warning("Network error on %s: %s; retrying in %.1fs", endpoint, exc, sleep_s)
                    time.sleep(sleep_s)
                    continue
                raise
        raise RuntimeError(f"Failed calling YouTube endpoint {endpoint} after retries")

    def search_videos(
        self,
        query: str,
        max_results: int = 50,
        region_code: str = "IN",
        channel_id: Optional[str] = None,
        order: str = "relevance",
        relevance_language: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": min(max_results, 50),
            "order": order,
        }
        if region_code:
            params["regionCode"] = region_code
        if channel_id:
            params["channelId"] = channel_id
        if relevance_language:
            params["relevanceLanguage"] = relevance_language
        data = self.get("search", params)
        return data.get("items", [])

    def get_channels(self, channel_ids: List[str]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        unique_ids = list(dict.fromkeys([c for c in channel_ids if c]))
        for i in range(0, len(unique_ids), 50):
            batch = unique_ids[i : i + 50]
            data = self.get(
                "channels",
                {
                    "part": "snippet,statistics,contentDetails",
                    "id": ",".join(batch),
                    "maxResults": 50,
                },
            )
            items.extend(data.get("items", []))
        return items

    def resolve_channel_handle(self, handle: str) -> Optional[Dict[str, Any]]:
        clean = handle.strip()
        if clean.startswith("UC") and len(clean) >= 20:
            res = self.get_channels([clean])
            return res[0] if res else None
        if not clean.startswith("@"):
            clean = "@" + clean
        data = self.get(
            "channels",
            {
                "part": "snippet,statistics,contentDetails",
                "forHandle": clean,
                "maxResults": 1,
            },
        )
        items = data.get("items", [])
        return items[0] if items else None

    def get_playlist_items(self, playlist_id: str, max_items: int = 200) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token: Optional[str] = None
        while len(items) < max_items:
            params: Dict[str, Any] = {
                "part": "snippet,contentDetails",
                "playlistId": playlist_id,
                "maxResults": min(50, max_items - len(items)),
            }
            if page_token:
                params["pageToken"] = page_token
            data = self.get("playlistItems", params)
            batch = data.get("items", [])
            items.extend(batch)
            page_token = data.get("nextPageToken")
            if not page_token or not batch:
                break
        return items

    def get_videos(self, video_ids: List[str]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        unique_ids = list(dict.fromkeys([v for v in video_ids if v]))
        for i in range(0, len(unique_ids), 50):
            batch = unique_ids[i : i + 50]
            data = self.get(
                "videos",
                {
                    "part": "snippet,contentDetails,statistics",
                    "id": ",".join(batch),
                    "maxResults": 50,
                },
            )
            items.extend(data.get("items", []))
        return items

    def get_comment_threads(self, video_id: str, max_items: int = 150) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        page_token: Optional[str] = None
        while len(items) < max_items:
            params: Dict[str, Any] = {
                "part": "snippet",
                "videoId": video_id,
                "order": "relevance",
                "textFormat": "plainText",
                "maxResults": min(100, max_items - len(items)),
            }
            if page_token:
                params["pageToken"] = page_token
            data = self.get("commentThreads", params)
            batch = data.get("items", [])
            items.extend(batch)
            page_token = data.get("nextPageToken")
            if not page_token or not batch:
                break
        return items
