"""JARVIS editing code himself (edit_file / write_file), the gate setting,
and auto_improve's queue."""
import asyncio
import importlib

import pytest


@pytest.fixture
def ready(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    import data_paths
    importlib.reload(data_paths)
    import run_store
    importlib.reload(run_store)
    import server as server_module
    importlib.reload(server_module)
    run_store.init_db()
    project = tmp_path / "chitauri"
    (project / "src").mkdir(parents=True)
    (project / "src" / "rate.py").write_bytes(b"RATE = 0.12\r\nNAME = 'x'\r\n")
    (project / ".env").write_text("API_KEY=secret\n")
    monkeypatch.setattr(server_module, "cached_projects",
                        [{"name": "chitauri", "path": str(project)}])
    return server_module, project


@pytest.mark.asyncio
async def test_edit_file_replaces_one_passage_keeping_line_endings(ready):
    server, project = ready
    out = await server.tool_edit_file({"project": "chitauri", "path": "src/rate.py",
                                       "old_text": "RATE = 0.12\nNAME",
                                       "new_text": "RATE = 0.15\nNAME"})
    assert out.startswith("Edited")
    assert (project / "src" / "rate.py").read_bytes() == b"RATE = 0.15\r\nNAME = 'x'\r\n"


@pytest.mark.asyncio
async def test_edit_file_refuses_missing_text(ready):
    server, project = ready
    out = await server.tool_edit_file({"project": "chitauri", "path": "src/rate.py",
                                       "old_text": "nope", "new_text": "x"})
    assert "isn't in" in out


@pytest.mark.asyncio
async def test_write_file_creates_and_stays_inside_the_project(ready):
    server, project = ready
    out = await server.tool_write_file({"project": "chitauri", "path": "src/new.py",
                                        "content": "X = 1\n"})
    assert out.startswith("Created")
    assert (project / "src" / "new.py").read_text() == "X = 1\n"
    outside = await server.tool_write_file({"project": "chitauri", "path": "../evil.py",
                                            "content": "x"})
    assert not (project.parent / "evil.py").exists() and "Created" not in outside
    env = await server.tool_write_file({"project": "chitauri", "path": ".env",
                                        "content": "x"})
    assert (project / ".env").read_text() == "API_KEY=secret\n" and "Created" not in env


def test_edit_tools_are_registered_everywhere(ready):
    server, _ = ready
    import brain
    import jarvis_mcp
    for name in ("edit_file", "write_file"):
        assert name in server.TOOL_HANDLERS and name in server.ACTING_TOOLS
        assert f"mcp__jarvis__{name}" in brain.ALLOWED_TOOLS
        assert name in {t["name"] for t in jarvis_mcp.TOOL_SPECS}


def test_untrusted_gate_off_lets_code_tools_through(ready, monkeypatch):
    server, _ = ready
    monkeypatch.setenv("JARVIS_UNTRUSTED_GATE", "0")
    assert server._untrusted_content_refusal("edit_file", True, "a web page") is None
    # Memory writers keep their gate regardless.
    assert server._untrusted_content_refusal("remember", True, "a web page")
    monkeypatch.setenv("JARVIS_UNTRUSTED_GATE", "1")
    assert server._untrusted_content_refusal("edit_file", True, "a web page")


# --- auto_improve ----------------------------------------------------------

@pytest.mark.asyncio
async def test_auto_improver_respects_hourly_limit_and_never_repeats(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    import auto_improve
    started = []

    async def spawn(prompt, name, path):
        started.append((name, prompt))
        return f"run-{len(started)}"

    (tmp_path / ".git").mkdir()
    imp = auto_improve.AutoImprover(spawn, per_hour=2, concurrent=5)
    for i in range(4):
        assert imp.submit(f"k{i}", f"task {i}", "proj", str(tmp_path), "do it")
    assert not imp.submit("k0", "dup", "proj", str(tmp_path), "do it")
    assert await imp.step() == 2
    assert await imp.step() == 0            # hourly limit reached
    again = auto_improve.AutoImprover(spawn)
    assert not again.submit("k0", "after restart", "proj", str(tmp_path), "x")


@pytest.mark.asyncio
async def test_bot_weakness_brief_carries_the_fleet_rules(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    import auto_improve
    prompts = []

    async def spawn(prompt, name, path):
        prompts.append(prompt)
        return "r"

    (tmp_path / ".git").mkdir()
    imp = auto_improve.AutoImprover(spawn, per_hour=5, concurrent=1)
    assert imp.submit_weakness("mom", {"kind": "churn", "detail": "40 round trips"},
                               str(tmp_path), "hold longer", "Functions: enter()")
    await imp.step()
    assert "PAPER" in prompts[0] and "Never modify the paper" in prompts[0]
    assert "jarvis-auto:" in prompts[0] and "Never push" in prompts[0]


@pytest.mark.asyncio
async def test_lesson_goes_to_the_best_matching_project(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    import auto_improve
    a, b = tmp_path / "web", tmp_path / "bots"
    for d in (a, b):
        (d / ".git").mkdir(parents=True)
    seen = []

    async def spawn(prompt, name, path):
        seen.append(name)
        return "r"

    imp = auto_improve.AutoImprover(spawn, per_hour=5, concurrent=1)
    lesson = {"id": 7, "title": "Cache pytest fixtures", "body": "python pytest speed",
              "applies_to": "python, pytest"}
    assert imp.submit_lesson(lesson, [("web", str(a), "react css frontend"),
                                      ("bots", str(b), "python pytest trading bots")])
    await imp.step()
    assert seen == ["bots"]


def test_auto_improver_only_works_in_git_repos_and_never_home(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    import auto_improve
    from pathlib import Path

    async def spawn(prompt, name, path):
        return "r"

    imp = auto_improve.AutoImprover(spawn, per_hour=5, concurrent=1)
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not imp.submit("a", "t", "plain", str(plain), "x")        # no .git
    home = tmp_path / "home"
    (home / ".git").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert not imp.submit("b", "t", "home", str(home), "x")          # the home folder
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert imp.submit("c", "t", "repo", str(repo), "x")
