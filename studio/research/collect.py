"""Collect candidate videos from YouTube into the research JSON format.

Output (one file per run, also what the cloud task writes):

    {"run_date": "2026-12-08", "collected_at": "...", "source_counts": {...},
     "videos": [{"platform", "external_id", "url", "title", "creator_name", "creator_id",
                 "creator_followers", "published_at", "duration_seconds", "category",
                 "discovered_via", "snapshot": {"fetched_at", "source", "views", "likes",
                 "comments", "unavailable": {...}}}],
     "errors": [...]}
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from .youtube_api import ApiError, QuotaExhausted, YouTubeResearchClient, iso_duration_seconds

# Hindi and English queries for the channel's subjects. Editable in Settings later.
DEFAULT_QUERIES: list[str] = [
    "business case study hindi", "company success story hindi", "company failure story hindi",
    "indian business history", "startup failure india", "brand story hindi",
    "business scam explained hindi", "engineering marvel hindi", "infrastructure india explained",
    "बिजनेस केस स्टडी", "कंपनी की कहानी", "कैसे बनी यह कंपनी",
]
SHORTS_MAX_SECONDS = 180  # YouTube Shorts can be up to 3 minutes


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def normalize(item: dict[str, Any], discovered_via: str, channels: dict[str, dict[str, Any]],
              fetched_at: datetime) -> dict[str, Any]:
    sn, st, cd = item.get("snippet", {}), item.get("statistics", {}), item.get("contentDetails", {})
    ch = channels.get(sn.get("channelId", ""), {}).get("statistics", {})
    unavailable: dict[str, str] = {}
    for key in ("viewCount", "likeCount", "commentCount"):
        if key not in st:
            unavailable[key.removesuffix("Count") + "s"] = "not returned by API (hidden or disabled)"
    subs = None if ch.get("hiddenSubscriberCount") else _int(ch.get("subscriberCount"))
    if subs is None:
        unavailable["creator_followers"] = "hidden by channel or not returned"
    dur = iso_duration_seconds(cd.get("duration"))
    vid = item["id"]
    is_short = dur is not None and dur <= SHORTS_MAX_SECONDS
    return {
        "platform": "youtube_shorts" if is_short else "youtube",
        "external_id": vid,
        "url": f"https://www.youtube.com/shorts/{vid}" if is_short else f"https://www.youtube.com/watch?v={vid}",
        "title": sn.get("title", ""),
        "creator_name": sn.get("channelTitle"),
        "creator_id": sn.get("channelId"),
        "creator_followers": subs,
        "published_at": sn.get("publishedAt"),
        "duration_seconds": dur,
        "category": sn.get("categoryId"),
        "language": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"),
        "discovered_via": discovered_via,
        "snapshot": {
            "fetched_at": fetched_at.isoformat(), "source": "youtube_data_api",
            "views": _int(st.get("viewCount")), "likes": _int(st.get("likeCount")),
            "comments": _int(st.get("commentCount")), "unavailable": unavailable,
        },
    }


def collect(client: YouTubeResearchClient, run_date: date, *, queries: list[str] = DEFAULT_QUERIES,
            lookback_days: int = 14, per_query: int = 25, limit: int = 150) -> dict[str, Any]:
    now = client.clock()
    after = now - timedelta(days=lookback_days)
    found: dict[str, str] = {}
    errors: list[str] = []
    counts: dict[str, int] = {}
    stopped = None

    def note(via: str, ids: list[str]) -> None:
        for i in ids:
            found.setdefault(i, via)
        counts[via] = counts.get(via, 0) + len(ids)

    items_by_id: dict[str, dict[str, Any]] = {}
    try:
        popular = client.most_popular(region="IN")
        for it in popular:
            items_by_id[it["id"]] = it
        note("youtube_most_popular_IN", [it["id"] for it in popular])
    except ApiError as e:
        errors.append(f"mostPopular: {e}")
    try:
        for q in queries:
            for dur in ("short", None):
                try:
                    ids = client.search(q, published_after=after, duration=dur, max_results=per_query)
                    note(f"youtube_search:{'shorts' if dur else 'all'}", ids)
                except ApiError as e:
                    errors.append(f"search {q!r}: {e}")
            if len(found) >= limit:
                break
    except QuotaExhausted as e:
        stopped = f"quota: {e}"
        errors.append(stopped)

    try:
        missing = [i for i in found if i not in items_by_id]
        for it in client.videos(missing):
            items_by_id[it["id"]] = it
        chan_ids = [it["snippet"]["channelId"] for it in items_by_id.values() if "snippet" in it]
        channels = client.channels(chan_ids)
    except QuotaExhausted as e:
        errors.append(f"quota during stats: {e}")
        channels = {}
    fetched = client.clock()
    videos = [normalize(items_by_id[i], via, channels, fetched)
              for i, via in found.items() if i in items_by_id]
    return {"run_date": run_date.isoformat(), "collected_at": fetched.isoformat(),
            "source_counts": counts, "videos": videos, "errors": errors,
            "complete": stopped is None}


def resnapshot(client: YouTubeResearchClient, video_ids: list[str]) -> list[dict[str, Any]]:
    """Second stats pass for velocity: views/likes/comments only."""
    fetched = client.clock()
    out = []
    for it in client.videos(video_ids):
        st = it.get("statistics", {})
        out.append({"external_id": it["id"], "fetched_at": fetched.isoformat(),
                    "source": "youtube_data_api", "views": _int(st.get("viewCount")),
                    "likes": _int(st.get("likeCount")), "comments": _int(st.get("commentCount")),
                    "unavailable": {k: "not returned" for k in ("views", "likes", "comments")
                                    if f"{k[:-1]}Count" not in st}})
    return out
