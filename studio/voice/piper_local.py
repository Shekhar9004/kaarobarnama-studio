"""Free, offline Hindi voiceover with Piper (MIT licensed engine, runs on the desktop).

No paid credits and no cloud calls at synthesis time. The voice model is downloaded once
from the official rhasspy/piper-voices repository; its licence is recorded with every file.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import wave
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from studio.hashing import sha256_file, sha256_text

DEFAULT_VOICE = "hi_IN-pratham-medium"
# Slightly slower than default so Hindi narration doesn't feel rushed.
DEFAULT_LENGTH_SCALE = 1.08
DEFAULT_SENTENCE_SILENCE = 0.25


class _Synth(Protocol):
    def synthesize_wav(self, text, wav_file, syn_config=None, set_wav_format=True,
                       include_alignments=False): ...


@dataclass
class VoiceoverResult:
    project_slug: str
    voice: str
    engine: str
    licence: str
    text_sha256: str
    wav_path: str
    wav_sha256: str
    mp3_path: str | None
    mp3_sha256: str | None
    duration_seconds: float
    created_at: str


def load_voice(voice: str, voices_dir: Path):
    """Load a Piper voice, downloading it once into voices_dir."""
    from piper_tts import PiperVoice
    from piper_tts.download_voices import download_voice

    voices_dir.mkdir(parents=True, exist_ok=True)
    model = voices_dir / f"{voice}.onnx"
    if not model.exists():
        download_voice(voice, voices_dir)
    return PiperVoice.load(model)


def voice_licence(voice: str, voices_dir: Path) -> str:
    cfg = voices_dir / f"{voice}.onnx.json"
    if cfg.exists():
        data = json.loads(cfg.read_text(encoding="utf-8"))
        ds = data.get("dataset") or ""
        lic = (data.get("license") or data.get("licence") or "see MODEL_CARD")
        return f"piper voice {voice}; dataset {ds}; licence {lic}"
    return f"piper voice {voice}; licence see rhasspy/piper-voices MODEL_CARD"


def synthesize(synth: _Synth, text: str, out_wav: Path,
               length_scale: float = DEFAULT_LENGTH_SCALE,
               sentence_silence: float = DEFAULT_SENTENCE_SILENCE) -> float:
    try:
        from piper_tts import SynthesisConfig
        cfg = SynthesisConfig(length_scale=length_scale, sentence_silence=sentence_silence)
    except ImportError:  # tests use a fake synthesiser
        cfg = None
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        synth.synthesize_wav(text, wf, syn_config=cfg)
    with wave.open(str(out_wav), "rb") as rf:
        frames, rate = rf.getnframes(), rf.getframerate()
    if frames == 0:
        raise RuntimeError("Piper produced empty audio")
    return round(frames / float(rate), 2)


def to_mp3(wav: Path) -> Path | None:
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    mp3 = wav.with_suffix(".mp3")
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(wav),
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", "44100",
                    "-b:a", "192k", str(mp3)], check=True)
    return mp3


def make_voiceover(script: dict, out_dir: Path, synth: _Synth, voice: str,
                   licence: str) -> VoiceoverResult:
    text = script["text_hi"].strip()
    slug = script["project_slug"]
    wav = out_dir / slug / "voiceover.wav"
    duration = synthesize(synth, text, wav)
    mp3 = to_mp3(wav)
    res = VoiceoverResult(
        project_slug=slug, voice=voice, engine="piper (offline, free)", licence=licence,
        text_sha256=sha256_text(text), wav_path=str(wav), wav_sha256=sha256_file(wav),
        mp3_path=str(mp3) if mp3 else None, mp3_sha256=sha256_file(mp3) if mp3 else None,
        duration_seconds=duration, created_at=datetime.now(timezone.utc).isoformat(),
    )
    (out_dir / slug / "voiceover.json").write_text(
        json.dumps(asdict(res), ensure_ascii=False, indent=2), encoding="utf-8")
    return res
