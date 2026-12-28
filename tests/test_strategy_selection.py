"""Offline policy checks: paraphrases, contextual reversals, sparse evidence,
permission boundaries, duplicate deliveries, and held-out retrieval cases.
"""
import pytest
import learning
import learning_store as store
from strategy_selection import posterior, rank_lessons


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    store.init_db()


def lesson(number, title="Python tests", body="Check the interpreter", **kwargs):
    return dict(id=number, title=title, body=body, applies_to="", successes=0,
                failures=0, **kwargs)


def test_paraphrased_request_retrieves_relevant_advice():
    items = [lesson(1, "Dependency installation", "Check package versions"),
             lesson(2, "UI colors", "Use a consistent palette")]
    assert rank_lessons("pip install crashes", "", items, [])[0]['id'] == 1
    assert rank_lessons("unrelated astronomy", "", items, []) == []
    assert rank_lessons("pip", "", items, [], limit=0) == []


def test_contextual_failures_override_unrelated_global_wins():
    items = [lesson(1), lesson(2, body="Isolate the Python test environment")]
    items[0]['successes'] = 100
    history = [dict(ref=str(i), subject="project", outcome="failure",
                    detail="request: Python tests\nstatus: failed", lesson_ids=[1])
               for i in range(12)]
    result = rank_lessons("Python tests", "project", items, history)
    assert result[0]['id'] == 2
    failed = next(l for l in result if l['id'] == 1)
    assert failed['selection']['estimated_success'] < 0.3
    assert failed['selection']['similar_runs'] == 12


def test_other_projects_and_result_text_do_not_become_context_evidence():
    item = lesson(1)
    history = [dict(ref="a", subject="other", outcome="success",
                    detail="request: Python tests\nstatus: succeeded", lesson_ids=[1]),
               dict(ref="b", subject="project", outcome="failure",
                    detail="request: paint garden fence\nstatus: failed\nresult: Python tests",
                    lesson_ids=[1])]
    result = rank_lessons("Python tests", "project", [item], history)[0]
    assert result['selection']['similar_runs'] == 0


def test_duplicate_and_cancelled_events_do_not_inflate_predictions():
    event = dict(ref="a", subject="p", outcome="success",
                 detail="request: Python tests\nstatus: succeeded", lesson_ids=[1])
    neutral = dict(event, ref="b", outcome="neutral")
    once = rank_lessons("Python tests", "p", [lesson(1)], [event])
    twice = rank_lessons("Python tests", "p", [lesson(1)], [event, event, neutral])
    assert once == twice


def test_uncertainty_shrinks_with_consistent_evidence():
    sparse, supported = posterior(1, 0), posterior(100, 0)
    assert supported['upper'] - supported['lower'] < sparse['upper'] - sparse['lower']
    assert posterior(0, 0)['mean'] == 0.5


def test_repeated_advice_does_not_fill_the_prompt():
    items = [lesson(1), lesson(2),
             lesson(3, "Python tests", "Measure runtime and profile bottlenecks")]
    selected = rank_lessons("Python tests", "", items, [], limit=3)
    assert len(selected) == 2
    assert {l['id'] for l in selected} == {1, 3}


def test_learning_applications_are_idempotent():
    key = store.add_lesson("runs", "Tests", "Check versions", "", "user", store.ACTIVE)
    store.record_application("run", [key, key])
    store.record_application("run", [key])
    store.settle_run("run", True)
    store.settle_run("run", False)
    current = store.get_lesson(key)
    assert (current['uses'], current['successes'], current['failures']) == (1, 1, 0)


def test_replayed_run_outcomes_preserve_first_evidence():
    first = store.record_experience("run", "success", ref="run")
    replay = store.record_experience("run", "failure", ref="run")
    assert first == replay
    assert store.experience_counts().get('success') == 1
    assert not store.experience_counts().get('failure')
    assert len(store.strategy_history()) == 1
    assert store.strategy_history()[0]['outcome'] == 'success'


def test_history_contains_all_applied_lessons_without_duplicate_runs():
    a = store.add_lesson("runs", "A", "Advice", "", "user", store.ACTIVE)
    b = store.add_lesson("runs", "B", "Other advice", "", "user", store.ACTIVE)
    store.record_application("r", [a, b])
    store.record_experience("run", "success", detail="request: tests", ref="r")
    rows = store.strategy_history()
    assert len(rows) == 1 and set(rows[0]['lesson_ids']) == {a, b}
    assert store.strategy_history(0) == []


