import json
import pytest
from tests.test_runs_api import client


def test_run_api_rejects_unsafe_contract_before_spawning(client):
    c,store=client
    response=c.post("/api/runs",json={"prompt":"create report","project_name":"sample","project_path":"/tmp/sample",
        "acceptance":{"artifacts":[{"path":"../outside","format":"text"}]}})
    assert response.status_code==400
    assert store.list_runs()==[]


def test_run_api_and_retry_preserve_contract(client,monkeypatch):
    c,store=client
    import server
    calls=[]
    async def spawn(prompt,name,path,origin,**options):
        identity=store.create_run(prompt,name,path,origin,options.get("resume_from"))
        store.update_run(identity,acceptance_json=json.dumps(options["acceptance"]))
        calls.append(options)
        return identity
    monkeypatch.setattr(server.run_executor_instance,"spawn",spawn)
    criteria={"artifacts":[{"path":"result.json","format":"json","equals":{"count":4}}]}
    response=c.post("/api/runs",json={"prompt":"create report","project_name":"sample","project_path":"/tmp/sample","acceptance":criteria})
    assert response.status_code==200
    identity=response.json()["run_id"]
    store.update_run(identity,status="failed")
    assert c.post("/api/runs/"+identity+"/retry").status_code==200
    assert len(calls)==2 and all(call["acceptance"]==criteria for call in calls)
