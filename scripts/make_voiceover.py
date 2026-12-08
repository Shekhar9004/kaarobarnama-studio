"""Make a free Hindi voiceover for one approved Reel script.

    python scripts/make_voiceover.py inbox/2026-12-08/scripts/<slug>.json [--engine azure|piper]

azure: Azure AI Speech free tier, voice hi-IN-MadhurNeural (needs AZURE_SPEECH_KEY/REGION in .env).
piper: fully offline, no account (voice hi_IN-pratham-medium).
Writes media/voiceovers/<slug>/voiceover.mp3 and voiceover.json. Nothing is uploaded.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio.config import get_settings  # noqa: E402


def main() -> int:
    s = get_settings()
    p = argparse.ArgumentParser()
    p.add_argument("script", type=Path)
    p.add_argument("--engine", default=s.voice_engine, choices=["azure", "piper"])
    p.add_argument("--out", type=Path, default=Path("media/voiceovers"))
    a = p.parse_args()
    script = json.loads(a.script.read_text(encoding="utf-8"))
    if a.engine == "azure":
        from studio.voice import azure_tts
        rec = azure_tts.make_voiceover(script, a.out, s.azure_speech_key, s.azure_speech_region, s.azure_voice)
    else:
        from studio.voice import piper_local as pl
        voices = Path("data/voices")
        synth = pl.load_voice(pl.DEFAULT_VOICE, voices)
        rec = pl.make_voiceover(script, a.out, synth, pl.DEFAULT_VOICE, pl.voice_licence(pl.DEFAULT_VOICE, voices)).__dict__
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
