import json
import wave

from studio.voice.piper_local import make_voiceover


class FakeSynth:
    def __init__(self):
        self.texts = []

    def synthesize_wav(self, text, wav_file, syn_config=None, set_wav_format=True,
                       include_alignments=False):
        self.texts.append(text)
        wav_file.setframerate(22050)
        wav_file.setsampwidth(2)
        wav_file.setnchannels(1)
        wav_file.writeframes(b"\x01\x00" * 22050 * 2)


def test_make_voiceover_writes_audio_and_record(tmp_path):
    script = {"project_slug": "2026-12-08-x", "text_hi": " नमस्ते दुनिया। "}
    synth = FakeSynth()
    res = make_voiceover(script, tmp_path, synth, "hi_IN-test", "test licence")
    assert synth.texts == ["नमस्ते दुनिया।"]
    assert res.duration_seconds == 2.0
    rec = json.loads((tmp_path / "2026-12-08-x" / "voiceover.json").read_text(encoding="utf-8"))
    assert rec["wav_sha256"] == res.wav_sha256 and rec["licence"] == "test licence"
    with wave.open(res.wav_path) as w:
        assert w.getnframes() == 44100


def test_azure_voiceover_uses_key_header_and_escapes_text(tmp_path):
    from studio.voice import azure_tts
    seen = {}

    def post(url, body, headers):
        seen.update(url=url, body=body.decode(), headers=headers)
        return b"ID3fakeaudio"

    rec = azure_tts.make_voiceover({"project_slug": "s", "text_hi": "A & B <ok>"}, tmp_path,
                                   "k123", "centralindia", post=post)
    assert seen["url"] == "https://centralindia.tts.speech.microsoft.com/cognitiveservices/v1"
    assert seen["headers"]["Ocp-Apim-Subscription-Key"] == "k123"
    assert "A &amp; B &lt;ok&gt;" in seen["body"] and "hi-IN-MadhurNeural" in seen["body"]
    assert rec["characters"] == 10 and (tmp_path / "s" / "voiceover.mp3").read_bytes() == b"ID3fakeaudio"


def test_azure_refuses_without_key(tmp_path):
    import pytest
    from studio.voice import azure_tts
    with pytest.raises(RuntimeError):
        azure_tts.synthesize("x", "", "centralindia", post=lambda *a: b"x")
