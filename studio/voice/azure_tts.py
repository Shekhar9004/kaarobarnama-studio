"""Hindi voiceover with Azure AI Speech neural voices (official API, licensed).

Free tier F0: 0.5 million neural characters per month, enough for 5 Reels a day
(about 700 characters each, roughly 105k a month). Key and region come from .env,
never from code. Default voice: hi-IN-MadhurNeural (male Hindi narrator).
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

from studio.hashing import sha256_file, sha256_text

DEFAULT_VOICE = "hi-IN-MadhurNeural"
OUTPUT_FORMAT = "audio-48khz-192kbitrate-mono-mp3"
FREE_CHARS_PER_MONTH = 500_000


def build_ssml(text: str, voice: str = DEFAULT_VOICE, rate: str = "-4%") -> str:
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="hi-IN">'
        f'<voice name="{voice}"><prosody rate="{rate}">{escape(text)}</prosody></voice></speak>'
    )


def http_post(url: str, body: bytes, headers: dict) -> bytes:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def synthesize(text: str, key: str, region: str, voice: str = DEFAULT_VOICE,
               post: Callable[[str, bytes, dict], bytes] = http_post) -> bytes:
    if not key or not region:
        raise RuntimeError("AZURE_SPEECH_KEY and AZURE_SPEECH_REGION must be set in .env")
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
        "User-Agent": "kaarobarnama-studio",
    }
    audio = post(url, build_ssml(text, voice).encode("utf-8"), headers)
    if not audio:
        raise RuntimeError("Azure returned empty audio")
    return audio


def make_voiceover(script: dict, out_dir: Path, key: str, region: str,
                   voice: str = DEFAULT_VOICE, post=http_post) -> dict:
    text = script["text_hi"].strip()
    slug = script["project_slug"]
    folder = out_dir / slug
    folder.mkdir(parents=True, exist_ok=True)
    mp3 = folder / "voiceover.mp3"
    mp3.write_bytes(synthesize(text, key, region, voice, post))
    rec = {
        "project_slug": slug, "engine": "azure-neural-tts", "voice": voice,
        "licence": "Microsoft Azure AI Speech prebuilt neural voice (commercial use permitted under Azure terms)",
        "characters": len(text), "text_sha256": sha256_text(text),
        "mp3_path": str(mp3), "mp3_sha256": sha256_file(mp3),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (folder / "voiceover.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec
