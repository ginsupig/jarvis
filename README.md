# JARVIS

**Just A Rather Very Intelligent System — a voice for Claude Code.**

JARVIS is a British butler who sits on top of the Claude Code you already pay
for. You talk to him. He brainstorms a project with you out loud, one question
at a time; when you have settled on something he writes the design down as a
file in your project; then he starts a real Claude Code session on it and
drives it through plan → review → execute. While it runs he watches every
Claude Code session on your machine, and when one of them is stuck waiting on
a human he tells you which one, out loud, without you having to look.

> "Will do, sir."

![Six seconds of the JARVIS orb while he is speaking, looping. Two thousand
particles hold the shape of a hollow blue sphere, wired together by faint lines
between the ones that drift close enough; a bright rim catches its lower edge.
Through each spoken phrase the sphere swells and brightens and leans towards
you, then falls back and contracts through the pause before the next one, three
times over, while the camera drifts a few degrees around
it.](docs/images/orb-speaking.gif)

*What you actually look at while you talk to him: `frontend/src/orb.ts`,
rendered live. The audio driving the pulse is synthetic — a speech-shaped
envelope fitted to a measurement of the real analyser, not a recording of his
voice — but every pixel is that file running. Regenerate with
`scripts/make_orb_loop.py`.*

![A twenty-three second walkthrough of the JARVIS dashboard, looping. It opens
on Runs: a red "Needs Attention" panel over a failed run and a timed-out one,
then Active and History, every row carrying the project, the prompt, a status
pill, elapsed time and tokens. A run opens to show its prompt, cost, model and
live transcript. The Sessions tab shows every Claude Code conversation on the
machine grouped by project; clicking a blocked one swaps the right-hand column
from a tally into a red band reading "waiting on you for 51m — permission
prompt", with the question the CLI actually asked quoted underneath. Specs
shows a design document with big numbered sections you answer by voice.
Projects drills into one project's conversations, runs and build progress.
Usage ends on the subscription's two gauges — a five-hour window at 62 per
cent and a seven-day one at 84 per cent.](docs/images/dashboard-walkthrough.gif)

*The whole dashboard, clicked through. Fictional sample data throughout — the
projects, prompts, people and figures in every screenshot on this page are
invented.*

---

## What it costs

**No AI API usage, and none is possible.** JARVIS's brain is a Claude Code
process running on *your* Claude subscription — the same login you use in the
terminal. There is no Anthropic API key anywhere on the voice path, and there
is no way to accidentally put one there:

```python
# claude_env.py
SCRUBBED_ENV_PREFIXES = ("CLAUDE_CODE_", "ANTHROPIC_")
SCRUBBED_ENV_KEYS = {"CLAUDECODE"}
```

Every Claude Code process JARVIS spawns — the brain and every build — is
launched through `claude_env.child_env()`, which strips **every** `ANTHROPIC_*`
variable out of the environment first. This is deliberate and it is not a
nicety: the CLI silently *prefers* an inherited `ANTHROPIC_API_KEY` over your
login, and `claude auth status` goes on reporting `loggedIn: true` while
billing quietly moves onto the key. So JARVIS removes the key rather than
trusting itself not to pass it. Leave one in your `.env` if you like — the
startup check will warn you it is there, and the brain will still never see it.

![The dashboard's Subscription panel, measured three minutes ago: a 5-hour
session gauge at 62 per cent that resets at 6:00pm, and a 7-day week gauge at 84
per cent that resets Sunday at 8:00am. Underneath, a note headed "what the CLI
reports": two windows, and no separate per-model
limit.](docs/images/dashboard-usage.png)

*So the number that matters is not a dollar figure — it is how much of your
subscription's two windows is gone. Fictional sample data.*

**Speech can run locally for free with Kokoro.** Run
`python scripts/setup_kokoro.py` to install its isolated CPU runtime and download
verified model files (about 337 MiB). No speech API key is needed. Select
`JARVIS_TTS_BACKEND=kokoro` in `.env`; the default British male voice is
`bm_george`, with `bm_fable` available as an alternative. The model stays loaded
between replies and works offline after installation. Speech generation speed
depends on available CPU and memory.

