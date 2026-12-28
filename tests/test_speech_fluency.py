"""Natural phrase grouping without first-audio delay or stale speech."""
import asyncio
import pytest
import pytest_asyncio
from speech import SpeechScheduler


@pytest_asyncio.fixture
async def voice():
    calls, messages = [], []
    async def synth(text):
        calls.append(text)
        return b"audio"
    async def emit(message):
        messages.append(message)
    scheduler = SpeechScheduler(synth, emit, phrase_chars=100, phrase_delay=0.02)
    await scheduler.start()
    yield scheduler, calls, messages
    await scheduler.stop()


@pytest.mark.asyncio
async def test_first_sentence_starts_without_waiting_and_follow_ons_share_prosody(voice):
    scheduler, calls, _ = voice
    turn = scheduler.begin_turn()
    scheduler.feed(turn, "Good evening. The checks passed. Everything is ready. ")
    await asyncio.sleep(0)
    assert calls == ["Good evening."]
    await scheduler.end_turn(turn)
    await asyncio.sleep(0)
    assert calls == ["Good evening.", "The checks passed. Everything is ready."]
    assert turn.phrase_timer is None


@pytest.mark.asyncio
async def test_follow_on_phrase_flushes_even_if_the_model_pauses(voice):
    scheduler, calls, _ = voice
    turn = scheduler.begin_turn()
    scheduler.feed(turn, "First sentence. Second sentence. ")
    await asyncio.sleep(0.06)
    assert calls == ["First sentence.", "Second sentence."]
    assert not turn.closed


@pytest.mark.asyncio
async def test_cancelled_phrase_does_not_reappear_after_barge_in(voice):
    scheduler, calls, _ = voice
    turn = scheduler.begin_turn()
    scheduler.feed(turn, "First sentence. Do not speak this later. ")
    await asyncio.sleep(0.005)
    await scheduler.barge_in()
    await asyncio.sleep(0.06)
    assert calls == ["First sentence."]
    assert turn.cancelled


@pytest.mark.asyncio
async def test_shutdown_cancels_phrase_timers(voice):
    scheduler, calls, _ = voice
    turn = scheduler.begin_turn()
    scheduler.feed(turn, "First sentence. Pending sentence. ")
    await asyncio.sleep(0)
    await scheduler.stop()
    await asyncio.sleep(0.06)
    assert calls == ["First sentence."]
    assert turn.phrase_timer is None


@pytest.mark.asyncio
async def test_complete_announcements_keep_first_audio_short(voice):
    scheduler, calls, _ = voice
    turn = await scheduler.say("Found it. The tests passed. The build is ready.")
    await asyncio.sleep(0)
    assert turn.texts() == ["Found it.", "The tests passed. The build is ready."]
    assert calls == turn.texts()
