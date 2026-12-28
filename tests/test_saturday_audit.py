import asyncio
import subprocess
from datetime import date, datetime

import pytest

import saturday_audit as sa


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


def _repo(path):
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_due_saturday_from_the_audit_time_and_all_sunday(monkeypatch):
    monkeypatch.setenv("JARVIS_SATURDAY_AUDIT_AT", "07:00")
    assert sa.saturday_of(datetime(2027, 1, 2, 6, 59)) is None          # Saturday, too early
    assert sa.saturday_of(datetime(2027, 1, 2, 7, 0)) == date(2027, 1, 2)
    assert sa.saturday_of(datetime(2027, 1, 3, 23, 0)) == date(2027, 1, 2)  # Sunday catch-up
    assert sa.saturday_of(datetime(2027, 1, 4, 9, 0)) is None           # Monday
    assert sa.next_session(date(2027, 1, 2)) == date(2027, 1, 4)


def test_registry_fleet_then_standalone_skip_and_dedupe(data):
    (sa.root() / "bots.json").write_text(
        '{"bots": [{"name": "gapnews", "path": "C:/gapnews", "focus": "premarket"},'
        ' {"name": "mom", "path": "C:/MOM"}, {"name": "tqqq", "path": "C:/TQQQ"}],'
        ' "skip": ["tqqq", "hqc"]}', encoding="utf-8")
    got = sa.registry({"mom": "C:/ME/mom", "hqc": "C:/ME/hqc"})
    assert [(b["name"], b["path"], b["fleet"]) for b in got] == [
        ("mom", "C:/ME/mom", True), ("gapnews", "C:/gapnews", False)]
    assert got[1]["focus"] == "premarket"


def test_in_git_refuses_plain_folders_home_and_roots(tmp_path):
    assert sa.in_git(str(_repo(tmp_path / "bot")))
    (tmp_path / "plain").mkdir()
    assert not sa.in_git(str(tmp_path / "plain"))
    assert not sa.in_git(str(tmp_path.anchor))


def test_brief_carries_the_rules_inbox_and_report_path(data):
    bot = {"name": "gapnews", "path": "C:/gapnews", "focus": "the gapper bot", "fleet": False}
    text = sa.brief(bot, date(2027, 1, 2), "- WIMI stop slip", "(none)")
    assert "WIMI stop slip" in text and "the gapper bot" in text
    assert "2027-01-04" in text                                  # next session
    assert "jarvis-audit: gapnews:" in text
    assert "Never push" in text and "Never recommend or carry out retiring" in text
    assert "BOTH the development" in text and "forward sample restarts" in text
    assert str(sa.report_path("gapnews", date(2027, 1, 2))) in text


def test_week_runs_one_bot_at_a_time_then_summarizes(data):
    a, b = _repo(data / "a"), _repo(data / "b")
    (sa.root() / "inbox").mkdir()
    (sa.root() / "inbox" / "a.md").write_text("- issue for a", encoding="utf-8")
    spawned, status, posted = [], {}, []

    async def spawn(prompt, name, path):
        spawned.append((name, path, prompt))
        return f"run{len(spawned)}"

    async def post(line):
        posted.append(line)

    audit = sa.SaturdayAudit(spawn, run_status=lambda rid: status.get(rid), post=post,
                             registry_fn=lambda: [
                                 {"name": "a", "path": str(a), "focus": "", "fleet": False},
                                 {"name": "b", "path": str(b), "focus": "", "fleet": False},
                                 {"name": "nogit", "path": str(data), "focus": "", "fleet": False}],
                             evidence_fn=lambda bot: "(ev)")
    sat = datetime(2027, 1, 2, 8, 0)
    run = lambda: asyncio.run(audit.tick(sat))

    assert run() == "" and [s[0] for s in spawned] == ["audit a"]   # nogit never queued
    assert "issue for a" in spawned[0][2]
    assert not (sa.root() / "inbox" / "a.md").exists()              # filed with the week
    assert (sa.root() / "2027-01-02" / "a.inbox.md").exists()
    run()
    assert len(spawned) == 1                                        # a still running
    status["run1"] = "succeeded"
    sa.report_path("a", date(2027, 1, 2)).write_text("a report", encoding="utf-8")
    run()
    assert [s[0] for s in spawned] == ["audit a", "audit b"]
    status["run2"] = "failed"
    line = run()
    assert "1 of 2 bots reported" in line and posted == [line]
    summary = (sa.root() / "2027-01-02" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "a report" in summary and "No report written (run run2: failed)" in summary
    assert run() == ""                                              # once a week
    assert asyncio.run(audit.tick(datetime(2027, 1, 3, 9, 0))) == ""   # Sunday: same week
    assert len(spawned) == 2

    again = sa.SaturdayAudit(spawn, run_status=lambda rid: None)     # state survives a restart
    assert again.status()["summary"].endswith("SUMMARY.md")


def test_a_run_that_fails_to_start_is_recorded_and_the_queue_moves_on(data):
    a = _repo(data / "a")

    async def spawn(prompt, name, path):
        raise RuntimeError("no slot")

    audit = sa.SaturdayAudit(spawn, run_status=lambda rid: None,
                             registry_fn=lambda: [{"name": "a", "path": str(a), "focus": "",
                                                   "fleet": False}],
                             evidence_fn=lambda bot: "")
    sat = datetime(2027, 1, 2, 8, 0)
    asyncio.run(audit.tick(sat))
    assert audit.state["done"][0]["status"].startswith("not started")
    assert "0 of 1" in asyncio.run(audit.tick(sat))


def test_bots_not_reached_by_monday_are_not_started(data):
    a, b = _repo(data / "a"), _repo(data / "b")
    spawned = []

    async def spawn(prompt, name, path):
        spawned.append(name)
        return "run1"

    audit = sa.SaturdayAudit(spawn, run_status=lambda rid: "succeeded",
                             registry_fn=lambda: [
                                 {"name": "a", "path": str(a), "focus": "", "fleet": False},
                                 {"name": "b", "path": str(b), "focus": "", "fleet": False}],
                             evidence_fn=lambda bot: "")
    asyncio.run(audit.tick(datetime(2027, 1, 3, 23, 50)))            # Sunday night: a starts
    line = asyncio.run(audit.tick(datetime(2027, 1, 4, 6, 0)))       # Monday: b never starts
    assert spawned == ["audit a"] and "0 of 2" in line
    assert ("b", "not reached before the week began") in audit.status()["done"]
