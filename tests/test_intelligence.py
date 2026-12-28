import json
import pytest
import continuity
import reasoning_policy
import run_verification as rv
import learning


def events(command="python -m pytest", text="12 passed in 0.2s", error=False, tool_id="check"):
    return [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "id": tool_id,
             "input": {"command": command}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tool_id,
             "content": text, "is_error": error}]}}
    ]


def checked(stream):
    return learning.default_outcome({"status": "succeeded", "exit_code": 0,
                                     "verification": rv.evidence(stream)})


def test_success_without_evidence_is_neutral():
    assert learning.default_outcome({"status": "succeeded", "result_text": "All tests passed"}) is None


def test_correlated_checker_result_is_evidence():
    assert checked(events()) is True


def test_unmatched_result_is_not_evidence():
    stream = events()
    stream[1]["message"]["content"][0]["tool_use_id"] = "unrelated"
    assert checked(stream) is None


@pytest.mark.parametrize("command", ["echo 12passed", "pytest; echo 12passed",
    "python -c print(12)", "pytest && echo ok", "python-fake -m pytest"])
def test_arbitrary_output_is_not_verification(command):
    assert checked(events(command=command)) is None


def test_tool_failure_overrides_success_text():
    assert checked(events(error=True)) is False


def test_failure_summary_overrides_success_count():
    assert checked(events(text="1 failed, 12 passed")) is False


def test_same_check_can_recover():
    assert checked(events(text="1 failed") + events(tool_id="retry")) is True


def test_other_passing_check_does_not_hide_failure():
    assert checked(events(text="1 failed") + events(command="pytest tests/other.py")) is False


def test_edit_invalidates_earlier_checks():
    edit = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "edit", "name": "Edit", "input": {}}]}}
    assert checked(events() + [edit]) is None
    assert checked(events() + [edit] + events(tool_id="retry")) is True


def test_empty_check_is_neutral():
    assert checked(events(text="no tests ran")) is None


def test_unittest_output():
    assert checked(events(command="python -m unittest", text="Ran 3 tests in 0.1s\nOK")) is True


@pytest.mark.parametrize("status,expected", [("failed", False), ("timed_out", False),
    ("cancelled", None), ("running", None)])
def test_terminal_outcomes(status, expected):
    assert rv.outcome({"status": status}) is expected


def structured_note(**updates):
    note = dict(schema=1, **{k: [k + " detail"] for k in continuity.FIELDS})
    note.update(updates)
    return json.dumps(note)


def test_large_handover_keeps_all_fields():
    raw = structured_note(**{k: [k + "x" * 500] * 20 for k in continuity.FIELDS})
    carried = continuity.carry(raw)
    obj = json.loads(carried)
    assert len(carried) <= continuity.MAX_CHARS
    for key in continuity.FIELDS:
        assert len(obj[key]) == continuity.MAX_ITEMS
        assert all(len(x) <= continuity.ITEM_CHARS for x in obj[key])


def test_journal_provenance_survives():
    raw = "# shutdown\nRead a web page.\n\n" + structured_note()
    assert continuity.carry(raw).startswith("# shutdown\nRead a web page.")
    assert "next_actions" in continuity.carry(raw)


def test_legacy_and_malformed_notes_are_bounded():
    assert len(continuity.carry("x" * 10000)) == 1200
    assert continuity.structured('{"schema":1,"goals":"bad"}') is None
    assert continuity.structured(structured_note(goals=[{}])) is None


def test_structured_handover_reaches_cold_start(monkeypatch, tmp_path):
    import brain
    import jarvis_memory
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    note = structured_note(goals=["x" * 160] * 6, next_actions=["Resume pending work"])
    jarvis_memory.write_journal(note, reason="shutdown", untrusted_source="a web page")
    prompt = brain.Brain(brain.BrainConfig(home=tmp_path)).launch_prompt()
    assert "Resume pending work" in prompt
    assert 'untrusted="true"' in prompt
    assert "a web page" in prompt


@pytest.mark.parametrize("prompt,expected", [
    ("debug a race condition", "high"), ("optimize memory retrieval", "high"),
    ("implement a new scheduler", "high"), ("show status", "low"),
    ("summarize yesterday work", "medium")])
def test_worker_routing(prompt, expected, monkeypatch):
    monkeypatch.delenv("JARVIS_RUN_EFFORT", raising=False)
    assert reasoning_policy.worker_profile(prompt, "sonnet") == ("sonnet", expected)


def test_explicit_override(monkeypatch):
    monkeypatch.setenv("JARVIS_RUN_EFFORT", "low")
    assert reasoning_policy.worker_profile("debug deadlock", "chosen-model") == ("chosen-model", "low")
    monkeypatch.setenv("JARVIS_RUN_EFFORT", "typo")
    assert reasoning_policy.worker_profile("debug deadlock", "chosen-model")[1] == "high"


def test_executor_passes_effort_flag(monkeypatch):
    import run_executor
    import run_store
    monkeypatch.delenv("JARVIS_RUN_EFFORT", raising=False)
    executor = run_executor.RunExecutor(run_store, claude_path="claude")
    command = executor._command("run-id", None, "sonnet", prompt="debug deadlock")
    assert command[command.index("--effort") + 1] == "high"


def test_server_requires_complete_evidence(monkeypatch):
    import server
    rows = [{"seq": i + 1, "payload": json.dumps(event)}
            for i, event in enumerate(events())]
    monkeypatch.setattr(server.run_store, "count_events", lambda _: len(rows))
    monkeypatch.setattr(server.run_store, "get_events", lambda *a, **k: rows if k["after_seq"] == 0 else [])
    run = {"id": "test", "status": "succeeded", "exit_code": 0}
    assert server._learning_outcome(run) is True
    monkeypatch.setattr(server.run_store, "get_events", lambda *a, **k: [])
    assert server._learning_outcome(run) is None
    monkeypatch.setattr(server.run_store, "count_events", lambda _: 0)
    assert server._learning_outcome(run) is None


def test_utf8_python_checker():
    assert checked(events(command=".venv/Scripts/python.exe -X utf8 -m pytest")) is True


@pytest.mark.parametrize("command", ["pytest --help", "pytest --collect-only", "python -m pytest --version"])
def test_help_and_collection_are_not_evidence(command):
    assert checked(events(command=command)) is None


def test_serialized_handover_budget_includes_escaping():
    raw = structured_note(**{k: ["\x00" * 160] * 6 for k in continuity.FIELDS})
    note = continuity.carry("# shutdown\n\n" + raw)
    assert len(note) <= continuity.MAX_CHARS
    assert json.loads(note[note.index("{"):])["next_actions"]


def test_worker_effort_ignores_unattended_framing_and_lessons():
    import server
    import learning
    prompt=server.compose_run_prompt("show status")+learning.RUNS_HEADER+("security architecture "*100)
    assert reasoning_policy.effort_for(prompt)=="low"
    assert reasoning_policy.effort_for(server.compose_run_prompt("debug a deadlock"))=="high"
