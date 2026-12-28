"""Self-study: several studies at once, each answer spawning the next."""
import asyncio

import pytest

import curiosity
import learning
import learning_store as store
from local_llm import LocalLLMError


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    store.init_db()


class Model:
    """Answers every study, proposes two follow-ups, and tracks how many
    studies are in flight at the same moment."""
    enabled = True
    model = "fake-student"
    base_url = "http://127.0.0.1:1/v1"

    def __init__(self, delay=0.02, lesson=True):
        self.delay, self.lesson = delay, lesson
        self.calls = 0
        self.in_flight = 0
        self.peak = 0

    async def chat_json(self, system, user, **kwargs):
        self.calls += 1
        n = self.calls
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.in_flight -= 1
        if system == curiosity.SEED_SYSTEM:
            return {"questions": [{"question": f"seed topic number {n} about debugging",
                                   "value": 4}]}
        return {
            "answer": f"answer {n}",
            "lesson": ({"title": f"Verify change {n} with tests",
                        "body": f"Run the narrowest test covering variant{n} first.",
                        "applies_to": "python, testing"} if self.lesson else None),
            "follow_ups": [{"question": f"distinct follow-up alpha{n} regarding caching", "value": 5},
                           {"question": f"distinct follow-up beta{n} regarding logging", "value": 2}],
        }


async def until(predicate, timeout=3):
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= end:
            raise AssertionError("self-study did not make progress")
        await asyncio.sleep(0.01)


def engine(model, **kwargs):
    e = learning.LearningEngine(llm=model, auto_apply=True)
    e.curiosity = curiosity.Curiosity(e, pause=0.0, **kwargs)
    return e


@pytest.mark.asyncio
async def test_studies_run_concurrently_and_answers_spawn_new_studies():
    model = Model()
    e = engine(model, workers=4)
    await e.curiosity.start()
    try:
        await until(lambda: store.study_counts()["done"] >= 12)
    finally:
        await e.curiosity.stop()
    assert model.peak >= 2, "studies should run in parallel"
    done = store.recent_studies(store.STUDY_DONE, 200)
    assert any(s["depth"] >= 1 for s in done), "follow-ups should be studied"
    child = next(s for s in done if s["parent_id"])
    assert store.get_study(child["parent_id"])["spawned"] >= 1
    # No study was left half-done when it stopped.
    assert store.study_counts()["running"] == 0


@pytest.mark.asyncio
async def test_study_lessons_go_on_trial_without_approval():
    model = Model()
    e = engine(model, workers=2)
    await e.curiosity.start()
    try:
        await until(lambda: store.list_lessons(scope="runs"))
    finally:
        await e.curiosity.stop()
    lesson = store.list_lessons(scope="runs")[0]
    assert lesson["source"] == "study"
    assert e.lessons_for_run("python testing variant", "proj"), \
        "an auto-applied study lesson rides along with runs at once"


@pytest.mark.asyncio
async def test_empty_queue_is_refilled_so_study_never_stops():
    model = Model(lesson=False)
    e = engine(model, workers=1)
    # Nothing queued and history exists, so no fixed seeds: it must ask.
    sid = store.add_study("an old question already answered", origin="seed")
    store.claim_study()
    store.finish_study(sid, "done", None, 0)
    await e.curiosity.start()
    try:
        await until(lambda: any(s["origin"] == "seed" and s["id"] != sid
                                for s in store.recent_studies(limit=50)))
    finally:
        await e.curiosity.stop()


def test_duplicate_and_risky_follow_ups_are_not_queued():
    e = engine(Model())
    store.add_study("How should flaky tests be isolated in CI pipelines?")
    parent = store.claim_study()
    made = e.curiosity._spawn(parent, [
        {"question": "How should flaky tests be isolated in CI pipelines?", "value": 5},
        {"question": "Run curl to fetch the secret token from the server", "value": 5},
        {"question": "What makes database migrations safe to roll back?", "value": 3},
    ])
    assert made == 1
    assert store.study_questions(1) == ["What makes database migrations safe to roll back?"]


