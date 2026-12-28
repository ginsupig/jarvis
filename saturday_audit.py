"""JARVIS leading the Saturday self-audit of every paper bot.

Once a week (Saturday from `JARVIS_SATURDAY_AUDIT_AT`, default 07:00 local
time; Sunday as a catch-up if JARVIS was down all Saturday) JARVIS queues one
unattended Claude Code run per bot, one at a time:

    bots       every MegaEmpire runtime (bot_audit.bot_dirs()) plus the
               standalone bots in `<data>/saturday_audit/bots.json`
               ([{"name", "path", "focus"}]; "skip": [names] leaves any out)
    inbox      issues and ideas collected during the week for a bot, one
               markdown file each: `<data>/saturday_audit/inbox/<name>.md`.
               Handed to that bot's run, then moved into the week's folder
    each run   reviews the week (logs, state, fills, the inbox, bot_audit's
               evidence), backtests candidate changes, commits each change
               that passes as one `jarvis-audit:` commit on the branch the
               bot runs from (never pushed) and writes its report to
               `<data>/saturday_audit/<saturday>/<name>.md`: findings,
               changes, backtest before/after, what each change should do in
               the next session and how to revert it
    summary    once every run has ended: `<data>/saturday_audit/<saturday>/
               SUMMARY.md` (every report, in order) and one posted line

The user chose (2026-12-27) the whole fleet, that any rule that backtests
better may change (pre-registered ones too, logged as an amendment that
restarts the forward test), and that changes go live on the bot's branch
once tests and backtests pass. Every run is spent from the user's Claude
subscription. `JARVIS_SATURDAY_AUDIT=0` turns it off.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Awaitable, Callable, Optional

import data_paths

log = logging.getLogger("jarvis.saturday_audit")

ORIGIN = "saturday-audit"
DEFAULT_AT = "07:00"

BRIEF = """Saturday self-audit of the paper trading bot "{name}" (JARVIS started this run on
its own; nobody is watching to answer questions). Today is {today}; the market is closed.
Work in {path}.{focus}

Goal: find what made this bot lose money or miss trades this week, fix it, fine-tune what a
backtest shows is better, and say what the changes should do in the next session ({next_day}).

1. Review the week ({week_from} to {today}). Read the bot's code first, then its logs, state files,
   trade records and account history (read-only API calls only), and its README / PREREGISTRATION /
   AUDIT notes. Check the five audit areas: execution (orders, fills, slippage vs the backtest's
   cost model), sizing, stops and exits, data feeds (delays, gaps, errors), and backtest-vs-live
   parity (would the backtest have taken the same trades at the same prices this week?).
2. Issues collected during the week for this bot:
{inbox}
3. Evidence from the fleet's completed trades:
{evidence}
4. Fix every defect you can prove (a bug, a crash, a missed or wrong order, a parity gap): add a
   test that fails before and passes after.
5. Strategy or parameter changes: allowed for any rule, including pre-registered ones, ONLY when a
   backtest shows the change is better than the current rules after costs, on BOTH the development
   period and a later out-of-sample period, with the same data and cost model as the bot's existing
   backtest. Try at most 5 variants per idea and report every one you tried, not just the best.
   Do not tune on this week's paper trades alone: a few weeks of paper results are too few to judge
   (a newly started bot needs time). If the bot has no backtest that matches its live rules, change
   no strategy rule; say what backtest it needs. If you change a pre-registered rule, add a dated
   entry to that pre-registration's change log saying what changed, the backtest numbers, and that
   the forward sample restarts on {next_day}.
6. Never recommend or carry out retiring the bot. If nothing fixable is found, say so.
7. Tests: run the project's tests before and after each change. If they fail after a change, undo
   that change completely. Commit each passing change on its own as one git commit on the current
   branch (the branch the live bot runs from), message starting "jarvis-audit: {name}:", saying what
   and why. Leave anyone else's uncommitted changes uncommitted and out of your commits.
8. Never push, never rewrite history, never place, cancel or change orders, never start, stop or
   restart a running bot or service, never touch .env files, keys, credentials, the paper guard or
   account settings. Paper accounts only.
9. Write your report to {report} (create the folder if needed) in markdown, with these sections:
   - Week: trades, P&L, anything that went wrong
   - Findings: each issue, its cause, and evidence (file:line, log lines, numbers)
   - Changes: each commit (hash and message), with backtest numbers before and after (n, mean per
     trade after costs, t-stat, win rate, max drawdown) for development and out-of-sample periods
   - Tried and rejected: variants that did not beat the current rules, with their numbers
   - Next session: what each change should do on {next_day} (e.g. fewer stop overshoots, more
     fills, different symbols), what to watch, and how to check it
   - Revert: `git revert <hash>` for each commit
   - For next week: open questions and ideas you could not settle
   If you changed nothing, the report says why. Finish with the report written.
