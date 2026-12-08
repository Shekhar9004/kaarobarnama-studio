"""YouTube client interface, a recording fake, and a guarded real client.

The real client refuses to exist while publishing is disabled or tests are
running. Real upload calls are implemented in Phase 7.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Protocol


class PublishingDisabled(RuntimeError):
    pass


@dataclass(frozen=True)
class ChannelVideo:
    video_id: str
    title: str
    privacy: str
    publish_at: Optional[datetime]
    published_at: Optional[datetime]


@dataclass(frozen=True)
class UploadRequest:
    file: Path
    title: str
    description: str
    tags: list[str]
    category_id: str
    language: str
    privacy: str
    publish_at: Optional[datetime]
    contains_synthetic_media: bool
    thumbnail: Optional[Path]


@dataclass(frozen=True)
class UploadResult:
    video_id: str
    privacy: str
    publish_at: Optional[datetime]


class YouTubeClient(Protocol):
    def list_channel_videos(self, max_results: int = 50) -> list[ChannelVideo]: ...
    def upload(self, req: UploadRequest) -> UploadResult: ...
    def set_thumbnail(self, video_id: str, path: Path) -> None: ...


@dataclass
class FakeYouTubeClient:
    """Records every call. Used in development and in every test."""
    channel: list[ChannelVideo] = field(default_factory=list)
    calls: list[tuple[str, Any]] = field(default_factory=list)
    fail_next_upload: Optional[Exception] = None

    def list_channel_videos(self, max_results: int = 50) -> list[ChannelVideo]:
        self.calls.append(("list_channel_videos", max_results))
        return list(self.channel)[:max_results]

    def upload(self, req: UploadRequest) -> UploadResult:
        self.calls.append(("upload", req))
        if self.fail_next_upload:
            err, self.fail_next_upload = self.fail_next_upload, None
            raise err
        vid = f"fake{len(self.channel) + 1:04d}"
        self.channel.append(ChannelVideo(vid, req.title, req.privacy, req.publish_at, None))
        return UploadResult(vid, req.privacy, req.publish_at)

    def set_thumbnail(self, video_id: str, path: Path) -> None:
        self.calls.append(("set_thumbnail", (video_id, path)))


def running_under_tests() -> bool:
    return "pytest" in sys.modules or bool(os.environ.get("STUDIO_TESTING"))


class RealYouTubeClient:
    """Calls the YouTube Data API with your channel's OAuth token (Phase 7)."""

    def __init__(self, publishing_enabled: bool, oauth_client_file: Path):
        if running_under_tests():
            raise PublishingDisabled("real YouTube client is never created during tests")
        if not publishing_enabled:
            raise PublishingDisabled("PUBLISHING_ENABLED is false")
        self.oauth_client_file = oauth_client_file

    def list_channel_videos(self, max_results: int = 50) -> list[ChannelVideo]:
        raise NotImplementedError("implemented in Phase 7")

    def upload(self, req: UploadRequest) -> UploadResult:
        raise NotImplementedError("implemented in Phase 7")

    def set_thumbnail(self, video_id: str, path: Path) -> None:
        raise NotImplementedError("implemented in Phase 7")