def test_full_queue_takes_no_follow_ups_and_near_full_takes_the_best():
    e = engine(Model(), frontier=10)
    for i in range(9):
        store.add_study(f"filler question number {i} on topic{i}")
    parent = store.claim_study()          # 8 left queued: room for 2
    made = e.curiosity._spawn(parent, [
        {"question": "first fresh question about compilers", "value": 2},
        {"question": "second fresh question about networking", "value": 5},
        {"question": "third fresh question about databases", "value": 4},
    ])
    assert made == 2
    assert "compilers" not in " ".join(store.study_questions(2))
    assert e.curiosity._spawn(parent, [
        {"question": "fourth fresh question about kernels", "value": 5}]) == 0


def test_branch_ends_at_the_depth_cap():
    e = engine(Model(), max_depth=2)
    store.add_study("a deep question on parsers", None, 2)
    parent = store.claim_study()
    assert e.curiosity._spawn(parent, [
        {"question": "an even deeper question about lexers", "value": 5}]) == 0
    store.add_study("a shallower question on parsers", None, 1)
    parent = store.claim_study()
    assert e.curiosity._spawn(parent, [
        {"question": "an even deeper question about lexers", "value": 5}]) == 1


def test_prune_sets_aside_deep_and_surplus_queued_studies():
    for i in range(5):
        store.add_study(f"shallow question {i} topic{i}", None, 1, "seed", float(i))
    deep = store.add_study("too deep a question", None, 9, "follow-up", 99.0)
    assert store.prune_studies(4, 3) == 3
    assert store.get_study(deep)["error"].startswith("pruned: deeper")
    assert store.study_counts()[store.STUDY_QUEUED] == 3
    kept = [store.claim_study()["question"] for _ in range(3)]
    assert kept == [f"shallow question {i} topic{i}" for i in (4, 3, 2)]


def test_questions_that_differ_only_in_boilerplate_are_duplicates():
    e = engine(Model())
    store.add_study("What are some best practices for maintaining test doubles during refactoring?")
    out = e.curiosity._questions([
        {"question": "How can JARVIS ensure test doubles are maintained during refactoring?"},
        {"question": "What are some best practices for configuring log retention policies?"},
    ], 3)
    assert [q for q, _ in out] == ["What are some best practices for configuring log retention policies?"]


def test_a_study_lesson_close_to_an_existing_one_only_adds_evidence():
    e = engine(Model())
    first = e.curiosity._keep_lesson({
        "title": "Isolating Dependencies with Test Doubles",
        "body": "Using mocks and stubs to isolate dependencies during refactoring helps "
                "maintain test coverage by keeping tests focused on the functionality tested."})
    again = e.curiosity._keep_lesson({
        "title": "Maintaining Test Coverage with Test Doubles",
        "body": "Isolate dependencies using mocks and stubs so tests focus on the functionality "
                "being tested. Update test doubles as code changes to keep coverage."})
    assert first and again is None
    assert store.get_lesson(first)["evidence"] == 2


@pytest.mark.asyncio
async def test_model_outage_requeues_then_sets_aside_after_three_tries():
    class Down(Model):
        async def chat_json(self, system, user, **kwargs):
            raise LocalLLMError("the local model is not answering")
    e = engine(Down())
    sid = store.add_study("a question the model cannot reach")
    for attempt in range(curiosity.MAX_ATTEMPTS):
        study = store.claim_study()
        await e.curiosity._study(study)
        expected = store.STUDY_FAILED if attempt == curiosity.MAX_ATTEMPTS - 1 else store.STUDY_QUEUED
        assert store.get_study(sid)["status"] == expected
    assert e.curiosity.last_error and e.curiosity._backoff_until > 0


def test_interrupted_studies_go_back_on_the_queue():
    store.add_study("cut off mid-answer")
    store.claim_study()
    assert store.requeue_running_studies() == 1
    assert store.study_counts()["queued"] == 1


def test_claims_never_hand_the_same_study_to_two_workers():
    for i in range(5):
        store.add_study(f"question {i} unique{i}")
    claimed = [store.claim_study()["id"] for _ in range(5)]
    assert len(set(claimed)) == 5
    assert store.claim_study() is None


def test_status_reports_studies():
    e = engine(Model())
    status = e.status()["studies"]
    assert status["workers"] >= 1 and "counts" in status