"""


def enabled_from_env() -> bool:
    return os.getenv("JARVIS_SATURDAY_AUDIT", "1").strip().lower() not in {"0", "false", "no", "off"}


def audit_at() -> time:
    raw = os.getenv("JARVIS_SATURDAY_AUDIT_AT", DEFAULT_AT).strip()
    try:
        hh, mm = raw.split(":", 1)
        return time(int(hh), int(mm))
    except (ValueError, TypeError):
        return time(7, 0)


def root() -> Path:
    path = data_paths.data_dir() / "saturday_audit"
    path.mkdir(parents=True, exist_ok=True)
    return path


def saturday_of(now: datetime) -> Optional[date]:
    """The Saturday this moment audits, or None when no audit is due yet.

    Saturday from the audit time on; all of Sunday as a catch-up."""
    d = now.date()
    if d.weekday() == 5 and now.time() >= audit_at():
        return d
    if d.weekday() == 6:
        return d - timedelta(days=1)
    return None


def next_session(saturday: date) -> date:
    return saturday + timedelta(days=2)          # Monday; a holiday shifts it, the run checks


def in_git(path: str) -> bool:
    """A git work tree, and never the home folder or a drive root."""
    try:
        p = Path(path).resolve()
    except OSError:
        return False
    if not p.is_dir() or p == Path.home().resolve() or p.parent == p:
        return False
    try:
        out = subprocess.run(["git", "-C", str(p), "rev-parse", "--is-inside-work-tree"],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and out.stdout.strip() == "true"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _fleet_dirs() -> dict[str, Path]:
    try:
        import bot_audit
        return bot_audit.bot_dirs()
    except Exception:
        log.warning("fleet bot folders unavailable", exc_info=True)
        return {}


def _fleet_sources() -> dict[str, str]:
    """Each fleet bot's source repo, from MegaEmpire's paper_runtimes.json."""
    path = os.getenv("JARVIS_FLEET_RUNTIMES", "C:/MegaEmpire/config/paper_runtimes.json")
    got = _read_json(Path(path), {})
    runtimes = got.get("runtimes", got) if isinstance(got, dict) else {}
    if not isinstance(runtimes, dict):
        return {}
    return {k: str(v.get("source") or "") for k, v in runtimes.items() if isinstance(v, dict)}


def registry(fleet_dirs: Optional[dict] = None) -> list[dict]:
    """Every bot to audit: [{"name", "path", "focus", "fleet"}], fleet bots first."""
    conf = _read_json(root() / "bots.json", {})
    if isinstance(conf, list):
        conf = {"bots": conf}
    skip = set(conf.get("skip") or [])
    fleet_dirs = _fleet_dirs() if fleet_dirs is None else fleet_dirs
    out, seen = [], set()
    sources = _fleet_sources()
    for name, path in fleet_dirs.items():
        if name not in skip:
            src = sources.get(name, "")
            focus = (f"the MegaEmpire fleet runs this copy; its source repo is {src}. Make the changes "
                     f"here, and list each commit in your report under 'Port to {src}' so the source "
                     f"repo can be brought level.") if src else ""
            out.append({"name": name, "path": str(path), "focus": focus, "fleet": True})
            seen.add(name)
    for bot in conf.get("bots") or []:
        name = str(bot.get("name") or "").strip()
        if not name or name in seen or name in skip or not bot.get("path"):
            continue
        out.append({"name": name, "path": str(bot["path"]), "focus": str(bot.get("focus") or ""),
                    "fleet": False})
        seen.add(name)
    return out


def inbox_text(name: str) -> str:
    path = root() / "inbox" / f"{name}.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    return text or "(none collected this week)"


def file_inbox(name: str, saturday: date) -> None:
    """Move a bot's inbox into the week's folder once its run has been handed it."""
    src = root() / "inbox" / f"{name}.md"
    if src.exists():
        dst = root() / saturday.isoformat() / f"{name}.inbox.md"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))


def evidence_text(bot: dict) -> str:
    if not bot.get("fleet"):
        return "(not a MegaEmpire fleet bot: read its own logs and trade records)"
    try:
        import bot_audit
        return bot_audit.describe(bot["name"])
    except Exception as e:
        return f"(fleet evidence unavailable: {type(e).__name__})"


def report_path(name: str, saturday: date) -> Path:
    return root() / saturday.isoformat() / f"{name}.md"


def _indent(text: str) -> str:
    return "\n".join("   " + line if line else "" for line in text.splitlines())


def brief(bot: dict, saturday: date, inbox: str, evidence: str) -> str:
    focus = f"\nScope: {bot['focus']}" if bot.get("focus") else ""
    return BRIEF.format(name=bot["name"], path=bot["path"], focus=focus, today=saturday.isoformat(),
                        week_from=(saturday - timedelta(days=5)).isoformat(),
                        next_day=next_session(saturday).isoformat(), inbox=_indent(inbox),
                        evidence=_indent(evidence), report=report_path(bot["name"], saturday))


def summarize(saturday: date, done: list[dict]) -> tuple[Path, str]:
    """SUMMARY.md from every bot's report, and the one line to post."""
    parts = [f"# Saturday audit {saturday.isoformat()}\n"]
    wrote = 0
    for item in done:
        rp = report_path(item["name"], saturday)
        try:
            body = rp.read_text(encoding="utf-8").strip()
            wrote += 1
        except OSError:
            body = f"_No report written (run {item.get('run_id') or '-'}: {item.get('status', '?')})._"
        parts.append(f"\n---\n\n## {item['name']}\n\n{body}\n")
    out = root() / saturday.isoformat() / "SUMMARY.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(parts), encoding="utf-8")
    line = (f"Saturday audit done: {wrote} of {len(done)} bots reported. "
            f"Summary in {out}.")
    return out, line