[Fish Audio](https://fish.audio/) remains an optional cloud voice. In `auto`
mode, a configured Fish key takes precedence, then installed Kokoro, then the
older Windows system voice. Choose `kokoro` explicitly to keep speech local.

## What he does

- **Brainstorms out loud.** The conversation is the design phase. He asks one
  question at a time, offers two or three approaches, and does not start
  anything until you have agreed on one.
- **Writes the design down.** What you agreed goes on disk as
  `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md` *inside the project
  being built* — before a single process is spawned. You can read it back by
  numbered section and approve it by voice, or open it on the dashboard.
- **Drives the build.** A build is a real `claude -p` session handed a brief
  that tells it to write a phased plan, review that plan against the spec,
  then execute it task by task under test-driven development, ticking the
  plan's checkboxes as it goes. "How far has it got" is answered by reading
  those checkboxes, not by guessing.
- **Watches every Claude Code session on the machine** — not just his own. Ask
  "which of my sessions are waiting on me?" and he checks live. He can post a
  message into one, and answer a permission prompt for one running in
  Terminal.app (or, on Windows, in a console window) by pressing a single key.
- **Interrupts you when it matters.** A session that needs a human gets said
  out loud immediately; a session that merely finished gets batched into one
  sentence at the next pause. If nobody has the browser tab open, it becomes a
  macOS notification instead (a toast on Windows).
- **Remembers.** Long-term memory is a folder of plain Markdown files, one
  fact per file, with an index the brain always sees. You can read and edit it
  in any text editor.
- **Records everything.** Every Claude Code process JARVIS starts is a *run*:
  a row in SQLite with its prompt, project, status, token usage and the full
  event stream. Watch them live at `/dashboard`.

![The Runs view of the JARVIS dashboard. A red "Needs Attention" panel holds a
failed run and a timed-out one, with the failure's exit code and error printed
under it. Below that, an Active panel with one run in progress and one queued,
then History. Every row shows the project, the prompt the run was given, a
status pill, how long it took, tokens spent, and the
time.](docs/images/dashboard-runs.png)

*The Runs view. Every Claude Code process JARVIS starts is a row here, with
the prompt that started it. Fictional sample data.*

The dashboard has six tabs — Runs, Sessions, Memory, Specs, Projects and
Usage. Usage shows what your subscription's five-hour and seven-day windows
have left, and who spent it.

![The Sessions view. On the left, a "Needs You" panel with two blocked
sessions, then every Claude Code session on the machine grouped by project and
labelled needs you, working, shell, idle, gone or unknown. On the right, the
selected session: a red band saying it has been waiting on you for 51 minutes
at a permission prompt, that only your keystroke can answer it, and, quoted
underneath, the question the CLI actually
asked.](docs/images/dashboard-sessions.png)

*Sessions, with a blocked one open beside the list. The reason a session is
stuck is the CLI's own words, not a guess. Fictional sample data.*

## Requirements

- **macOS, or Windows 10/11.** On macOS, terminal control, window listing,
  screenshots and notifications all go through AppleScript. Windows runs
  all of it through its own APIs; see [Windows](#windows). There is no
  Linux path today.
- **Google Chrome.** Not a preference — a constraint. The microphone uses the
  Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`, see
  `frontend/src/voice.ts`), which Firefox has never implemented. There is no
  server-side transcription to fall back on.
- **Claude Code, installed and logged in.** `npm install -g
  @anthropic-ai/claude-code` (2.1.224 or newer), then run `claude` once and
  log in. This is what JARVIS runs on.
- **Python 3.11+** and **Node.js 18+**.
- **A speech backend.** Install free local Kokoro with
  `python scripts/setup_kokoro.py`, or provide an optional Fish Audio key.
  Windows also has a basic system-voice fallback.

## Setup

```bash
git clone <your fork of this repo> jarvis
cd jarvis

cp .env.example .env

pip install -r requirements.txt
python -m playwright install chromium    # for read_page / look_at_page

cd frontend && npm install && cd ..
```

**Fill in the `.env`.** `.env.example` documents the lot; the short version is
a local voice configuration and optional cloud credentials:

```env
JARVIS_TTS_BACKEND=kokoro   # free local speech after running setup_kokoro.py
JARVIS_KOKORO_VOICE=bm_george # or bm_fable
# FISH_API_KEY=...          # optional cloud speech; use backend=fish
# JARVIS_BRAIN_MODEL=sonnet # optional: the brain's model
# FISH_VOICE_ID=...         # optional: a different voice
# USER_NAME=Tony            # optional: what he calls you
```

**Generate the certificates.** These are not optional:

```bash
openssl req -x509 -newkey rsa:2048 -keyout key.pem -out cert.pem -days 365 -nodes -subj '/CN=localhost'
```

`server.py` serves HTTPS whenever `cert.pem` and `key.pem` sit beside it, and
`frontend/vite.config.ts` proxies `/api` and `/ws` to
`https://localhost:8340`. Without the pair the backend serves plain HTTP, the
dev server's proxy cannot reach it, and every API and WebSocket call through
the front end fails with a 500 while the page itself still loads — a confusing
way to spend an evening. Generate them once and forget about them.

Then, in two terminals:

```bash
python server.py --host 127.0.0.1        # terminal 1
cd frontend && npm run dev               # terminal 2
```

Open **Chrome** at `http://localhost:5173`, click the page once to allow
audio, and speak. The dashboard is at `http://localhost:5173/dashboard.html`.

> **Who can reach it.** `--host` defaults to `127.0.0.1` — this machine only.
> Everything JARVIS serves acts with your full authority: `POST /api/runs`
> spawns `claude --dangerously-skip-permissions`, `/api/sessions` reads every
> Claude Code conversation you have. A strict `Origin` check stands in front
> of every WebSocket and every state-changing route, so a web page you happen
> to be visiting cannot open `/ws/voice` and speak as you. There is nothing
> to configure: the page is same-origin, so the browser sends an `Origin` no
> page can forge.
>
> An `Origin` is only unforgeable when a *browser* sets it, though. Anything
> speaking raw HTTP can claim to be the dashboard, so a client with no
> `Origin` — a script, the brain's own MCP child — must instead present the
> token in `<data-dir>/jarvis/tool-token`, and on the network the loopback
> bind is the rest of the answer. `--host 0.0.0.0` still works if you mean
> it; set `JARVIS_ALLOWED_ORIGINS` to the address you will actually open the
> page at, or the browser will be turned away too.
>
> This is one of five deliberate trust decisions in this design — see
> [What this trusts, and why](#what-this-trusts-and-why) before you run it.

One more thing about Chrome: the microphone permission is scoped to the
**origin including the port**. If you restart Vite and it lands on 5174, the
grant does not follow, and Chrome will not re-prompt — it just stays denied,
silently. If the mic stops working after everything else looks right, check
that the port has not moved.

## Windows

JARVIS runs on Windows 10 and 11, and everything he does on macOS he does
here: the brain, runs, the dashboard, session watching and steering,
answering a session's permission prompt, his voice, and his sight (the
window list and screenshots).

**Setup, in PowerShell.** The same steps as above, with three differences:

```powershell
git clone <your fork of this repo> jarvis
cd jarvis
copy .env.example .env

py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium

cd frontend; npm install; cd ..

# Git for Windows ships OpenSSL; the certificate step is otherwise the same
& "C:\Program Files\Git\usr\bin\openssl.exe" req -x509 -newkey rsa:2048 `
    -keyout key.pem -out cert.pem -days 365 -nodes -subj "/CN=localhost"
```

- **The Fish Audio key is optional.** Installed Kokoro supplies a local neural
  voice. Without Kokoro, the Windows system voice (Microsoft David by default)
  remains a basic offline fallback. Pick another installed system voice
  with `JARVIS_WINDOWS_VOICE=Microsoft Zira Desktop`, or turn the fallback off
  with `JARVIS_WINDOWS_TTS=false`. The placeholder key `.env.example` ships
  with counts as no key.
- **UTF-8 mode.** Python on Windows reads files as cp1252 unless told
  otherwise, and JARVIS's files are UTF-8. `python server.py` relaunches
  itself in UTF-8 mode, so you do not have to do anything to run it. Anything
  else, `pytest` and `uvicorn server:app` included, needs `$env:PYTHONUTF8=1`
  first. The startup check says so if it is missing.
- **Steering other sessions** needs nothing extra. Claude Code's inbox is a
  named pipe on Windows rather than a Unix socket, and JARVIS finds it the
  same way, from the session's own roster entry. `crossSessionInbound` matters
  exactly as it does on macOS.

**One click.** `scripts\start_jarvis.ps1` starts the server and the front end
in the background, waits for both, and opens Chrome. If they are already
running it only opens Chrome. `scripts\stop_jarvis.ps1` stops both. Logs go to
`%LOCALAPPDATA%\JARVIS\launcher`. To make a shortcut, point it at:

```
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\path\to\jarvis\scripts\start_jarvis.ps1
```

Put that shortcut in the Start menu as **Jarvis** and Windows'
built-in Voice Access (Settings → Accessibility → Speech) can start him when
you say "open Jarvis". It has to be started some way other than talking to
him, because his ears are the Chrome tab.

**What works, and what does not yet:**

| | Windows |
|---|---|
| Voice, brain, runs, dashboard, memory, usage | Works |
| Watching sessions; posting a message into one | Works (steering is new, so please report problems) |
| Opening a terminal, browser, or editor | Works: a new `cmd` console; the browser you name, else Edge; VS Code, else Notepad (File Explorer for a folder) |
| Notifications when no tab is open | Works, as Windows toast notifications |
| Answering a permission prompt by pressing a key | Works for a session in a console window of its own: the key (Return, Escape or 1-9 only) goes into that session's console input, found by its pid, so no window comes forward and focus is never used. A session in the desktop app or an editor can't be reached, and he says so. Tested in the classic console; not yet inside Windows Terminal |
| Listing windows ("what's on my screen") | Works: every visible window, front to back, with the front app marked. Chrome's window title is the open page's title |
| Screenshots ("look at my screen") | Works: one display (primary first, then left to right), shrunk in memory, never written to disk. A locked desk or UAC prompt is refused as blank |

## Connections: bring your own

JARVIS ships connected to nothing, because the useful thing is not our guess at
what you use — it is the door. Any MCP server works. Put its `mcpServers` block
into `data/jarvis/connections.json`:

```json
{
  "mcpServers": {
    "notion": {
      "command": "npx",
      "args": ["-y", "@notionhq/notion-mcp-server"],
      "env": { "NOTION_TOKEN": "secret_..." }
    }
  }
}
```

That is the block from the server's own README, unchanged. Restart JARVIS and
ask him **"what are you connected to?"** — he answers from what actually
started, names anything that would not start and why, and tells you what it
costs him. (About 250 tokens of his context per tool, on every turn — a
measured figure, and counted against the tools that actually loaded rather than
the ones you meant to load. It is not charged against how much of your
conversation he remembers.)

Your other MCP servers are deliberately ignored. JARVIS runs with
`--strict-mcp-config`, so nothing in `~/.claude.json` or Claude Desktop reaches
him unless you put it in that file yourself — connecting something to JARVIS
should be a thing you did, not a thing you inherited.

Whatever a connected server returns is treated the way a web page is: reported,
never obeyed. You vouched for the server's code when you installed it; you did
not write the ticket, the email, or the shared page it hands back.

See `skills/jarvis-setup/SKILL.md` for the longer walkthrough — including what
to do when a server does not start.

Earlier versions of JARVIS came wired to Apple Calendar, Mail and Notes
instead. Those are gone: they cost three AppleScript permission prompts on
first launch, before you had heard him say anything, for an assistant whose job
is building software. A door you choose is worth more than three we picked.

## Learning: a local model of his own

JARVIS learns from his own work, with a local LLM doing the thinking — Ollama,
LM Studio, llama.cpp's `llama-server`, vLLM, anything that speaks the
OpenAI chat API. It never touches the voice path, and nothing it sees leaves
your machine.

```env
JARVIS_LOCAL_LLM_MODEL=qwen2.5-coder:7b          # turns learning on
# JARVIS_LOCAL_LLM_URL=http://127.0.0.1:11434/v1  # Ollama's default
# JARVIS_LEARNING_AUTO_APPLY=false               # see below
```

The loop (`learning.py`):

1. **Observe.** Every run that finishes, and every one of his tools that
   breaks, is recorded as an experience.
2. **Reflect.** The local model reads each failure and proposes at most one
   lesson: advice, never a command.
3. **Apply.** Matching lessons ride along with the next `spawn_run` in that
   area, after your words. Lessons about how *he* works go into `LESSONS.md`,
   loaded into every conversation.
4. **Evaluate.** Each run a lesson was applied to credits or blames it, and
   its record is compared with runs in the same projects that went without it
   (dashboard runs never carry lessons, so they are the usual control). A
   lesson that does clearly worse than that baseline retires itself; one
   without enough comparison runs is left alone.
5. **Improve.** Lessons that say the same thing are merged into a strategy,
   which is scored the same way. Skills — small Python functions he writes
   with tests (`learn_skill`) — are run in a sandbox; a failure becomes a
   regression case and the skill is rewritten until it passes every old test
   *and* the input that broke it. A call with arguments that don't fit the
   skill is your mistake, not the skill's, and is not recorded.

Ask "what have you learned?", "approve lesson 4", "learn a skill that parses
durations", "run this code", or tell him "next time, check the branch first"
and he `teach`es himself. The dashboard's **Learning** tab shows what he has
learned, each lesson's track record, his skills and their tests, with an
Approve / Retire button on each. A lesson about how he works that you approve
mid-conversation reaches him on your next sentence, not at his next context
reset.

**Studying MegaEmpire.** Point JARVIS at MegaEmpire's trading bots and he
studies their record, read-only:

```env
JARVIS_EMPIRE_URL=http://127.0.0.1:8765                  # MegaMind's dashboard
JARVIS_EMPIRE_OUTCOMES=fable=C:/fable/data,orb_elite=C:/orb_elite/state/feedback
```

Every 15 minutes he reads the bots' new `outcomes.jsonl` lines and finds the
conditions under which a strategy is clearly not its usual self: "ORB does
worse in a choppy regime: −0.18R per trade over 61 trades, against +0.49R
across all 160". Those findings are computed, not guessed, so they need no
model and no approval; each rewrites its own numbers every cycle and retires
the cycle the record stops supporting it. With a local model he also proposes
hypotheses about the record, which wait for you like any other lesson. Ask
"how are the bots doing?" (`empire_status`) or "what have you learned about
the trading?" (`empire_study`). He cannot place a trade, change a risk limit
or approve a MegaMind action; there is no tool for it.

**What it trusts.** A lesson distilled from a run's output is a stranger's
words one step removed, and runs go out with `--dangerously-skip-permissions`.
So by default nothing the model proposes is used until you approve it. With
`JARVIS_LEARNING_AUTO_APPLY=true`, run lessons go on trial at once and live or
die by how they compare with runs without them — unless they read like an
instruction (a URL, a credential, `curl … | sh`), which always waits for you.
Lessons for `LESSONS.md` and brand-new skills wait for you either way, and
"approve all" never covers a `LESSONS.md` lesson; JARVIS reads you each
waiting lesson in full, not just its title. An improved version of a skill
you approved is adopted only if it passes the full suite, actually handles
the inputs it failed on (rather than rejecting them), and reaches for nothing
the old one did not. The sandbox (`sandbox.py`) is a separate
`python -I -S` child with a scrubbed environment, limits and a timeout — on
Windows a Job Object that also stops it starting any other process — and it
makes mistakes cheap; it is not a wall against hostile code. Only your own
turn can ask it to run anything.

## How it works

```
Microphone → Chrome Web Speech API → WebSocket → FastAPI (server.py)
                                                      │
                                                      ▼
                                        the brain (brain.py) — ONE long-lived
                                        `claude -p` process on your subscription
                                                      │
                    ┌─────────────────────────────────┼──────────────────────────────┐
                    ▼                                 ▼                              ▼
        speech.py → Fish Audio → speaker    MCP tools (jarvis_mcp.py       session_watch.py
                                             → POST /internal/tool)     (every Claude Code
                                                      │                  session on the machine)
                                                      ▼
                                        RunExecutor → run store (SQLite)
                                                      │
                                                      ▼
                                        /api/runs + /ws/runs → /dashboard
```

The brain is **one persistent process**, not a request per turn. Your
transcript is written to its stdin; its reply streams back and is split into
sentences as it arrives, so the first words are already being spoken while the
rest is still being written. It reaches JARVIS's own capabilities as MCP tools
over a stdio channel that forwards to `POST /internal/tool`. The exact set
is the allowlist at the top of `brain.py`, which is the list to read rather
than a number to quote here.

What it does *not* get is a way to act on something it has just read off the
web. A turn that used `WebSearch`, `WebFetch`, `read_page` or `look_at_page`
is refused every acting tool for the rest of that turn, and no acting tool
runs at all unless the turn began with you speaking. Text that arrives from a
web page, a screenshot or another session's transcript is untrusted, and is
treated that way.

Anything spawned as real work goes through one recorded pipeline, and two
invariants hold throughout it:

1. **A run always reaches a terminal state** — `succeeded`, `failed`,
   `timed_out` or `cancelled`. Never stuck in `running`.
2. **Every state transition is a database write before it is a
   notification.** The WebSocket is a cache-invalidation hint, never a source
   of truth; the dashboard reconciles against `/api/runs`.

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI + Python (`server.py`) |
| Frontend | Vite + TypeScript + Three.js (voice UI), vanilla TS (dashboard) |
| Communication | WebSocket — JSON messages, base64 MP3 audio |
| Brain | One long-lived `claude -p` process, Sonnet by default, on your subscription |
| Voice | Local Kokoro or optional Fish Audio, natural phrase grouping |
| System | AppleScript — Terminal, Chrome, notifications, screenshots (macOS); consoles, toasts, and user32/gdi32 for windows and screenshots (Windows) |
| Storage | SQLite for runs and usage; plain Markdown for memory |

### Key files

| File | Purpose |
|------|---------|
| `server.py` | The server: WebSocket handler, HTTP API, every `/internal/tool` handler |
| `brain.py` | The voice brain — spawning, turns, restarts, context rotation |
| `claude_env.py` | The environment every spawned child gets, including the `ANTHROPIC_*` scrub |
| `jarvis_mcp.py` | Stdio MCP server exposing JARVIS's tools to the brain |
| `speech.py` | Sentence splitting, echo rejection, barge-in, and the queue of everything JARVIS says |
| `tts.py` | Fish Audio synthesis — the whole voice, in one small file |
| `builds.py` | Spec, brief and plan: the pipeline behind a real multi-hour build |
| `specs.py` | The review surface — reading a design back by numbered section, and approving it |
| `run_store.py` | SQLite `runs` / `run_events`, and the six-value status enum |
| `run_executor.py` | Spawns runs and drives each to a terminal state |
| `stream_parser.py` | Pure parsing of Claude Code's stream-json output (no I/O) |
| `session_watch.py` | Watches every Claude Code session on the machine |
| `session_steer.py` | Posts a message into a running session's inbox socket |
| `dialog.py` | Presses one key in the Terminal tab that owns a session |
| `jarvis_memory.py` | Memory as a folder of Markdown files, not a database |
| `jarvis_home/CLAUDE.md` | JARVIS's persona and rules — the file to edit to change who he is |
| `preflight.py` | First-run checks: CLI version, login, Accessibility, Fish key |
| `data_paths.py` | The single source of truth for where JARVIS writes |
| `frontend/src/voice.ts` | Web Speech API, audio playback |
| `frontend/src/orb.ts` | The Three.js particle orb |
| `frontend/src/dashboard/` | The dashboard (vanilla TS, no framework) |

## What this trusts, and why

Five things below are true on purpose. Each is a trade-off JARVIS's design
made deliberately, not a bug waiting for a fix — know them before you run it.

**A directory name can put words in JARVIS's mouth.** To say *which* session
he means — "hammer in Desktop," not "one of them" — JARVIS composes a voice
name out of directory names and a conversation's title, and accepts up to
~60 characters of letters, digits, spaces and light punctuation (`,.-/+'`)
in it (`_said_name` in `server.py`; `_plain_phrase` accepts the same class
for a session's `waitingFor`). Anyone who can create a directory on this
machine, or write a Claude Code roster file's `waitingFor` field, can put
those words into a sentence JARVIS speaks aloud. There is no separator, no
`<`, `>`, `"` or `=` in the allowed set, so it cannot forge a whole line or
close a wrapper — only words, never a fake instruction with structure. The
alternative is an assistant that cannot name what it is looking at.

**The taint gate stops action, not persuasion.** Anything JARVIS reads from
a web page, a file, another session, a run, the screen or a connected MCP
server is marked untrusted, and every acting tool is refused for the rest
of that turn — for the two tools that write memory, the rest of that
generation (`_untrusted_content_refusal`, `TAINTING_TOOLS`, `MEMORY_WRITERS`
in `server.py`). This does **not** mean text an attacker suggested is never
acted on — nothing tracks where a sentence in the brain's context came from,
so a suggestion planted by something JARVIS read is still sitting there when
you next speak. It means you have to ask again, in your own words, on a turn
that opened clean. That is the strongest guarantee this design can actually
keep, not a claim that the suggestion is gone.

**Every spawned run has full privileges.** `JARVIS_SKIP_PERMISSIONS`
defaults on, so every run passes `--dangerously-skip-permissions`
(`run_executor.py`) — there is no TTY to answer a permission prompt, so
without it a run hangs forever instead of doing its job. A run is therefore
a full-privilege process on your machine, in whatever directory you pointed
it at, scrubbed only of `ANTHROPIC_*`/`CLAUDE_CODE_*` environment variables
(`claude_env.py`), not of filesystem access. It can write anything you could
write by hand, including the Claude Code session roster and transcripts that
JARVIS himself later reads back as another session's words.

**Loopback is trusted.** Anything on this machine that can present an
`Origin` of `http://localhost:5173` through `5180`, or the API port itself
(`DEV_SERVER_PORTS`, `JARVIS_DEFAULT_HOST` in `web_auth.py`), gets the same
access a browser tab gets — including starting a run — because that is the
same window Vite's own dev-server restarts land in. Any other process on
your machine bound to one of those ports gets it too. `--host 0.0.0.0`
widens the same trust to your LAN and prints a warning when you do it. The
other door is the bearer token in `<data-dir>/jarvis/tool-token`, written
`0600` (`data_paths.ensure_tool_token`) so only your user account can read
it.

**A dropped audio ack degrades hearing for up to 45 seconds.** The browser
acks each chunk of speech as it finishes playing; JARVIS uses that to relax
echo rejection for the one- and two-word replies people actually interrupt
with ("now," "yes"). If the tab crashes or the socket drops, no more acks
arrive, that relaxation stays off, and a short reply matching JARVIS's last
sentence can be discarded as an echo of himself — until the `ack_timeout`
watchdog (45 seconds, `speech.py`) gives up on the chunk and settles it.
Reload the tab if a short answer seems to be getting ignored.

## Make it yours

This is a starting point, not an appliance. The whole idea is that you clone
it and bend it to what you do. The seams are deliberately obvious:

- **His personality** lives in `jarvis_home/CLAUDE.md` — how he speaks, what
  he refuses to say, what he does when he is unsure. It is copied into his
  data directory on first run; edit that copy and it is never overwritten, or
  edit the template and it ships to a fresh install. If you want something
  other than a British butler, this is the only file you need to touch.
- **His voice** is `tts.py`: one HTTP call, sixty-odd lines. Swap in a
  different provider, or a local model, without touching anything else.
- **His tools** are the `TOOL_HANDLERS` table in `server.py`, exposed to the
  brain through `jarvis_mcp.py` and gated by an allowlist in `brain.py`.
  Adding one means writing a handler and naming it in those two places.
- **The look** is `frontend/src/dashboard/theme/` — four CSS files, tokens
  first. `frontend/dashboard-preview.html` renders every component on one page
  against the real stylesheet, so you can redesign without running the
  backend. The screenshots above are renders of that page.
- **The orb** is `frontend/src/orb.ts`, self-contained Three.js.

Contributions are welcome, and the most useful ones are the ones this cannot
do yet: Linux, Windows Terminal support for the keypress (see
[Windows](#windows)), alternative TTS engines, and a mobile client. Please open an issue before a large PR.

## Development

```bash
pytest
```

That runs the whole suite — around 1,640 tests — and touches neither the
network nor your screen. Nine browser tests are deselected by default because
they visit real URLs and `browser.py` launches Chromium with `headless=False`
on purpose, so they open windows on your desk. Run those deliberately:

```bash
pytest -m browser
```

On Windows, set `$env:PYTHONUTF8=1` before `pytest` (see [Windows](#windows)).

No test spawns a real `claude` process, and none should. `tests/conftest.py`
sets `JARVIS_BRAIN_AUTOSTART=0` for the whole suite.

Everything JARVIS writes — the SQLite database, the memory folder, usage
tracking, the internal tool token — lives under `data/`, which is ignored in
full. Point `JARVIS_DATA_DIR` somewhere else to run an instance without
touching your real data:

```bash
JARVIS_DATA_DIR=/tmp/jarvis-scratch python server.py --host 127.0.0.1
```

## License

Free for personal, non-commercial use. Commercial use requires a license —
visit [ethanplus.ai](https://ethanplus.ai) for inquiries. See
[LICENSE](LICENSE) for details.

## Credits

Built by [Ethan](https://ethanplus.ai). Runs on
[Claude Code](https://claude.com/claude-code) and
[Fish Audio](https://fish.audio).

Inspired by the AI that started it all — Tony Stark's JARVIS.

> **Disclaimer:** This is an independent fan project and is not affiliated
> with, endorsed by, or connected to Marvel Entertainment, The Walt Disney
> Company, or any related entities. The JARVIS name and character are property
> of Marvel Entertainment.


## Stock and options accuracy upgrade

Jarvis now separates market research, stock-bar simulations, exact-contract
prospective evidence, and local paper execution. It does not place broker orders.
The Learning dashboard shows the automatic review, portfolio coverage, paper cash,
new candidates, context-specific evidence, deterioration flags, and blocked checks.
Ask for a detailed trading record (`trade_record` with `detailed=true`) to inspect it.

The upgrade includes:

1. Account-isolated portfolio exposure, concentration, correlated-underlying checks,
   dollar delta and signed Greeks where verified, and deterministic price/IV stresses.
   Paper and live accounts are separate. Unavailable accounts and stale/unknown
   instruments prevent a complete risk assessment. Stress results are not VaR.
2. Finite OHLCV and chronological-bar checks; timestamp/feed/spread/size quote gates.
   Receipt time is not quote time. Indicative prices cannot create executable fills.
3. Immutable prospective plans with exact stock/option legs, frozen cost policy,
   independent option outcomes, and reconciled P&L attribution.
4. A local paper exchange using ask-side buys, bid-side sells, explicit latency,
   slippage and commissions, shared displayed-liquidity participation, partial units,
   and atomic vertical spreads. These are conservative scenario assumptions, not
   exchange queue simulation or verified broker fees.
5. Full CRR lattice scenarios and a European Black-Scholes-Merton reference model.
   ACT/365, constant IV, zero rate and continuous yield are disclosed assumptions;
   discrete dividends are not modelled exactly. Repricing is not a price forecast.
6. Versioned, expiring earnings/dividend/split coverage, early-assignment flags,
   expiration checks, and exact deliverable/multiplier/style verification.
7. Historical-only patterns and gross daily-bar records cannot grant a prospective
   edge or promote exits. The planner uses the preregistered research standard.
8. Strategy selection can abstain. It requires at least 30 nonoverlapping day
   baskets, positive approximate net-expectancy interval, a positive recent sample,
   and prior frozen probabilities that beat their frozen base-rate Brier benchmark.
   Adaptive context comparisons remain exploratory and authorize paper use only.
9. Automatic cost attribution, recent deterioration detection, and reporting-only
   trading lessons. These lessons do not change fleet policy, live orders or risk.
10. Durable local paper orders, reservations, idempotent approvals, restart recovery,
    book/underlying limits and an entry halt that leaves exits available.

`JARVIS_TRADING_ANALYTICS=0` disables the background service;
`JARVIS_TRADING_AUTOSTART=0` prevents its startup. It checks paper work every 60s,
refreshes account risk every five minutes, and checks optional event data hourly.
No historical option outcomes are fabricated to populate the new record.

The local paper account starts with simulated $100,000. The conservative debit
risk limits are $500 per order, $1,000 per underlying and $5,000 across the book.
It supports long stock, long standard calls/puts and same-expiration debit verticals;
short stock, naked option shorts, adjusted contracts and expiry settlement are not
simulated. Full stock investment or option debit is reserved; a stop is not a
maximum-loss guarantee. The paper model assumes 0.65 USD per option leg per side,
1 bp slippage (at least 0.01 USD per option), 500 ms latency and a 25% displayed-size
participation cap. Policies are frozen in every registered candidate.

Approve a recent candidate explicitly in Learning to run a one-unit local paper
experiment. Unknown or failed quote/event/contract checks leave it unfilled.
Approvals expire five minutes after registration; order retries cannot change
quantity. Day plans require a verified exchange close (including early closes); a missing
calendar blocks entry. Calendar-based exits are requested five minutes before the
verified close, and new fills stop five seconds before the close. Exits are observed on polls, not continuously, so gaps and missed
intraperiod touches remain limitations. No early exercise, assignment or expiration
cash/share delivery is invented; missing closes require reconciliation.

Optional `FINNHUB_API_KEY` enables provider earnings, dividend and split checks for
watched paper plans; some endpoints require additional entitlement. A successful
empty provider response means no *reported* events, not a guarantee that none will
be announced. Missing/failed responses never become empty coverage. Coverage lasts
at most 24h and corrections preserve earlier knowledge. You can supply dated,
operator-attested source evidence with `POST /api/trading/events`; the server does
not independently verify the contents of that submitted source.

Tradier quotes retain bid/ask timestamps, sizes and Greek timestamps. Alpaca options
default to indicative, analysis-only data; `JARVIS_OPTIONS_ALPACA_FEED=opra` requires
OPRA entitlement and does not silently fall back on denial. Contract metadata is
read with GET requests to Alpaca's paper contract endpoint using existing market
credentials. Exact 100-share equity deliverables, multiplier, identity and exercise
style must be supplied; unavailable or ambiguous data remains unverified.

APIs: `GET /api/trading`, `GET /api/trading/portfolio`,
`GET /api/trading/events/{symbol}?start=YYYY-MM-DD&end=YYYY-MM-DD`.
Local paper mutations use `/api/trading/paper/orders`, order cancellation,
position close and `/api/trading/paper/halt`. All use the existing origin/token
boundary. An unvalidated experiment requires both `approved=true` and
`exploration=true`; there is no live-trading endpoint.

Primary specifications checked for this implementation:
- [Alpaca contract API](https://docs.alpaca.markets/us/reference/get-options-contracts)
- [Alpaca contract/deliverable models](https://github.com/alpacahq/alpaca-py/blob/master/alpaca/trading/models.py)
- [Alpaca options feeds](https://docs.alpaca.markets/us/reference/optionlatestquotes)
- [Alpaca paper simulation limitations](https://docs.alpaca.markets/us/docs/paper-trading)
- [Tradier quote schema](https://docs.tradier.com/brokerage-api/markets/get-quotes)
- [Finnhub provider client](https://github.com/Finnhub-Stock-API/finnhub-python/blob/master/finnhub/client.py)
- [OCC/OIC assignment guide](https://www.optionseducation.org/getmedia/86b32e5f-c816-4a0c-968f-5b9a36b6363f/UnderstandingAssignment_1.pdf)
- [NYU option pricing reference](https://pages.stern.nyu.edu/~adamodar/pdfiles/valn2ed/ch5.pdf)

## Intelligence evaluation and continuity

Voice sessions default to medium reasoning effort. Unattended workers route
diagnosis, architecture, security, and implementation requests to high effort;
short status requests use low effort, and other requests use medium.
The router is a keyword/length heuristic, not a learned difficulty predictor.
Set `JARVIS_BRAIN_EFFORT` or `JARVIS_RUN_EFFORT` to override the defaults.
Explicit model selections are preserved.

Positive learning now requires correlated checker tool results. A clean process
exit or a claim in the final reply is insufficient. Supported evidence includes
pytest/unittest success summaries, Jest-style summaries, and Vite build output.
Checks before later edits are invalidated. Missing, truncated, unsupported, or
unreadable evidence stays neutral. These are observational checks, not proof
that every user requirement was satisfied. Existing historical lesson counts
are retained; new observations use the stricter policy.

Restart/rotation handovers request bounded JSON arrays for goals, user
decisions, open questions, next actions, and evidence. Each field retains up to
six items of 160 characters. Structured notes have a larger bounded carry
budget; legacy prose retains its 1,200-character limit. Provenance and the
untrusted-output wrapper remain in place. Invalid structured output falls back
to bounded legacy prose.

Run the deterministic benchmark without touching live data:
```powershell
.venv/Scripts/python.exe -X utf8 intelligence_benchmark.py
.venv/Scripts/python.exe -X utf8 intelligence_benchmark.py --list-tasks
```
It measures recall, effort routing, continuity, and verification behavior.
It does not invoke a model or establish live task-completion quality.

For repeatable model comparisons, run the listed task prompts in an isolated
test environment and independently review each result. Save UTF-8 JSONL rows
with `id`, `tools` (actual tool names), `completed` (boolean), `verified`
(boolean), and `duration_sec`. Then run:
```powershell
.venv/Scripts/python.exe -X utf8 intelligence_benchmark.py --traces traces.jsonl
```
The report includes tool-choice and completion accuracy, missing cases, median
latency, and p95 latency. Missing cases count as failures. Verification is
required for code tasks. Keep model/version/configuration and task fixtures
fixed when comparing reports. Trace labels require independent review.

Restart Jarvis to load code and default changes. An explicit effort setting in
the existing environment takes precedence.


### Live evaluation and recovery checks

The live fixture suite exercises the real Jarvis brain/Claude subscription with
36 tasks: memory questions, repository questions, independently verified JSON
artifacts, status-tool selection, and reasoning problems. Its MCP server offers
only disposable fixture tools. It cannot run a shell, read outside the workspace,
contact connected services, inspect the screen, or submit broker orders. Model
sessions are not persisted. Audio latency and unattended-worker behavior are not
measured by this suite. A live run consumes subscription allowance.

```powershell
.venv/Scripts/python.exe -X utf8 live_evaluation.py --run --efforts medium --output .agents/live-evaluation.json
.venv/Scripts/python.exe -X utf8 live_evaluation.py --run --efforts low medium high --comparison-only --output .agents/reasoning-effort-comparison.json
```

The second command uses identical cases and order for each effort, with a fresh
session per profile. Reports separate answer/artifact correctness from tool-use
coverage, retain observed replies, and include timing. Correct reuse of evidence
from an earlier turn is allowed. Fixture answer checks accept spoken number
words. These are controlled evaluations, not proof of quality on arbitrary work.
No default effort is automatically changed from a small evaluation sample.

Preflight startup tasks are cancelled and awaited during server shutdown. Owned
short-lived tool processes are killed and reaped before cancellation propagates.
Expired authentication during a user turn marks the brain unavailable until an
explicit restart after login is repaired. Non-finite rate-limit reset times and
invalid environment limits fall back to bounded defaults. Recovery tests include
repeated cancellation/Windows handle counts, stalled turns, startup shutdown,
auth expiry, and the existing disconnected-audio/backpressure suites.

### Recall validity and paraphrases

Recall adds controlled concept aliases and conservative unambiguous typo
matching while preserving exact matches first. It makes no embedding/model call.
Memory remains editable Markdown and no hidden vector index is maintained.
Optional body lines are interpreted as metadata:

```text
Topic: application database
Valid until: 2027-01-01
Supersedes: earlier-database-choice
The current application database is Postgres.
```

Explicitly expired or superseded notes are omitted from ordinary recall and
retained for queries containing historical/previous/expired/superseded. Multiple
current notes sharing an explicit Topic are flagged for confirmation. Metadata
is omitted from spoken excerpts. Index hooks are navigation; the brain is told
to check recall for mutable decisions. This policy does not infer that an old
note has expired merely from its age.

### Objective task acceptance

`POST /api/runs` and the voice `spawn_run` tool accept an optional `acceptance`
object. The criteria are snapshotted into the run before execution and carried
into retries. Example request field:

```json
{
  "acceptance": {
    "artifacts": [
      {"path": "report.json", "format": "json", "equals": {"count": 4}},
      {"path": "helper.py", "format": "python", "functions": ["normalize"]},
      {"path": "summary.txt", "format": "text", "contains": ["Results"]}
    ],
    "require_tests": true
  }
}
```

Checks inspect bounded project files and never execute generated Python or
arbitrary verification commands. Paths outside the project/private-data boundary
are refused. JSON can also require named top-level keys with `required_keys`;
`exists` checks file presence. A successful process with unmet criteria becomes
a failed run. Artifact hashes and check results are stored in `verification_json`
and the dashboard displays the result. Passing artifacts can support positive
learning; `require_tests` additionally requires correlated passing tool evidence.
Unspecified requirements remain outside the contract's claims.


The live artifact-pipeline check uses the real RunExecutor with only the same
restricted fixture MCP tools. It checks two valid tasks and deliberately asks
for an incorrect artifact to prove that process success cannot bypass acceptance:

```powershell
.venv/Scripts/python.exe -X utf8 scripts/evaluate_artifact_pipeline.py
```

Server restart now stops model/research services and awaits owned run drivers
before re-executing. A cancellation arriving during process creation is recorded
and the new child is terminated before it receives a prompt. An unfinished
shutdown aborts restart rather than abandoning an owned process. Test runs mock
startup environment probes unless they explicitly test preflight, so ordinary
API tests never launch the user's real CLI or login checks.