def test_engine_keeps_approval_and_scope_boundaries():
    class Offline:
        enabled = False
    engine = learning.LearningEngine(Offline(), auto_apply=False)
    active = store.add_lesson("runs", "Python tests", "Check interpreter", "", "user", store.ACTIVE)
    store.add_lesson("runs", "Python tests", "Try packages", "", "reflection", store.CANDIDATE)
    store.add_lesson("brain", "Python tests", "Speak briefly", "", "user", store.ACTIVE)
    store.add_lesson("runs", "Python tests", "Old advice", "", "user", store.RETIRED)
    assert [l['id'] for l in engine.lessons_for_run("Python tests")] == [active]


@pytest.mark.parametrize("task,expected", [
    ("pytest crashes", 1), ("pip installation fails", 2),
    ("optimize slow queries", 3), ("socket connectivity errors", 4),
])
def test_held_out_task_retrieval(task, expected):
    # Fixed descriptions; requests are not inserted into the lesson library.
    items = [lesson(1, "Testing", "Check interpreter and isolate regression failures"),
             lesson(2, "Dependencies", "Pin compatible package versions"),
             lesson(3, "Database performance", "Profile SQL and inspect indexes"),
             lesson(4, "Network", "Check connection health and timeouts")]
    assert rank_lessons(task, "", items, [], limit=1)[0]['id'] == expected


@pytest.mark.asyncio
async def test_successful_experience_can_propose_a_candidate_without_auto_approval():
    class Model:
        enabled = True
        async def chat_json(self, system, user):
            assert 'successful status alone' in system
            assert 'WHAT SUCCEEDED' in user and '<<<success' in user
            return {'lesson': {'title': 'Isolate dependencies',
                               'body': 'Check package versions in an isolated environment',
                               'applies_to': 'python'}}
    engine = learning.LearningEngine(Model(), auto_apply=False)
    store.record_experience('run', 'success', ref='good', detail=(
        'request: repair package conflict\nstatus: succeeded\n'
        'result: isolated the environment and verified passing regression tests'))
    assert await engine.reflect_pending() == 1
    assert store.list_lessons()[0]['status'] == store.CANDIDATE
    assert store.pending_reflections() == []


def test_success_reflection_is_not_starved_by_failure_backlog():
    for i in range(8):
        store.record_experience('tool', 'failure', detail='failed', ref=str(i))
    store.record_experience('run', 'success', ref='win')
    pending = store.pending_reflections(5)
    assert len(pending) == 5
    assert sum(e['outcome'] == 'success' for e in pending) == 1
    assert store.pending_reflections(0) == []


def test_cold_start_tasks_receive_verification_guidance():
    import server
    text = server.compose_run_prompt('calculate the result')
    assert 'tools or calculations' in text and 'change course' in text
    assert server.user_prompt_of(text) == 'calculate the result'
    assert server.user_prompt_of(server.LEGACY_UNATTENDED_PREAMBLE + 'old task') == 'old task'
    assert learning.LearningEngine.format_for_run([]) == ''


@pytest.mark.asyncio
async def test_engine_changes_strategy_after_relevant_failures():
    class Offline:
        enabled = False
    engine = learning.LearningEngine(Offline(), auto_apply=False)
    a = store.add_lesson('runs', 'Python tests', 'Check the interpreter', '',
                         'user', store.ACTIVE, successes=100, uses=100)
    b = store.add_lesson('runs', 'Python tests', 'Isolate the environment', '',
                         'user', store.ACTIVE)
    assert engine.lessons_for_run('Python tests', 'project', limit=1)[0]['id'] == a
    for i in range(12):
        run_id = f'failure-{i}'
        store.record_application(run_id, [a])
        await engine.observe_run(dict(id=run_id, project_name='project',
                                      prompt='Python tests', status='failed'))
    selected = engine.lessons_for_run('Python tests', 'project', limit=1)[0]
    assert selected['id'] == b
    assert store.get_lesson(a)['failures'] == 12
