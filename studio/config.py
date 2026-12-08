"""Settings, read from environment variables and .env. Nothing is hardcoded."""
from __future__ import annotations

from datetime import time
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Safety switches. Both default to off.
    publishing_enabled: bool = False
    allow_immediate_public: bool = False

    database_url: str = "sqlite:///data/studio.db"
    media_dir: Path = Path("media")
    backup_dir: Path = Path("backups")
    log_dir: Path = Path("logs")
    inbox_repo_dir: Path = Path("inbox")

    timezone: str = "Asia/Kolkata"
    desktop_start: time = time(10, 30)
    desktop_end: time = time(18, 0)
    last_upload_time: time = time(17, 30)
    publish_gap_minutes: int = Field(90, ge=60, le=120)
    publish_window_start: time = time(8, 0)
    publish_window_end: time = time(22, 0)
    daily_reels: int = Field(5, ge=0, le=20)
    long_form_enabled: bool = False

    usage_stop_percent: float = Field(80.0, gt=0, le=100)
    anthropic_monthly_budget_usd: float = Field(0.0, ge=0)

    anthropic_api_key: str = ""
    youtube_api_key: str = ""
    youtube_oauth_client_file: Path = Path("secrets/youtube_client.json")
    elevenlabs_api_key: str = ""
    voice_engine: str = "azure"  # azure (free tier, hi-IN-MadhurNeural) or piper (offline)
    azure_speech_key: str = ""
    azure_speech_region: str = ""
    azure_voice: str = "hi-IN-MadhurNeural"
    meta_app_id: str = ""
    meta_app_secret: str = ""
    instagram_user_id: str = ""
    pexels_api_key: str = ""

    dashboard_password: str = "change-me"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8765

    @field_validator("bind_host")
    @classmethod
    def _local_only_warning(cls, v: str) -> str:
        # Binding beyond localhost is allowed but must be a deliberate choice.
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
