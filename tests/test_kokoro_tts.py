"""Local voice configuration and subprocess isolation; never loads real weights."""
import asyncio
import base64
import io
import json
import sys
import wave
from pathlib import Path
import pytest
import kokoro_tts as voice


def fake_config(tmp_path, monkeypatch, behavior="reply"):
    monkeypatch.setattr(voice, "ROOT", tmp_path)
    model, voices = tmp_path / "model", tmp_path / "voices"
    model.touch()
    voices.touch()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\0\0" * 2400)
    encoded = base64.b64encode(buffer.getvalue()).decode()
    code = f"""import os, sys, json, time
print('READY', flush=True)
for line in sys.stdin:
    if {behavior!r} == 'wait':
        time.sleep(10)
    if {behavior!r} == 'bad':
        print('invalid json', flush=True)
        continue
    request = json.loads(line)
    assert not os.getenv('FISH_API_KEY'), 'key leaked to local worker'
    assert request['text']
    print(json.dumps({{'audio': {encoded!r}}}), flush=True)
"""
    (tmp_path / "kokoro_worker.py").write_text(code, encoding="utf-8")
    return voice.KokoroConfig(Path(sys.executable), model, voices)


def test_config_rejects_invalid_voice_and_nonfinite_speed(monkeypatch):
    monkeypatch.setenv("JARVIS_KOKORO_VOICE", "bad\nvoice")
    monkeypatch.setenv("JARVIS_KOKORO_SPEED", "nan")
    config = voice.KokoroConfig.from_env()
    assert config.voice == 'bm_george' and config.speed == 1.0
    assert not config.ready


def test_backend_choice_honors_local_preference_over_cloud(monkeypatch):
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setenv("JARVIS_TTS_BACKEND", "kokoro")
    assert voice.select_backend("fish-key", True, True) == "kokoro"
    monkeypatch.setenv("JARVIS_TTS_BACKEND", "auto")
    assert voice.select_backend("fish-key", True, True) == "fish"
    assert voice.select_backend("", True, True) == "kokoro"
    monkeypatch.setattr(voice, "available", lambda: False)
    assert voice.select_backend("", True, True) == "windows"
    monkeypatch.setenv("JARVIS_TTS_BACKEND", "kokoro")
    assert voice.select_backend("fish-key", True, True) == ""
    monkeypatch.setenv("JARVIS_TTS_BACKEND", "off")
    assert voice.select_backend("fish-key", True, True) == ""


@pytest.mark.asyncio
async def test_worker_reuses_model_and_never_receives_cloud_keys(tmp_path, monkeypatch):
    config = fake_config(tmp_path, monkeypatch)
    monkeypatch.setenv('FISH_API_KEY', 'secret-test-key')
    speaker = voice.KokoroSpeech(config)
    try:
        assert await speaker.start()
        process = speaker._proc
        a = await speaker.synthesize('Hello. \"A quoted phrase.\"\nNext line.')
        b = await speaker.synthesize('Another reply.')
        assert a and b and a.audio.startswith(b'RIFF')
        assert speaker._proc is process
        assert await speaker.synthesize(' ') is None
        assert await speaker.synthesize('x' * 8001) is None
    finally:
        await speaker.close()
    assert speaker._proc is None


@pytest.mark.asyncio
async def test_worker_restarts_after_it_exits(tmp_path, monkeypatch):
    speaker = voice.KokoroSpeech(fake_config(tmp_path, monkeypatch))
    try:
        assert await speaker.synthesize('First')
        previous = speaker._proc
        previous.kill()
        await previous.wait()
        assert await speaker.synthesize('Next')
        assert speaker._proc is not previous
    finally:
        await speaker.close()


@pytest.mark.asyncio
async def test_malformed_output_does_not_poison_next_request(tmp_path, monkeypatch):
    speaker = voice.KokoroSpeech(fake_config(tmp_path, monkeypatch, 'bad'))
    assert await speaker.synthesize('Hello') is None
    assert speaker._proc is None


@pytest.mark.asyncio
async def test_cancellation_reaps_worker_and_discards_its_old_reply(tmp_path, monkeypatch):
    speaker = voice.KokoroSpeech(fake_config(tmp_path, monkeypatch, 'wait'))
    assert await speaker.start()
    process = speaker._proc
    task = asyncio.create_task(speaker.synthesize('Hello'))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert speaker._proc is None and process.returncode is not None


@pytest.mark.asyncio
async def test_synthesis_timeout_is_bounded_and_reaped(tmp_path, monkeypatch):
    speaker = voice.KokoroSpeech(fake_config(tmp_path, monkeypatch, 'wait'))
    assert await speaker.start()
    speaker.timeout = 0.05
    assert await speaker.synthesize('Hello') is None
    assert speaker._proc is None


def test_preflight_accepts_local_voice_without_fish_key(monkeypatch):
    import preflight
    monkeypatch.setenv('JARVIS_TTS_BACKEND', 'kokoro')
    monkeypatch.setattr(voice, 'available', lambda: True)
    check = preflight._check_fish_api_key_sync()
    assert check.status == preflight.STATUS_OK and 'Kokoro' in check.message


@pytest.mark.asyncio
async def test_server_routes_both_speech_paths_locally_without_cloud_calls(monkeypatch):
    import server
    monkeypatch.setenv('JARVIS_TTS_BACKEND', 'kokoro')
    monkeypatch.setattr(voice, 'available', lambda: True)
    calls = []
    async def synth(text):
        calls.append(text)
        return b'local-wav'
    async def forbidden(*args, **kwargs):
        raise AssertionError('cloud synthesis used for local voice')
    monkeypatch.setattr(server, '_synth_kokoro', synth)
    monkeypatch.setattr(server.tts, 'synthesize_chunk', forbidden)
    assert await server.synthesize_speech('One') == b'local-wav'
    assert await server._synth_for_speech('Two') == b'local-wav'
    assert calls == ['One', 'Two']
    status = await server.api_settings_status()
    assert status['voice']['backend'] == 'kokoro' and status['voice']['ready']
