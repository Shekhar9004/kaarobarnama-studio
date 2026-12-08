"""Read-only YouTube Data API v3 client for research (API key, no OAuth).

Every call reserves quota first through a ledger, so a run stops before the
daily limit instead of failing halfway. Missing fields (hidden likes, hidden
subscriber counts) are reported as unavailable, never filled in.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Protocol

from ..quota import YOUTUBE_COSTS, YOUTUBE_LIMITS, next_reset, pacific_day

BASE = "https://www.googleapis.com/youtube/v3/"

Transport = Callable[[str, dict[str, Any]], dict[str, Any]]


class QuotaExhausted(RuntimeError):
    def __init__(self, msg: str, resume_at: datetime):
        super().__init__(msg)
        self.resume_at = resume_at


class ApiError(RuntimeError):
    def __init__(self, status: int, reason: str):
        super().__init__(f"YouTube API {status}: {reason}")
        self.status = status
        self.reason = reason

    @property
    def retryable(self) -> bool:
        return self.status >= 500 or self.status == 429


class QuotaLedger(Protocol):
    def reserve(self, method: str, now: datetime, calls: int = 1) -> None: ...


class FileQuotaLedger:
    """Quota ledger in a small JSON file, for runs without the database (cloud task)."""

    def __init__(self, path: Path, limits: dict[str, int] = YOUTUBE_LIMITS):
        self.path = path
        self.limits = limits

    def reserve(self, method: str, now: datetime, calls: int = 1) -> None:
        bucket, cost = YOUTUBE_COSTS[method]
        day = pacific_day(now).isoformat()
        data = json.loads(self.path.read_text()) if self.path.exists() else {}
        used = data.get(day, {}).get(bucket, 0)
        if used + cost * calls > self.limits[bucket]:
            raise QuotaExhausted(f"{bucket}: {used} of {self.limits[bucket]} used", next_reset(now))
        data = {day: {**data.get(day, {}), bucket: used + cost * calls}}  # keep today only
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data))


class DbQuotaLedger:
    def __init__(self, session):
        self.session = session

    def reserve(self, method: str, now: datetime, calls: int = 1) -> None:
        from ..jobs import Paused
        from ..quota import spend
        try:
            spend(self.session, method, now, calls=calls)
        except Paused as p:
            raise QuotaExhausted(p.reason, p.resume_at) from p


def urllib_transport(api_key: str, timeout: float = 30) -> Transport:
    def call(endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        q = urllib.parse.urlencode({**{k: v for k, v in params.items() if v is not None},
                                    "key": api_key})
        try:
            with urllib.request.urlopen(BASE + endpoint + "?" + q, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                reason = json.loads(e.read().decode())["error"]["errors"][0]["reason"]
            except Exception:
                reason = e.reason
            raise ApiError(e.code, str(reason)) from e
    return call


_DUR = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def iso_duration_seconds(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    m = _DUR.fullmatch(s)
    if not m:
        return None
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def _chunks(items: list[str], n: int) -> Iterable[list[str]]:
    for i in range(0, len(items), n):
        yield items[i:i + n]


@dataclass
class YouTubeResearchClient:
    transport: Transport
    ledger: QuotaLedger
    clock: Callable[[], datetime]

    def _get(self, method: str, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        self.ledger.reserve(method, self.clock())
        return self.transport(endpoint, params)

    def search(self, query: str, *, region: str = "IN", language: str = "hi",
               published_after: Optional[datetime] = None, duration: Optional[str] = None,
               max_results: int = 25) -> list[str]:
        data = self._get("search.list", "search", {
            "part": "id", "type": "video", "q": query, "regionCode": region,
            "relevanceLanguage": language, "order": "viewCount", "maxResults": max_results,
            "videoDuration": duration,  # "short" (<4 min), "medium", "long"
            "publishedAfter": published_after.strftime("%Y-%m-%dT%H:%M:%SZ") if published_after else None,
        })
        return [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]

    def most_popular(self, *, region: str = "IN", category_id: Optional[str] = None,
                     max_results: int = 50) -> list[dict[str, Any]]:
        data = self._get("videos.list", "videos", {
            "part": "snippet,statistics,contentDetails", "chart": "mostPopular",
            "regionCode": region, "videoCategoryId": category_id, "maxResults": max_results,
        })
        return data.get("items", [])

    def videos(self, ids: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for chunk in _chunks(list(dict.fromkeys(ids)), 50):
            data = self._get("videos.list", "videos", {
                "part": "snippet,statistics,contentDetails", "id": ",".join(chunk), "maxResults": 50})
            out.extend(data.get("items", []))
        return out

    def channels(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(list(dict.fromkeys(ids)), 50):
            data = self._get("channels.list", "channels", {
                "part": "statistics,snippet", "id": ",".join(chunk), "maxResults": 50})
            for it in data.get("items", []):
                out[it["id"]] = it
        return out
