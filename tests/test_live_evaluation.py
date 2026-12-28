import json
from pathlib import Path
from types import SimpleNamespace
import pytest
import brain
import live_evaluation as evaluation


def test_live_suite_has_realistic_scope():
    cases=evaluation.tasks()
    assert 30<=len(cases)<=50
    assert len({c["id"] for c in cases})==len(cases)
    assert any(c["id"].startswith("reasoning") for c in cases)


def test_numeric_voice_answers_are_judged_without_substring_errors():
    assert evaluation.answer_present("Eighty remains, sir.","80")
    assert evaluation.answer_present("There are four workers.","4")
    assert not evaluation.answer_present("There are 14 workers.","4")


def test_live_runner_does_not_offer_builtins_or_real_services(tmp_path):
    instance=evaluation.EvaluationBrain(brain.BrainConfig(home=tmp_path))
    command=instance.command()
    assert command[command.index("--tools")+1]=="mcp__jarvis"
    assert "--strict-mcp-config" in command
    assert "--no-session-persistence" in command


def test_fixture_tools_refuse_outside_reads_and_unrequested_writes(tmp_path,monkeypatch):
    root=tmp_path/"workspace";root.mkdir();(root/"artifacts").mkdir()
    control=tmp_path/"control.json";control.write_text(json.dumps({"artifact":"artifacts/result.json"}))
    with pytest.raises(ValueError): evaluation.dispatch(root,control,"read_file",{"path":"../control.json"})
    with pytest.raises(ValueError): evaluation.dispatch(root,control,"write_artifact",{"path":"artifacts/other.json","content":"{}"})
    with pytest.raises(ValueError): evaluation.dispatch(root,control,"spawn_run",{})
    with pytest.raises(ValueError): evaluation.dispatch(root,control,"recall",[])


def test_completion_checks_the_file_not_the_models_claim(tmp_path):
    case=dict(id="artifact",artifact="result.json",expected={"count":4},tools=["write_artifact"])
    result=SimpleNamespace(tools=["mcp__jarvis__write_artifact"],text="Done",stop_reason="result",duration_sec=1,first_delta_sec=.5,output_tokens=1)
    assert not evaluation.score(case,result,tmp_path)["completed"]
    (tmp_path/"result.json").write_text('{"count":4}')
    assert evaluation.score(case,result,tmp_path)["completed"]