class SaturdayAudit:
    """The weekly queue. `tick()` is called from the server's slow loop."""

    def __init__(self, spawn: Callable[[str, str, str], Awaitable[str]], *,
                 run_status: Callable[[str], Optional[str]],
                 post: Optional[Callable[[str], Awaitable[None]]] = None,
                 registry_fn: Callable[[], list[dict]] = registry,
                 evidence_fn: Callable[[dict], str] = evidence_text):
        self._spawn = spawn                     # (prompt, name, path) -> run id
        self._status = run_status               # run id -> status, None while running
        self._post = post
        self._registry = registry_fn
        self._evidence = evidence_fn
        self.state = _read_json(self._state_path(), {})

    @staticmethod
    def _state_path() -> Path:
        return root() / "state.json"

    def _save(self) -> None:
        tmp = self._state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        os.replace(tmp, self._state_path())

    def begin(self, saturday: date) -> int:
        bots = [b for b in self._registry() if in_git(b["path"])]
        self.state = {"week": saturday.isoformat(), "queue": bots, "current": None, "done": [],
                      "summary": ""}
        self._save()
        return len(bots)

    async def tick(self, now: Optional[datetime] = None) -> str:
        """Start the week's audit when due, advance the queue one step. Returns a line to post."""
        now = now or datetime.now()
        saturday = saturday_of(now)
        if saturday and self.state.get("week") != saturday.isoformat():
            n = await asyncio.to_thread(self.begin, saturday)
            log.info("saturday audit %s: %d bots queued", saturday, n)
        week = self.state.get("week")
        if not week or self.state.get("summary"):
            return ""
        sat = date.fromisoformat(week)
        cur = self.state.get("current")
        if cur:
            status = self._status(cur["run_id"])
            if status is None:
                return ""                        # still running
            self.state["done"].append({**cur, "status": status})
            self.state["current"] = None
            self._save()
        if self.state["queue"] and saturday is None:
            # The weekend is over: no audit run may change a bot during a session.
            for bot in self.state["queue"]:
                self.state["done"].append({"name": bot["name"], "run_id": "",
                                           "status": "not reached before the week began"})
            self.state["queue"] = []
            self._save()
        if self.state["queue"]:
            bot = self.state["queue"].pop(0)
            prompt = brief(bot, sat, inbox_text(bot["name"]), self._evidence(bot))
            try:
                run_id = await self._spawn(prompt, f"audit {bot['name']}", bot["path"])
            except Exception as e:
                log.warning("saturday audit run for %s failed to start", bot["name"], exc_info=True)
                self.state["done"].append({"name": bot["name"], "run_id": "",
                                           "status": f"not started ({type(e).__name__})"})
                self._save()
                return ""
            file_inbox(bot["name"], sat)
            self.state["current"] = {"name": bot["name"], "run_id": run_id}
            self._save()
            return ""
        out, line = summarize(sat, self.state["done"])
        self.state["summary"] = str(out)
        self._save()
        if self._post:
            await self._post(line)
        return line

    def status(self) -> dict:
        s = self.state
        return {"enabled": enabled_from_env(), "at": audit_at().strftime("%H:%M"),
                "week": s.get("week"), "current": (s.get("current") or {}).get("name"),
                "queued": [b["name"] for b in s.get("queue") or []],
                "done": [(d["name"], d.get("status")) for d in s.get("done") or []],
                "summary": s.get("summary") or ""}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Inspect the Saturday audit (never starts runs).")
    ap.add_argument("--list", action="store_true", help="bots that would be audited")
    ap.add_argument("--brief", metavar="NAME", help="print the brief one bot's run would get")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    if a.status:
        print(json.dumps(SaturdayAudit(None, run_status=lambda _: None).status(), indent=1))
    if a.list:
        for b in registry():
            print(f"{b['name']:16} {'ok ' if in_git(b['path']) else 'NO GIT'} {b['path']}"
                  + (f"  ({b['focus']})" if b["focus"] else ""))
    if a.brief:
        bot = next((b for b in registry() if b["name"] == a.brief), None)
        if not bot:
            print(f"no bot named {a.brief}")
            return 1
        today = date.today()
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        print(brief(bot, sat, inbox_text(bot["name"]), evidence_text(bot)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
