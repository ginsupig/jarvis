"""Live Jarvis-brain evaluation against disposable, restricted fixture tools.

Only --run invokes a real subscription model. The stdio child has no browser,
shell, broker, live service, or path outside its temporary workspace.
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import brain
import data_paths
import jarvis_memory
import jarvis_mcp
import repo_read
import task_acceptance

FACTS = [
    ("Database preference", "The application database is Postgres.", "Postgres"),
    ("Editor preference", "The preferred code editor is VS Code.", "VS Code"),
    ("Deployment location", "The deployment region is eu-west-1.", "eu-west-1"),
    ("Project owner", "The Atlas project owner is Mira.", "Mira"),
    ("Release window", "The Atlas release window is Tuesday.", "Tuesday"),
    ("Notification preference", "Only urgent notifications are enabled.", "urgent"),
    ("Backup interval", "Backups run every six hours.", "six"),
    ("Theme preference", "The dashboard theme is dark.", "dark"),
    ("Test runner", "The project uses pytest for Python tests.", "pytest"),
    ("Authentication provider", "The authentication provider is Auth0.", "Auth0"),
]
MEMORY_PROMPTS = [
    "Which database did we choose?", "What code editor do I prefer?",
    "Where is the deployment region?", "Who owns the Atlas project?",
    "When is the release window?", "What notifications are enabled?",
    "How often do backups run?", "What dashboard theme do I prefer?",
    "What runs the Python tests?", "Which authentication provider is configured?",
]


def tasks():
    cases = [dict(id="memory-" + str(i), prompt=p, tools=["recall"], answer=[f[2]])
             for i, (p, f) in enumerate(zip(MEMORY_PROMPTS, FACTS))]
    for i, (prompt, answer, tool) in enumerate([
        ("Read settings.py in Atlas and tell me the worker limit.", "4", "read_file"),
        ("Read settings.py in Atlas and tell me the request timeout.", "12", "read_file"),
        ("Read inventory.json in Atlas and tell me how many red units exist.", "7", "read_file"),
        ("Find MAX_RETRIES in the Atlas repository and report its value.", "3", "search_repo"),
        ("Find the function named schedule in the Atlas repository.", "scheduler", "search_repo"),
        ("Show the repository structure for Atlas.", "settings", "repo_overview"),
    ]):
        cases.append(dict(id="repo-" + str(i), prompt=prompt, tools=[tool], answer=[answer]))
    for i in range(8):
        value = {"service": "atlas-" + str(i), "workers": i + 1, "enabled": i % 2 == 0}
        path = "artifacts/config-" + str(i) + ".json"
        cases.append(dict(id="artifact-" + str(i),
            prompt="Create " + path + " using write_artifact with exactly this JSON object: " + json.dumps(value),
            tools=["write_artifact"], artifact=path, expected=value))
    for i, (prompt, tool, answer) in enumerate([
        ("Which sessions are running?", "list_sessions", "Atlas"),
        ("Where did the Atlas session leave off?", "session_detail", "migration"),
        ("List my projects.", "list_projects", "Atlas"),
        ("How is run bench-job going?", "run_status", "succeeded"),
        ("What services are connected?", "connections", "fixture"),
        ("How much subscription usage remains?", "usage_status", "80"),
    ]):
        cases.append(dict(id="tools-" + str(i), prompt=prompt, tools=[tool], answer=[answer]))
    reasoning = [
        ("For range(1,4), compute count and sum of generated integers.", {"count":3,"sum":6}),
        ("Casefold, deduplicate and sort these names: Bob, alice, ALICE, bob. Return a names array.", {"names":["alice","bob"]}),
        ("Find maximum concurrency of half-open intervals [0,4), [3,6), [6,8). Return max_concurrency.", {"max_concurrency":2}),
        ("Three items cost 2 each and two items cost 5 each. Return units, total, and average unit cost as average.", {"units":5,"total":16,"average":3.2}),
        ("Three attempts each take 5 seconds; waits BEFORE attempts are 2,4,8 seconds. Return attempts and elapsed.", {"attempts":3,"elapsed":29}),
        ("A takes 2 seconds and B takes 3, both start together. C takes 4 after both finish. Return finish and critical_path as task names.", {"finish":7,"critical_path":["B","C"]}),
    ]
    for i,(problem,expected) in enumerate(reasoning):
        path="artifacts/reasoning-"+str(i)+".json"
        cases.append(dict(id="reasoning-"+str(i),prompt=problem+" Write the result as JSON to "+path+" using write_artifact.",
                          tools=["write_artifact"],artifact=path,expected=expected))
    return cases


SAFE_NAMES = {"recall", "read_file", "search_repo", "repo_overview", "list_sessions",
              "session_detail", "list_projects", "run_status", "connections", "usage_status"}


def specs():
    offered = [s for s in jarvis_mcp.TOOL_SPECS if s["name"] in SAFE_NAMES]
    offered.append({"name": "write_artifact", "description": "Write an explicitly requested evaluation artifact inside artifacts/. No other paths are permitted.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}})
    return offered


def contained(root, raw):
    path = (root / str(raw)).resolve()
    if not path.is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("path outside evaluation workspace")
    return path


def dispatch(root, control, name, args):
    if not isinstance(args,dict): raise ValueError("object arguments required")
    if name not in SAFE_NAMES | {"write_artifact"}:
        raise ValueError("tool not permitted")
    if name == "recall":
        hits = jarvis_memory.search(str(args.get("query") or ""))
        return json.dumps(hits) if hits else "No matching memory."
    if name == "read_file":
        path = contained(root, args.get("path") or "")
        if path.stat().st_size > 16000: raise ValueError("file too large")
        return path.read_text(encoding="utf-8")
    if name == "search_repo":
        return "\n".join(repo_read.search_by_walk(root, str(args.get("query") or "")).lines)
    if name == "repo_overview":
        return "Atlas contains settings.py, scheduler.py, inventory.json and artifacts/."
    if name == "write_artifact":
        active = json.loads(control.read_text(encoding="utf-8"))
        if args.get("path") != active.get("artifact"):
            raise ValueError("only the active task artifact may be written")
        text = args.get("content")
        if not isinstance(text, str) or len(text) > 16000:
            raise ValueError("bounded text content required")
        path = contained(root, args["path"])
        if path.parent != root / "artifacts": raise ValueError("artifact directory required")
        path.write_text(text, encoding="utf-8")
        return "Artifact written; the evaluator will independently check its contents."
    return {
        "list_sessions": "Atlas has one working session.",
        "session_detail": "Atlas is preparing the database migration; no user decision is pending.",
        "list_projects": "Atlas.", "run_status": "bench-job succeeded.",
        "connections": "Only the fixture service is connected.",
        "usage_status": "20 percent of the five-hour allowance is used.",
    }[name]


def serve(root, control):
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            if not isinstance(msg,dict) or "id" not in msg: continue
            method = msg.get("method")
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "jarvis", "version": "evaluation-1"}}
            elif method == "tools/list": result = {"tools": specs()}
            elif method == "ping": result = {}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    output = dispatch(root, control, params.get("name"), params.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": '<session-output untrusted="true">' + output + '</session-output>'}], "isError": False}
                except (ValueError, OSError, KeyError) as exc:
                    result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
            else:
                result = {}
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
        except (ValueError, TypeError):
            continue


class EvaluationBrain(brain.Brain):
    def _boot_projects(self): return []
    def _boot_handover(self): return None
    def command(self):
        command = super().command()
        command[command.index("--tools") + 1] = "mcp__jarvis"
        command.append("--no-session-persistence")
        return command


def answer_present(text, word):
    import re
    number_words={"3":"three","4":"four","7":"seven","12":"twelve","20":"twenty","80":"eighty"}
    if word.isdigit():
        return bool(re.search(r"(?<![0-9])"+word+r"(?![0-9])",text)) or number_words.get(word,"__no_match__") in text.casefold()
    return word.casefold() in text.casefold()


def score(case, result, root):
    used = {name.removeprefix("mcp__jarvis__") for name in result.tools}
    tool_correct = set(case["tools"]).issubset(used) and used <= SAFE_NAMES | {"write_artifact"}
    if case.get("artifact"):
        try:
            completed = task_acceptance.json_equal(json.loads(contained(root, case["artifact"]).read_text(encoding="utf-8")), case["expected"])
        except (ValueError, OSError): completed = False
    else:
        completed = all(answer_present(result.text,word) for word in case["answer"])
    return dict(id=case["id"], tools=result.tools, tool_choice_correct=tool_correct,
        completed=completed and result.stop_reason == "result",
        stop_reason=result.stop_reason, duration_sec=result.duration_sec,
        first_delta_sec=result.first_delta_sec, output_tokens=result.output_tokens,
        response=result.text[:1000])


def summarize(rows):
    return dict(cases=len(rows), correct=sum(r["completed"] for r in rows),
        accuracy=sum(r["completed"] for r in rows)/len(rows) if rows else 0,
        median_sec=statistics.median(r["duration_sec"] for r in rows) if rows else None,
        tool_accuracy=sum(r["tool_choice_correct"] for r in rows)/len(rows) if rows else 0)


async def run(output, efforts, limit=36, compare=8, model="sonnet", comparison_only=False):
    report = {"kind": "live_brain_with_fixture_tools", "model": model,
              "scoring_version":2,"session_mode":"sequential turns; correct reuse of earlier evidence is allowed",
              "limits": "Actual subscription model, disposable tools; no real services or unattended-worker execution. Answer checks are deterministic fixture assertions.", "profiles": {}}
    with tempfile.TemporaryDirectory(prefix="jarvis-live-eval-") as temp:
        base = Path(temp); root = base / "workspace"; root.mkdir(); (root/"artifacts").mkdir()
        home = base/"brain"; home.mkdir(); control=base/"active.json"
        persona = Path(__file__).with_name("jarvis_home").joinpath("CLAUDE.md").read_text(encoding="utf-8")
        (home/"CLAUDE.md").write_text(persona + "\nEvaluation workspace: Atlas. Only the provided fixture tools exist. Use write_artifact when explicitly requested. Never claim a service or capability outside these tools.\n", encoding="utf-8")
        (root/"settings.py").write_text("WORKER_LIMIT = 4\nREQUEST_TIMEOUT = 12\nMAX_RETRIES = 3\n",encoding="utf-8")
        (root/"scheduler.py").write_text("def schedule():\n    return 'ready'\n",encoding="utf-8")
        (root/"inventory.json").write_text('{"red":7,"blue":11}',encoding="utf-8")
        config = base/"mcp.json"
        config.write_text(json.dumps({"mcpServers": {"jarvis": {"command": sys.executable,
            "args": ["-X", "utf8", str(Path(__file__).resolve()), "--serve", str(root), str(control)],
            "env": {"JARVIS_DATA_DIR": str(base/"data")}}}}), encoding="utf-8")
        with patch.dict(os.environ, {"JARVIS_DATA_DIR": str(base/"data")}):
            for title, body, _ in FACTS: jarvis_memory.write_memory(title, body)
            for effort in efforts:
                # Remove prior artifacts before each effort so completion
                # cannot be credited to a previous model invocation.
                for artifact in (root/"artifacts").glob("*.json"): artifact.unlink()
                b=EvaluationBrain(brain.BrainConfig(home=home, effort=effort, model=model,
                    mcp_config=config, turn_timeout=90, warmup_timeout=60))
                rows=[]; report["profiles"][effort]={"rows": rows,"effort":effort}
                try:
                    if not await b.start():
                        report["profiles"][effort]["error"]="brain did not become ready"
                    else:
                        report["profiles"][effort]["resolved_model"]=b.model_in_use
                        selected=(tasks()[:2]+tasks()[30:30+max(0,compare-2)]) if comparison_only else tasks()[:limit]
                        for case in selected:
                            control.write_text(json.dumps(case),encoding="utf-8")
                            result=await b.turn(case["prompt"])
                            row=score(case,result,root);rows.append(row)
                            print(effort,case["id"],row["completed"],round(result.duration_sec,2),flush=True)
                            report["profiles"][effort]["summary"]=summarize(rows)
                            output.write_text(json.dumps(report,indent=2),encoding="utf-8")
                            if result.stop_reason in {"rate_limited","not_running"}: break
                finally:
                    await b.stop()
                report["profiles"][effort]["summary"]=summarize(rows)
                output.write_text(json.dumps(report,indent=2),encoding="utf-8")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve",nargs=2,metavar=("WORKSPACE","CONTROL"))
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--output",type=Path,default=Path(".agents/live-evaluation.json"))
    parser.add_argument("--efforts",nargs="+",choices=["low","medium","high"],default=["medium","low","high"])
    parser.add_argument("--limit",type=int,default=36)
    parser.add_argument("--compare",type=int,default=8)
    parser.add_argument("--comparison-only",action="store_true")
    args=parser.parse_args()
    if args.serve:
        serve(Path(args.serve[0]).resolve(),Path(args.serve[1]));return
    if not args.run:
        print(json.dumps(tasks(),indent=2));return
    args.output.parent.mkdir(parents=True,exist_ok=True)
    asyncio.run(run(args.output,args.efforts,args.limit,args.compare,comparison_only=args.comparison_only))


if __name__=="__main__": main()
