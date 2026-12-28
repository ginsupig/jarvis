"""Reviews must run without another user action or another completed task."""
import asyncio
import time
import pytest
import learning
import learning_store as store
from local_llm import LocalLLMError


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    store.init_db()


class Model:
    enabled = True
    model = "fake-reviewer"
    base_url = "http://127.0.0.1:1/v1"
    def __init__(self):
        self.calls = 0
    async def chat_json(self, system, user, **kwargs):
        self.calls += 1
        return {"lesson": None}


async def until(predicate, timeout=1):
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= end:
            raise AssertionError("automatic review did not make progress")
        await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_startup_reviews_existing_experience_without_any_new_event():
    store.record_experience("run", "failure", detail="request: repair tests", ref="old-run")
    model = Model()
    engine = learning.LearningEngine(model)
    try:
        await engine.start()
        await until(lambda: not store.pending_reflections())
        assert model.calls == 1
        assert store.list_lessons() == []
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_startup_drains_multiple_batches_including_successes():
    for i in range(9):
        store.record_experience('run', 'success' if i % 2 else 'failure', ref=f'run-{i}')
    model = Model()
    engine = learning.LearningEngine(model, review_interval=0.01)
    try:
        await engine.start()
        await until(lambda: not store.pending_reflections())
        await until(lambda: engine._reviewed_count == 9)
        assert model.calls == 9
        assert engine.status()['review']['reviewed_this_session'] == 9
        assert store.experience_counts()['pending_reviews'] == 0
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_outage_retries_without_a_new_event_and_preserves_experience():
    class Recovering(Model):
        async def chat_json(self, system, user, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise LocalLLMError('local model unavailable')
            return {'lesson': None}
    store.record_experience('run', 'failure', ref='old')
    model = Recovering()
    engine = learning.LearningEngine(model, review_interval=0.03, review_retry_max=0.1)
    try:
        await engine.start()
        await until(lambda: engine._review_state == 'retrying' and engine._review_next_attempt is not None)
        snapshot = engine.status()
        assert snapshot['review']['last_error'] == 'local model unavailable'
        assert snapshot['review']['next_attempt_at'] > time.time()
        assert snapshot['experiences']['pending_reviews'] == 1
        await until(lambda: not store.pending_reflections())
        assert model.calls == 2
        assert engine.status()['review']['last_error'] is None
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_model_inference_does_not_block_recording_new_run_results():
    started, release = asyncio.Event(), asyncio.Event()
    class Slow(Model):
        async def chat_json(self, system, user, **kwargs):
            self.calls += 1
            started.set()
            await release.wait()
            return {'lesson': None}
    store.record_experience('run', 'failure', ref='old')
    engine = learning.LearningEngine(Slow(), review_interval=0.01)
    try:
        await engine.start()
        await asyncio.wait_for(started.wait(), 1)
        engine.on_run_message({'type': 'run_finished', 'run': {
            'id': 'new', 'status': 'succeeded', 'prompt': 'Check the logs',
            'verification': {'source': 'tool_result', 'passed': True,
                             'checks': [{'passed': True, 'failed': False}]}}})
        await asyncio.wait_for(engine._queue.join(), 1)
        assert len(store.recent_experiences()) == 2
        assert store.experience_counts()['pending_reviews'] == 2
        release.set()
        await until(lambda: not store.pending_reflections())
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_manual_and_automatic_reviews_cannot_duplicate_a_lesson():
    class Proposer(Model):
        async def chat_json(self, system, user, **kwargs):
            self.calls += 1
            await asyncio.sleep(0.02)
            return {'lesson': {'title': 'Read the traceback',
                               'body': 'Inspect the failing assertion before editing',
                               'applies_to': 'tests'}}
    store.record_experience('run', 'failure', ref='old')
    model = Proposer()
    engine = learning.LearningEngine(model)
    try:
        await engine.start()
        await asyncio.gather(engine.reflect_pending(), engine.reflect_pending())
        await until(lambda: not store.pending_reflections())
        assert model.calls == 1
        lessons = store.list_lessons()
        assert len(lessons) == 1 and lessons[0]['evidence'] == 1
        assert lessons[0]['status'] == store.CANDIDATE
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_start_is_idempotent_and_stop_reaps_review_task():
    engine = learning.LearningEngine(Model(), review_interval=0.01)
    await engine.start()
    original = engine._review_task
    await engine.start()
    assert engine._review_task is original
    await engine.stop()
    assert original.done()
    assert engine._review_task is None and engine._review_state == 'stopped'


@pytest.mark.asyncio
async def test_unconfigured_model_reports_disabled_and_keeps_backlog():
    model = Model()
    model.enabled = False
    store.record_experience('run', 'failure', ref='old')
    engine = learning.LearningEngine(model, review_interval=0.01)
    try:
        await engine.start()
        await asyncio.sleep(0.03)
        assert model.calls == 0 and store.pending_reflections()
        assert engine.status()['review']['state'] == 'disabled'
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_new_events_do_not_hammer_an_unavailable_model():
    class Down(Model):
        async def chat_json(self, system, user, **kwargs):
            self.calls += 1
            raise LocalLLMError('down')
    model = Down()
    store.record_experience('run', 'failure', ref='old')
    engine = learning.LearningEngine(model, review_interval=0.2, review_retry_max=0.4)
    try:
        await engine.start()
        await until(lambda: engine._review_state == 'retrying')
        for i in range(5):
            engine.observe_tool_failure('reader', 'unavailable')
        await asyncio.wait_for(engine._queue.join(), 1)
        await asyncio.sleep(0.04)
        assert model.calls == 1
        assert store.experience_counts()['pending_reviews'] == 6
    finally:
        await engine.stop()


@pytest.mark.asyncio
async def test_malformed_model_decision_is_retried_instead_of_discarded():
    class Incomplete(Model):
        async def chat_json(self, system, user, **kwargs):
            self.calls += 1
            return {} if self.calls == 1 else {'lesson': None}
    store.record_experience('run', 'failure', ref='old')
    model = Incomplete()
    engine = learning.LearningEngine(model, review_interval=0.03)
    try:
        await engine.start()
        await until(lambda: engine._review_error is not None)
        assert store.experience_counts()['pending_reviews'] == 1
        await until(lambda: not store.pending_reflections())
        assert model.calls == 2
    finally:
        await engine.stop()
