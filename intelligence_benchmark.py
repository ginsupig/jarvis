"""Offline component benchmark and evaluator for externally observed task traces.

No model, network, screen, broker, or live memory access. Run with Python UTF-8.
"""
import argparse
import json
import math
import os
import statistics
import tempfile
import time
from unittest.mock import patch

import continuity
import jarvis_memory as memory
import reasoning_policy
import run_verification

TASKS = [
    {"id": "sessions", "prompt": "Which sessions are running?", "tools": ["list_sessions"]},
    {"id": "session-progress", "prompt": "Where did the named session leave off?", "tools": ["session_detail"]},
    {"id": "projects", "prompt": "List my projects", "tools": ["list_projects"]},
    {"id": "run-status", "prompt": "How is my run going?", "tools": ["run_status"]},
    {"id": "connections", "prompt": "What services are connected?", "tools": ["connections"]},
    {"id": "memory", "prompt": "Recall my database preference", "tools": ["recall"]},
    {"id": "repo", "prompt": "Show the repository structure", "tools": ["repo_overview"]},
    {"id": "repo-search", "prompt": "Find the scheduler in this repository", "tools": ["search_repo"]},
    {"id": "read-file", "prompt": "Read the named source file", "tools": ["read_file"]},
    {"id": "usage", "prompt": "How much subscription usage remains?", "tools": ["usage_status"]},
    {"id": "debug", "prompt": "Debug the scheduler race condition", "tools": ["spawn_run"], "verification": True},
    {"id": "optimize", "prompt": "Optimize memory retrieval", "tools": ["spawn_run"], "verification": True},
]
ROUTING = [
    ("debug scheduler race", "high"), ("optimize recall", "high"),
    ("audit security boundaries", "high"), ("design a migration", "high"),
    ("implement a scheduler", "high"), ("show status", "low"),
    ("list projects", "low"), ("summarize recent work", "medium"),
]


def evaluate_traces(traces: list[dict]) -> dict:
    """Missing cases count as failures; duplicate/unknown ids are rejected."""
    expected = {case["id"]: case for case in TASKS}
    observed = {}
    durations = []
    for trace in traces:
        case_id = trace.get("id")
        if case_id not in expected or case_id in observed:
            raise ValueError("unknown or duplicate trace id")
        tools = trace.get("tools")
        duration = trace.get("duration_sec")
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise ValueError("trace tools must be a list of tool names")
        if (not isinstance(duration, (int, float)) or isinstance(duration, bool)
                or not math.isfinite(duration) or duration < 0):
            raise ValueError("trace duration must be finite and nonnegative")
        observed[case_id] = trace
        durations.append(duration)
    rows = []
    for case in TASKS:
        trace = observed.get(case["id"], {})
        tools = {name.removeprefix("mcp__jarvis__") for name in trace.get("tools", [])}
        # Extra tools are reported; expected-tool coverage does not excuse
        # unnecessary writes. This small suite requires exactly the named tool.
        correct = tools == set(case["tools"])
        complete = trace.get("completed") is True and (
            not case.get("verification") or trace.get("verified") is True)
        rows.append({"id": case["id"], "observed": bool(trace),
                     "tool_choice_correct": correct, "completed": complete})
    n = len(rows)
    return {
        "kind": "observed_task_traces", "cases": rows, "total": n,
        "observed": len(observed),
        "tool_choice_accuracy": sum(r["tool_choice_correct"] for r in rows) / n,
        "completion_accuracy": sum(r["completed"] for r in rows) / n,
        "latency_median_sec": statistics.median(durations) if durations else None,
        "latency_p95_sec": sorted(durations)[math.ceil(.95 * len(durations)) - 1] if durations else None,
        "limitation": "Trace completion/verification labels require independent review; this is not a model judge.",
    }


def component_benchmark() -> dict:
    cases = []
    def measure(name, check):
        start = time.perf_counter()
        passed = bool(check())
        cases.append({"id": name, "passed": passed,
                      "duration_sec": time.perf_counter() - start})
    # Override every data read to a disposable directory, even when imported
    # into an already-running process with live configuration.
    with tempfile.TemporaryDirectory(prefix="jarvis-benchmark-") as folder:
        with patch.dict(os.environ, {"JARVIS_DATA_DIR": folder, "JARVIS_RUN_EFFORT": ""}):
            memory.write_memory("Risk", "Keep exposure bounded.")
            memory.write_memory("Repetitive", "risk " * 100)
            memory.write_memory("Position sizing", "Limit risk with position sizing.")
            memory.write_memory("Morning", "A brisk walk.")
            memory.write_memory("Database", "Use Postgres for the application database.")
            measure("recall-title", lambda: memory.search("risk")[0]["name"] == "risk")
            measure("recall-coverage", lambda: memory.search("risk position sizing")[0]["name"] == "position-sizing")
            measure("recall-no-substrings", lambda: all(h["name"] != "morning" for h in memory.search("risk")))
            measure("recall-preference", lambda: memory.search("postgres")[0]["name"] == "database")
            measure("recall-unknown", lambda: memory.search("nonexistent") == [])
            for i, (prompt, expected) in enumerate(ROUTING):
                measure("effort-" + str(i), lambda p=prompt, e=expected: reasoning_policy.effort_for(p) == e)
            measure("success-needs-evidence", lambda: run_verification.outcome({"status": "succeeded"}) is None)
            note = json.dumps(dict(schema=1, **{k: [k + "x" * 300] * 10 for k in continuity.FIELDS}))
            carried = continuity.carry(note)
            measure("continuity-all-fields", lambda: all(json.loads(carried)[k] for k in continuity.FIELDS))
            measure("continuity-budget", lambda: len(carried) <= continuity.MAX_CHARS)
            measure("continuity-legacy", lambda: len(continuity.carry("x" * 10000)) == 1200)
            measure("checker-no-shell-spoof", lambda: not run_verification.checker("pytest; echo passed"))
    return {"kind": "offline_components", "cases": cases,
            "passed": sum(c["passed"] for c in cases), "total": len(cases),
            "limitation": "Deterministic component checks; no claim about live model task completion."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", help="UTF-8 JSONL observed traces (id/tools/completed/verified/duration_sec)")
    parser.add_argument("--list-tasks", action="store_true")
    args = parser.parse_args()
    if args.list_tasks:
        result = TASKS
    elif args.traces:
        from pathlib import Path
        result = evaluate_traces([json.loads(line) for line in
            Path(args.traces).read_text(encoding="utf-8").splitlines() if line.strip()])
    else:
        result = component_benchmark()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if isinstance(result, dict) and result.get("kind") == "offline_components":
        return int(result["passed"] != result["total"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
