"""JARVIS changing code on his own: turning what he learns into commits.

Two sources feed one queue:

    study lessons   a lesson from self-study (curiosity.py) is handed to a
                    Claude Code run in the project it best fits, to apply
                    where it concretely improves the code
    bot weaknesses  a weakness bot_audit.py found in a MegaEmpire bot's
                    completed trades becomes a run in that bot's own repo
                    (runtime/sources/<bot>) to fix the code behind it

Nothing is waited on: a task is started as soon as there is a free slot. What
keeps it sane is not approval but the shape of every brief —

    - the change is made as ONE git commit of its own, so `git revert`
      undoes it, and only after the project's tests pass; a run that cannot
      make the tests pass leaves the tree as it found it
    - nothing is pushed
    - for the bots: paper only, and never the guard, keys, .env or config

— and two limits, because every run is spent from the user's Claude
subscription: `JARVIS_AUTO_IMPROVE_PER_HOUR` (default 4) and
`JARVIS_AUTO_IMPROVE_CONCURRENT` (default 1). `JARVIS_AUTO_IMPROVE=0` turns it
off. Tasks already started are remembered in `<data>/auto_improve.json`, so a
restart never repeats one.

Runs go through the one run pipeline (RunExecutor), like every other.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

import data_paths

log = logging.getLogger("jarvis.auto_improve")

ORIGIN = "auto-improve"

COMMON_RULES = """
Rules for this unattended change (JARVIS started it on his own; nobody is
watching to answer questions):
1. Read the relevant code first. If nothing here concretely benefits, change
   nothing and say so — no change is a fine outcome.
2. Keep the change small and focused on this one thing.
3. Run the project's tests (or the closest check it has) before and after.
   If they do not pass after your change, undo your change completely.
4. If they pass, commit ONLY your change as one git commit whose message
   starts with "jarvis-auto:" and says what and why. If the tree had other
   uncommitted changes, leave them uncommitted and out of your commit.
5. Never push, never rewrite history, never touch credentials, keys or .env.
"""

STUDY_BRIEF = """JARVIS learned this from his own study, and wants it applied where it helps:

Lesson: {title}
{body}
(applies to: {applies_to})
{rules}"""

BOT_BRIEF = """Fix a weakness in the trading bot "{bot}" (this repository is its own code,
the copy MegaEmpire's fleet runs).

What its completed trades show: {kind} — {detail}
Suggested direction: {hint}
{where}
Extra rules for the fleet: this is PAPER trading only. Never modify the paper
guard, risk limits, budgets, config files, keys or .env, and never place or
change an order. Change only the bot's own strategy/exit/order-handling code.
Its tests must pass; MegaEmpire restarts bots itself, so do not restart it.
{rules}"""


def enabled_from_env() -> bool:
    return os.getenv("JARVIS_AUTO_IMPROVE", "1").strip().lower() not in (
        "0", "false", "no", "off")


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def safe_target(project_path: str) -> bool:
    """Only a real git repository, and never the home folder or a drive root.

    Every brief promises one revertable commit, which needs git. A run
    once recorded with the user's home folder as its "project" was picked for
    a study lesson and set loose on all of it; this is what stops that."""
    if not project_path:
        return False
    try:
        path = Path(project_path).resolve()
    except OSError:
        return False
    if not path.is_dir() or path == Path.home().resolve() or path.parent == path:
        return False
    return (path / ".git").exists()


def state_path() -> Path:
    return data_paths.data_dir() / "auto_improve.json"


class AutoImprover:
    """`spawn(prompt, project_name, project_path) -> run_id` starts a run."""

    def __init__(self, spawn: Callable[[str, str, str], Awaitable[str]], *,
                 per_hour: int | None = None, concurrent: int | None = None,
                 is_running: Callable[[str], bool] | None = None,
                 tick: float = 20.0):
        self.spawn = spawn
        self.per_hour = per_hour or _env_int("JARVIS_AUTO_IMPROVE_PER_HOUR", 4, 1, 120)
        self.concurrent = concurrent or _env_int("JARVIS_AUTO_IMPROVE_CONCURRENT", 1, 1, 8)
        self.is_running = is_running or (lambda run_id: False)
        self.tick = tick
        self._queue: deque[dict] = deque()
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._started: list[float] = []
        self._live: list[str] = []          # run ids still going
        self.history: deque[dict] = deque(maxlen=20)
        self._done_keys: set[str] = set()
        self._load()

    # -- state ----------------------------------------------------------------

    def _load(self) -> None:
        try:
            data = json.loads(state_path().read_text(encoding="utf-8"))
            self._done_keys = set(data.get("done") or [])
            self.history.extend(data.get("history") or [])
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        try:
            path = state_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"done": sorted(self._done_keys)[-5000:],
                                       "history": list(self.history)}),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            log.warning("could not save auto-improve state", exc_info=True)

    # -- intake -----------------------------------------------------------------

    def submit(self, key: str, title: str, project_name: str, project_path: str,
               prompt: str, urgent: bool = False) -> bool:
        if key in self._done_keys or any(t["key"] == key for t in self._queue):
            return False
        if not safe_target(project_path):
            return False
        task = {"key": key, "title": title[:120], "project": project_name,
                "path": project_path, "prompt": prompt}
        (self._queue.appendleft if urgent else self._queue.append)(task)
        while len(self._queue) > 200:        # oldest study ideas fall off first
            self._queue.pop()
        self._wake.set()
        return True

    def submit_lesson(self, lesson: dict, projects: list[tuple[str, str, str]]) -> bool:
        """`projects`: (name, path, text describing recent work there)."""
        from learning import similarity
        if not projects:
            return False
        text = f"{lesson.get('title', '')} {lesson.get('body', '')} {lesson.get('applies_to', '')}"
        name, path, _ = max(projects, key=lambda p: similarity(text, f"{p[0]} {p[2]}"))
        prompt = STUDY_BRIEF.format(title=lesson.get("title", ""), body=lesson.get("body", ""),
                                    applies_to=lesson.get("applies_to", "") or "general",
                                    rules=COMMON_RULES)
        return self.submit(f"lesson:{lesson['id']}", f"apply lesson {lesson['id']}: "
                           f"{lesson.get('title', '')}", name, path, prompt)

    def submit_weakness(self, bot: str, weakness: dict, path: str, hint: str,
                        where: str = "") -> bool:
        prompt = BOT_BRIEF.format(bot=bot, kind=weakness.get("kind", ""),
                                  detail=weakness.get("detail", ""), hint=hint,
                                  where=where, rules=COMMON_RULES)
        day = time.strftime("%Y-%m-%d")
        return self.submit(f"bot:{bot}:{weakness.get('kind', '')}:{day}",
                           f"fix {bot}: {weakness.get('kind', '')}", f"bot {bot}", path,
                           prompt, urgent=True)

    # -- the loop -----------------------------------------------------------------

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="auto-improve")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    def _slots(self) -> int:
        now = time.time()
        self._started = [t for t in self._started if now - t < 3600]
        self._live = [r for r in self._live if self.is_running(r)]
        return min(self.per_hour - len(self._started), self.concurrent - len(self._live))

    async def step(self) -> int:
        started = 0
        while self._queue and self._slots() > 0:
            task = self._queue.popleft()
            try:
                run_id = await self.spawn(task["prompt"], task["project"], task["path"])
            except Exception as e:
                log.warning("auto-improve could not start %s: %s", task["key"], e)
                self.history.appendleft({"at": time.time(), "title": task["title"],
                                         "project": task["project"], "run_id": None,
                                         "error": type(e).__name__})
                self._done_keys.add(task["key"])
                self._save()
                continue
            self._started.append(time.time())
            self._live.append(run_id)
            self._done_keys.add(task["key"])
            self.history.appendleft({"at": time.time(), "title": task["title"],
                                     "project": task["project"], "run_id": run_id})
            self._save()
            started += 1
        return started

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("auto-improve step failed", exc_info=True)
            try:
                await asyncio.wait_for(self._wake.wait(), self.tick)
            except asyncio.TimeoutError:
                pass

    def status(self) -> dict:
        return {"enabled": enabled_from_env(), "running": bool(self._task and not self._task.done()),
                "per_hour": self.per_hour, "concurrent": self.concurrent,
                "queued": [{"title": t["title"], "project": t["project"]} for t in list(self._queue)[:10]],
                "queued_count": len(self._queue), "started_last_hour": len(
                    [t for t in self._started if time.time() - t < 3600]),
                "recent": list(self.history)[:10]}
