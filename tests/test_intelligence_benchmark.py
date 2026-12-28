import math
import pytest
import intelligence_benchmark as bench


def test_component_benchmark_is_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "live"))
    report = bench.component_benchmark()
    assert report["passed"] == report["total"]
    assert not (tmp_path / "live").exists()


def test_missing_traces_cannot_score_as_success():
    result = bench.evaluate_traces([])
    assert result["completion_accuracy"] == 0
    assert result["tool_choice_accuracy"] == 0
    assert result["latency_p95_sec"] is None


def trace(case, **updates):
    result = dict(id=case["id"], tools=case["tools"], completed=True,
                  verified=True, duration_sec=1.25)
    return dict(result, **updates)


def test_scores_observed_traces_and_requires_verification():
    traces = [trace(case) for case in bench.TASKS]
    traces[-1]["verified"] = False
    report = bench.evaluate_traces(traces)
    assert report["tool_choice_accuracy"] == 1
    assert report["completion_accuracy"] < 1
    assert report["latency_p95_sec"] == 1.25


def test_unnecessary_tools_are_not_correct():
    report = bench.evaluate_traces([trace(bench.TASKS[0], tools=["list_sessions", "spawn_run"])])
    assert report["tool_choice_accuracy"] == 0


@pytest.mark.parametrize("duration", [-1, math.inf, math.nan, True])
def test_invalid_latencies_rejected(duration):
    with pytest.raises(ValueError):
        bench.evaluate_traces([trace(bench.TASKS[0], duration_sec=duration)])


def test_duplicate_cases_rejected():
    item = trace(bench.TASKS[0])
    with pytest.raises(ValueError):
        bench.evaluate_traces([item, item])
