import json
import pytest
import run_store
import run_executor
import task_acceptance as acceptance
from tests.test_run_executor import _fake_claude,FIXTURE


@pytest.fixture
def isolated(monkeypatch,tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR",str(tmp_path/"data"))
    run_store.init_db()
    root=tmp_path/"project";root.mkdir()
    return root


def contract(path="result.json",**checks):
    return {"artifacts":[dict(path=path,format="json",**checks)]}


def test_json_value_is_independently_verified(isolated):
    (isolated/"result.json").write_text('{"count":4}')
    assert acceptance.verify(isolated,contract(equals={"count":4}))["passed"]
    assert not acceptance.verify(isolated,contract(equals={"count":5}))["passed"]


def test_missing_and_outside_artifacts_fail_closed(isolated):
    assert not acceptance.verify(isolated,contract())["passed"]
    with pytest.raises(ValueError):acceptance.validate(contract("../outside.json"))
    assert not acceptance.verify(isolated,contract(".env"))["passed"]


def test_python_is_parsed_never_executed(isolated):
    marker=isolated/"executed"
    (isolated/"result.py").write_text("raise RuntimeError('must not run')\ndef useful():\n    return 4\n")
    proof=acceptance.verify(isolated,{"artifacts":[{"path":"result.py","format":"python","functions":["useful"]}]})
    assert proof["passed"] and not marker.exists()


@pytest.mark.asyncio
async def test_clean_process_cannot_claim_missing_artifact(isolated):
    executor=run_executor.RunExecutor(run_store,claude_path=_fake_claude(isolated,FIXTURE))
    identity=await executor.spawn("create result", "sample",str(isolated),"api",acceptance=contract())
    run=await executor.wait_for(identity)
    assert run["status"]=="failed"
    assert json.loads(run["verification_json"])["passed"] is False


@pytest.mark.asyncio
async def test_verified_artifact_snapshot_survives_contract_mutation(isolated):
    (isolated/"result.json").write_text('{"count":4}')
    criteria=contract(equals={"count":4})
    executor=run_executor.RunExecutor(run_store,claude_path=_fake_claude(isolated,FIXTURE))
    identity=await executor.spawn("create result","sample",str(isolated),"api",acceptance=criteria)
    criteria["artifacts"][0]["equals"]={"count":999}
    run=await executor.wait_for(identity)
    assert run["status"]=="succeeded"
    assert json.loads(run["acceptance_json"])["artifacts"][0]["equals"]=={"count":4}
    assert json.loads(run["verification_json"])["passed"] is True


@pytest.mark.asyncio
async def test_tests_requirement_cannot_be_satisfied_by_artifact_only(isolated):
    (isolated/"result.json").write_text('{}')
    criteria=contract();criteria["require_tests"]=True
    executor=run_executor.RunExecutor(run_store,claude_path=_fake_claude(isolated,FIXTURE))
    identity=await executor.spawn("create result","sample",str(isolated),"api",acceptance=criteria)
    assert (await executor.wait_for(identity))["status"]=="failed"


def test_json_boolean_is_not_accepted_as_a_number(isolated):
    (isolated/"result.json").write_text('{"count":true}')
    assert not acceptance.verify(isolated,contract(equals={"count":1}))["passed"]


def test_nonstandard_json_constants_are_not_accepted(isolated):
    (isolated/"result.json").write_text('{"count":NaN}')
    assert not acceptance.verify(isolated,contract(required_keys=["count"]))["passed"]
