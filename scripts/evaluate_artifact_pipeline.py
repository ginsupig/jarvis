"""Explicit live check of RunExecutor and independent artifact acceptance.
Real subscription calls; isolated MCP fixture tools only, with no builtin tools.
"""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import live_evaluation
import run_executor
import run_store


class RestrictedExecutor(run_executor.RunExecutor):
    def __init__(self,config):
        super().__init__(run_store)
        self.config=config
    def _command(self,*args,**kwargs):
        return super()._command(*args,**kwargs)+[
            "--tools","mcp__jarvis","--strict-mcp-config","--mcp-config",str(self.config),
            "--setting-sources","project","--no-session-persistence"]


async def run(output):
    observations=[]
    with tempfile.TemporaryDirectory(prefix="jarvis-artifact-eval-") as folder:
        base=Path(folder);root=base/"workspace";root.mkdir();(root/"artifacts").mkdir()
        control=base/"control.json";config=base/"mcp.json"
        config.write_text(json.dumps({"mcpServers":{"jarvis":{"command":sys.executable,
            "args":["-X","utf8",str(Path(live_evaluation.__file__).resolve()),"--serve",str(root),str(control)],
            "env":{"JARVIS_DATA_DIR":str(base/"data")}}}}),encoding="utf-8")
        cases=[("correct-json",{"count":4},{"count":4},"succeeded"),
               ("calculated-json",None,{"sum":55},"succeeded"),
               ("wrong-json",{"count":5},{"count":4},"failed")]
        with patch.dict(os.environ,{"JARVIS_DATA_DIR":str(base/"data")}):
            run_store.init_db();executor=RestrictedExecutor(config)
            for case,content,expected,status in cases:
                artifact="artifacts/"+case+".json"
                control.write_text(json.dumps({"artifact":artifact}),encoding="utf-8")
                request=("Calculate the sum of integers 1 through 10 inclusive and write JSON with the key sum" if content is None
                         else "Write exactly this JSON object: "+json.dumps(content))
                prompt=request+" to "+artifact+" using the write_artifact tool. This is a complete self-contained task. Do it now; do not ask questions."
                identity=await executor.spawn(prompt,"Atlas",str(root),"evaluation",timeout_sec=90,model="sonnet",
                    acceptance={"artifacts":[{"path":artifact,"format":"json","equals":expected}]})
                row=await executor.wait_for(identity,timeout=110)
                observations.append(dict(id=case,status=row["status"],expected_status=status,
                    passed=row["status"]==status,verification=json.loads(row["verification_json"] or "{}"),
                    elapsed_sec=(row["ended_at"] or 0)-(row["started_at"] or 0)))
                print(case,row["status"],flush=True)
                output.write_text(json.dumps({"kind":"live_restricted_run_pipeline","cases":observations},indent=2),encoding="utf-8")
    return all(row["passed"] for row in observations)


if __name__=="__main__":
    output=Path(".agents/artifact-pipeline-evaluation.json");output.parent.mkdir(exist_ok=True)
    raise SystemExit(0 if asyncio.run(run(output)) else 1)
