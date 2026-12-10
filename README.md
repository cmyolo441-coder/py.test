<div align="center">

```
███████╗██╗   ██╗██╗    ██╗    █████╗  ██████╗ ███████╗███╗ ██╗████████╗
██╔════╝██║   ██║██║    ██║   ██╔══██╗██╔════╝ ██╔════╝████╗██║╚══██╔══╝
█████╗  ██║   ██║██║    ██║   ███████║██║  ███╗█████╗  ██╔██╗██║  ██║
██╔══╝  ██║   ██║██║    ██║   ██╔══██║██║   ██║██╔══╝  ██║╚██╗██║  ██║
██║     ╚██████╔╝██████╗█████╗██║  ██║╚██████╔╝███████╗██║ ╚████║  ██║
╚═╝      ╚═════╝ ╚═════╝╚════╝╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝  ╚═══╝  ╚═╝
```

<h1>FullAgent <sup><code>v4.4.4</code></sup></h1>

**Advanced Terminal AI Agent — Pure Python, Real Code, World-Class TUI**

<p>
  <a href="https://github.com/cmyolo441-coder/py.test/releases"><img src="https://img.shields.io/github/v/release/cmyolo441-coder/py.test?label=release&color=bd93f9&style=flat-square" alt="release"></a>
  <a href="https://github.com/cmyolo441-coder/py.test"><img src="https://img.shields.io/badge/python-3.9%2B-8be9fd?style=flat-square&logo=python&logoColor=white" alt="python"></a>
  <a href="https://github.com/cmyolo441-coder/py.test"><img src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows%20%7C%20Termux-50fa7b?style=flat-square" alt="platform"></a>
  <a href="https://github.com/cmyolo441-coder/py.test/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/pure--python-%23FFB86C?style=flat-square" alt="pure python"></a>
  <a href="https://github.com/cmyolo441-coder/py.test"><img src="https://img.shields.io/github/stars/cmyolo441-coder/py.test?style=flat-square&color=f1fa8c" alt="stars"></a>
  <a href="https://github.com/cmyolo441-coder/py.test/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-6272a4?style=flat-square" alt="license"></a>
</p>

*`Event-Sourced Kernel` · `Goal Contracts` · `Self-Healing` · `Temporal Kernel` · `40+ Slash Commands` · `118 Tools` · `Kios API`*

<p>
  <a href="#-install-binary--curl-one-liner"><b>Install</b></a> •
  <a href="#v441--deep-hidden-bug-hunt"><b>What's new in v4.4.1</b></a> •
  <a href="#-run"><b>Run</b></a> •
  <a href="#-what-it-can-do"><b>Features</b></a> •
  <a href="#-slash-commands"><b>Commands</b></a> •
  <a href="#-layout"><b>Layout</b></a>
</p>

</div>

---

> **Qoder-style chrome ✨ — naya welcome card, live agent board aur status HUD!**  
> `python main.py` chalate hi block logo + "Tips for getting started" card dikhta hai,
> aur kaam ke dauraan neeche ek permanent HUD rehta hai: mode chip, skills counter,
> live parallel-subagent board, model/effort/context footer aur agent count.

```
 ███████╗ █████╗                    ╭───── Tips for getting started ─────╮
 ██╔════╝██╔══██╗                   │ 1. Use AGENTS.md files to customize │
 █████╗  ███████║                   │ 2. /help for more information       │
 ██╔══╝  ██╔══██║                   │ 3. Ask coding questions, edit code… │
 ██║     ██║  ██║                   │ 4. Be specific for the best results │
 ╚═╝     ╚═╝  ╚═╝                   ╰─────────────────────────────────────╯
  FullAgent CLI v4.4.4
```

While a swarm is running the frame shows the Qoder-style board and footer:

```
 ≡ 8 Agents (8 running) ───────────────────────────── ↓ to manage
 ◉ Explore · Read fullagent/autopilot.py
 ◉ Code    · Edit fullagent/tui.py
   … +6 more · ↓ to manage
 COLLAB  ⇧Tab pilot · ◎ 8 running · 0 queued ── 0 skills
╭─ FullAgent ── ● DeepSeek V4.1 Flash Free ── ◈ extra high ── ◉ ctx 3% ─╮
│ ❯ type anything… the agent reads, writes, edits files, runs commands │
╰ ⏎ send · ⇧⏎ newline · / cmds · /diff live · ^T models · ^E effort ──╯
 ● DeepSeek V4.1 Flash Free · extra high · 1m context · ctx ░░░░░░░░░░ 3% · ~/Desktop
                           ◎ feat/tui-chrome · ◎ 8 agents | 8 running
```

| Key | Action |
|---|---|
| `Shift+Tab` | Toggle Pilot (L4 — safe tools run without asking; deletes still ask) |
| `Ctrl+O` | Expand / collapse tool output (`… +N more` rows) |
| `↓` on an empty prompt | Open the live agent dashboard (`/agents`) |
| `Ctrl+T` / `Ctrl+E` | Model / effort picker |

Every value in that frame is live state, not decoration. The board and both
agent counters read `ParallelSubagents.snapshot()`: only workers that are
running or queued right now are counted, `8 running` appears only when eight
workers are genuinely executing (the pool is 8-wide, matching the largest
`TaskGroup` batch), queued workers are shown separately, and the badge
disappears the moment the swarm finishes. Retained history from earlier
batches is never counted as live. The footer branch is the real
`git rev-parse --abbrev-ref HEAD` of the cwd, the mode chip names the real
autonomy level from `AUTONOMY_LEVELS` (L0 Observe … L5 Autonomous), the
skills counter is the real `SKILL.md` + forge registry (0 until you install
or author one), and the context meter is the live token estimate against
the model's real window (1m here). `<repo>/AGENTS.md` (plus ancestors and
`~/.fullagent/AGENTS.md`) is genuinely loaded into the system prompt as the
`PROJECT INSTRUCTIONS` context section — edit it and the next model call
sees the change.

The prompt is a **double-line box** (not full-screen). One application runs
for the whole session, so the box **never disappears** — while the model
works, the bottom border shows a live animated status:

```
╰ ⠹ thinking…  ·  Ctrl+C cancel ────────────────────────────────────────────╯
```

Tokens stream live above the box, tool calls appear as `⚙ name args` with
`✓`/`✗` results, and each turn ends with a stats line (`2.3s · 512→87 tokens`).

Streaming updates the unfinished-line preview on every token; only terminal
redraws are throttled (about 33 fps). Complete lines print without waiting for
the next token. Rapid submissions cannot overlap an active turn, including
final rendering and session saving. Completed file-change output prints
without artificial animation delays.

<details>
<summary><b>🖼️ Terminal Banner Preview (after <code>python main.py</code>)</b></summary>

```
 ███████╗ █████╗                    ╭───── Tips for getting started ──────────╮
 ██╔════╝██╔══██╗                   │ 1. Use AGENTS.md files to customize beh… │
 █████╗  ███████║                   │ 2. /help for more information            │
 ██╔══╝  ██╔══██║                   │ 3. Ask coding questions, edit code, run… │
 ██║     ██║  ██║                   │ 4. Be specific for the best results      │
 ╚═╝     ╚═╝  ╚═╝                   ╰──────────────────────────────────────────╯
  FullAgent CLI v4.4.4
  API key · built-in (Gwarden API)
  DeepSeek V4.1 Flash 1017  ·  high
  ~/Desktop  ·  session a1b2c3d4
 ❯ model  DeepSeek V4.1 Flash 1017   effort  high   autonomy  L3   session  a1b2c3d4
   / commands · Ctrl+T models · Ctrl+E effort · Shift+Tab pilot · Ctrl+O expand output
```

*Wide terminals get the side-by-side card; under 78 columns the tips card
stacks under the logo so nothing wraps or clips.*

</details>

## Install (binary — curl one-liner)

Single-file binaries — no Python needed:

| Platform | Install |
|---|---|
| Linux x64 | `curl -fsSL https://raw.githubusercontent.com/cmyolo441-coder/py.test/main/install.sh \| bash` |
| macOS (Apple Silicon) | download `fullagent-darwin-arm64` from the [latest release](https://github.com/cmyolo441-coder/py.test/releases/latest), `chmod +x`, move to /usr/local/bin |
| Windows x64 | download `fullagent-windows-x64.exe`, rename to `fullagent.exe`, put on PATH |
| Termux (Android) | `curl -fsSL https://raw.githubusercontent.com/cmyolo441-coder/py.test/main/install-termux.sh \| bash` |
| Any OS with Python 3.9+ | `pip install git+https://github.com/cmyolo441-coder/py.test.git` |

`install.sh` grabs the latest release binary automatically and falls back to
a pip install from source when no binary is published yet. Set `INSTALL_DIR`
to install elsewhere (e.g. `INSTALL_DIR=$HOME/.local/bin curl -fsSL … | bash`).

Releases are built by CI from `v*` tags ([build-binaries.yml](.github/workflows/build-binaries.yml)):
the binary is verified with `--version` **and** `--self-check` (every lazily
imported subsystem is resolved and an Agent is constructed) before the
release — with Linux x64, Windows x64, macOS arm64 binaries and a wheel —
is published. The current release is **v4.4.4**.

## Run

```bash
python main.py
```

(ya `python -m fullagent` — dono same hain)

## Provider and rate limits

`DeepSeek V4.1 Flash 1017` (Gwarden API) is the default configured model and works without
manually setting an API key. The app does not impose a five-requests-per-minute
client cap; when a provider returns a rate-limit response, it honors `Retry-After`
or waits with backoff and retries — bounded by a 600 s total-wait budget and
a 20-attempt cap per call, so a sustained 429 storm fails cleanly with an
error instead of looping (or sleeping one giant hint) forever. `Ctrl+C`
cancels any of these waits immediately. Providers still control their own
free-tier capacity and quotas, so the app cannot guarantee literally
unlimited service.

Browser automation is optional. Install it with `pip install 'fullagent[browser]'`
and `python -m playwright install chromium`; if system Chromium is already on
`PATH`, FullAgent can use it directly.

## What it can do

- **Files** — read (with line numbers), write, exact-string edit, list, info,
  create dirs, copy, move, delete
- **Shell** — run any bash command, capture exit code + stdout + stderr
- **Search** — regex search through file contents (ripgrep-style), glob files
- **Web** — fetch URLs, search the web
- **Agent loop** — the model keeps calling tools until the task is genuinely
  done (adaptive turn caps instead of a hard iteration wall mid-task), then
  summarizes
- **Temporal Kernel** — every message, tool call, result, and cost is an
  immutable, content-addressed event in an append-only log. State is a pure
  fold of that log, so you can rewind, fork, replay, and verify the timeline
- **Goal contracts** — a goal is a structured object with done-criteria
  clauses and anti-clauses; distance-to-done is a computed number, not a vibe
- **Memory** — closed tasks compress into structured episode records; failed
  approaches land in a dead-end ledger and are blocked deterministically
- **Judge** — claims are verified against reality with deterministic
  predicates (exit codes, file checks, regex) — never the model's own word
- **Parallel subagents** — 14 focused specialists run concurrently (12 model
  calls at once by default, groups up to 32 tasks, 64 queued + running) with per-task roles,
  independent context, bounded steps, live status, cancellation, named batches,
  consolidated result collection, and an audited handoff. `TaskGroup` handles
  parallel read-only review/research; `TaskWriteGroup` enables parallel coding
  through the existing permission gate, with distinct workspace path scopes,
  shell/deletion tools withheld, and a recovery snapshot before every delegated
  write. Workers stay on the selected configured model unless a model is
  explicitly selected; automatic model switching is disabled. The input box
  stays live while they run — follow-up messages are queued and drained one
  at a time after the current turn, never as concurrent `run_turn` loops.
  `TaskCollect`/`TaskOutput` waits on live workers are excluded from the
  turn's tool-time budget, so a parent turn cannot be stopped while its own
  subagents are still working.
- **Focus Mode** — deep work: `/focus 10` arms auto-continuation and the
  agent keeps working turn after turn until the goal closes, progress
  stalls, or the budget pauses. Every continuation decision is a sealed
  kernel event (`focus.tick` / `focus.stop`)
- **Rendered replies** — `/render on` streams the reply live in the
  border and prints the finished answer as rich Markdown
- **Instant triage** — tool errors show the healer's root-cause
  classification right on the result line
- **Audit export** — `/export md|html` writes a self-contained session
  report: timeline, tool stats, judge verdicts, per-model usage
- **Forecast** — `/forecast` projects turns-to-done from measured goal
  velocity and tokens-per-turn (numbers, not vibes)
- **Provider health** — `/health` shows model errors. Automatic model
  switching is disabled; provider failures stay on the selected model.
- **Notifications** — `/notify <webhook|file:path>` fires kernel events
  (goal closed, focus stop, workflow done…) to your sink
- **Session resume** — `/resume` lists branches/sessions; continue any
  of them with its conversation rebuilt from the event log
- **Turn scorecard** — every turn ends with deterministic quality
  metrics (errors, rework, verified claims) sealed as `turn.scorecard`
- **Live context meter** — the border shows real-time context-window
  usage (`ctx 37%`), and approvals show a real unified diff before you
  press `y`
- **AutoPilot** — the agent decides **for itself** what each turn needs and
  enables it automatically: goal mode when the request is a verifiable
  mission, real-time web when the question needs live data. Every decision
  is logged and shown live
- **Real-time web** — `web_search` hits DuckDuckGo with a Bing fallback and
  stamps every result with its retrieval time, so the agent answers with
  current facts, not stale knowledge

Risky tools (writes, edits, shell, delete, move, copy) ask for approval
**inside the app** — the bottom border becomes an approval bar:
press `y` (yes), `n` (no), or `a` (always). Toggle globally with `/approve`.
The **autonomy ladder** (`/autonomy 0-5`) controls how much the agent may do
without asking, from read-only observer to fully autonomous.

## v4.2 — live streaming, aurora prompt box, bigger swarm

- **Replies stream on screen, not in the prompt box.** The unfinished line
  of the reply (and the model's thinking, when shown) renders token by
  token in a live pane directly under the transcript. The prompt box
  border only shows a phase label (`thinking…` / `writing…`). Finished
  lines are committed to the scrollback word-wrapped; code fences keep
  soft wrapping so copied code never gains fake newlines.
- **Aurora prompt box.** Gradient border that flows while a turn runs,
  placeholder hint in an empty prompt, borders on every row of a
  multi-line prompt, one-row height when empty. Turn the gradient off with
  `"aurora_border": false` in the config `extra` block.
- **Signature.** `BITTU CHAUHAN` is on the welcome screen and pinned in
  the HUD row above the prompt.
- **Swarm.** Up to 32 tasks per `TaskGroup` / `TaskWriteGroup`, 12 model
  calls at once by default (`swarm_concurrency`, max 32), 64 workers
  queued + running (`swarm_capacity`, max 96), 40 steps and 200 tool calls
  per worker. The dashboard adds a throughput sparkline, ETA, slot usage,
  per-role chip colours and a moving highlight on running bars; the
  compact board shows whole-swarm progress in its header.

### v4.2.1 — terminal traffic fix

4.2.0 animated the gradient border every frame, which sent ~43 KB/s of
repaint to the terminal for the whole turn (4.1.5: 2–5 KB/s) and made the
UI lag on remote, Docker and phone terminals. The gradient is now static
(`"aurora_flow": true` opts into a slow drift), the thinking counter no
longer freezes at `6.0k chars`, long streams no longer re-wrap every row
on every token, and the status bar shows the real speed of the last 5
seconds — or `⏳ provider silent Ns` when the provider stops sending.

### v4.2.2 — stop-and-go streams and false "stream stalled"

- A stream that is not sent with chunked framing was read 512 bytes at a
  time, so tokens (and the provider's keepalives) reached the app in
  bursts — events sent every 100 ms arrived up to 1000 ms apart. Bytes are
  now delivered as they arrive (measured lag: 1 ms).
- Streams ask for uncompressed events (`Accept-Encoding: identity`), so a
  compressing proxy cannot hold tokens back until a block fills.
- The stall watchdog waits 180 s instead of 60 s: a model that thinks for
  more than a minute without sending anything no longer dies with
  `stream stalled: no data for 60s`.
- Printed lines are flushed every 0.1 s instead of 0.2 s.

### v4.2.3 — render-loop crash

4.2.1's speed readout iterated a deque on the UI thread while the turn
thread appended to it: `deque mutated during iteration` escaped into the
event loop and froze the session on "Press ENTER to continue". The
counter is now lock-guarded, and every chrome renderer and layout filter
is wrapped so an exception in one can never reach the event loop (the
last good frame is reused and the error is logged). The
`terminal doesn't support cursor position requests (CPR)` warning is no
longer printed.

### v4.4.2 — OpenCode free models via the local CLI bridge

OpenCode's free Zen models (`muse-ember-1.1-free`, `deepseek-v4.1-flash-free`,
`big-pickle`) now work in FullAgent through the **`opencode-cli` provider**:
FullAgent spawns the official `opencode` binary (`run --standalone --agent
plan --format json`, in an empty temp cwd) as its model backend — the same
pattern as the Devin CLI provider. This matters because the free allowance
is granted to the official client's traffic: direct API-key calls to the
same free models return `429 FreeUsageLimitError` even with the correct key,
endpoint and headers (verified live), while the binary's own requests
succeed. The bridge flattens history via the Devin prompt builder, parses
`<tool_call>` markup back into structured tool calls, and streams text
events to the UI. Requirements: `opencode` on PATH (or
`FULLAGENT_OPENCODE_BIN`) and a logged-in OpenCode account
(`opencode auth login`). No API key is stored by FullAgent for this
provider.

### v4.4.4 — CLI-bridge tool calls no longer strand as raw markup

The `devincli`/`opencodecli` tool-call parser used to fail silently on
the most common real-world shape: a large `write_file` whose JSON
`content` contained raw newlines or unescaped quotes (strict JSON
rejects both). The whole `<tool_call>` block then came back as plain
assistant text — the user saw raw markup dumped in the terminal, the
turn "finished" after ~2 minutes, and **no file was written**. Fixes:

- JSON decoding is now `strict=False` (raw control characters inside
  strings are tolerated), and a schema-aware salvage recovers
  almost-JSON bodies: declared argument keys bound the values, each
  key accepted once so look-alike text inside file content can't split
  it, and only `\\"` is unescaped in raw mode so legitimate backslash
  sequences in code (`\\d`, `\\n` in string literals) survive intact.
- The OpenCode bridge now instructs the model to prefer the
  escaping-free `<arg_key>/<arg_value>` form for multiline/large
  arguments, and to write files over ~200 lines in marker-appended
  chunks (`# __APPEND_NEXT__` + `edit_file`) instead of one giant call.
- `<tool_call>` markup is hidden from the live token stream (the UI
  renders tool events itself), and an unparseable call is retried once
  silently with a format correction instead of ending the turn.

Verified live through the bridge (muse-ember-1.1-free): a generated
`write_file` executes and compiles; all parser regression cases
(valid JSON, raw newlines, unescaped quotes, arg-tag form, look-alike
keys inside content) pass.

### v4.4.3 — every working OpenCode free model

All remaining Zen free models were tested live through the bridge and
added: `flint-v1.1-free`, `hy4-flash-free`, `iceman-free`,
`mimo-v2.6-flash-free`, `nemotron-3.5-lightning-free`,
`nemotron-3.5-super-vl-free`, `seaglass-alpha-free` and
`subq-savant-1.4-free` (4M context) — eleven `opencode-cli` models in
total. `jev-1.13-free` is listed by `/models` but unavailable in the
CLI registry, so it is deliberately not shipped.

## v4.4.1 — deep hidden-bug hunt

Nine parallel audit subagents swept the whole codebase (core runtime, TUI,
tools/subagents, config/state, security/sandbox, network/MCP, jobs/
background, engines/misc, and the full test suite). Every finding was
reproduced, verified, and fixed — no drive-by refactors.

**Verification:** test suite **901 passed / 0 failed** (baseline was
897 passed / 3 failed — all three root-caused and fixed), and
**152 module self-tests pass** (`python run_selftests.py`; the runner now
recurses into subpackages like `promptcore/` and `enforcex/`, which were
previously invisible to it). Binaries for v4.4.1 are built by CI from the
`v4.4.1` tag (Linux/Windows/macOS + wheel) and verified with `--self-check`
before publishing.

Highlights by area:

- **Security** — permission deny-rules and permission modes are now
  actually enforced in the tool-execution path (they were registered but
  never consulted); the sandbox probe uses the real bwrap command (it
  false-negatived on merged-usr hosts and silently downgraded to a plain
  shell), sandboxed/hook/plugin children get an env **allowlist** instead
  of the full secret-laden parent env, and captured output is spool-capped.
  `webfetch` fails closed on DNS errors, blocks IPv4-embedded IPv6 forms
  (`::/96`, 6to4, NAT64), and dials the validated IP at connect time (no
  check-then-re-resolve TOCTOU). The binary updater verifies size + SHA-256
  before replacing the executable. `apply_patch` is transactional
  (validated deletions, grouped sections, rename support, rollback on
  write failure); symlink delete/move/restore acts on the link, never the
  target tree. The taint analyzer now seeds parameters, resolves import
  aliases, tracks tuple/subscript/attribute targets and merges branches.
- **Core/kernel** — one non-UTF-8 byte in the event log no longer bricks
  it; fold extension is failure-atomic (no double-counted cost on a poisoned
  log); rate-limit retries are bounded by attempts *and* a pre-sleep
  budget check (`Retry-After: 0` forever, or a 3600 s hint, can no longer
  loop/sleep unbounded); tool timeouts signal cooperative cancellation;
  snapshot-before-write fails closed.
- **Jobs/cron/background** — cron DST fall-back can no longer store a
  `next_run` in the past and refire every poll; due slots are claimed with
  an atomic CAS (two schedulers on one DB can't double-fire); missed slots
  fire exactly one coalesced catch-up; job recovery skips still-live jobs
  and claims pending rows atomically; cancel escalates to SIGKILL for the
  whole process group even when the leader already died.
- **State/session** — `config.json`'s two writers merge instead of
  reverting each other; compaction carries the previous summary forward
  and never installs an un-compacted fallback; checkpoints capture file
  state at create time (not first-note) with symlink-safe atomic restore;
  session switching prefers the JSON snapshot (tool history preserved)
  and falls back to an archive-backed event scan past the RAM window;
  session-scoped trackers (cost, checkpoints, todos) reseat on
  switch/resume.
- **Engines** — skill/synth validation gates reject aliasing escapes
  (`e = eval`, `Path.read_text`) and run definition/tests under hard
  timeouts; violated anti-clauses/invariants block `ACHIEVED` closure;
  `AGENTS.md` truncation drops weakest-first so the nearest project's
  rules survive the cap; relevance floors, ReDoS-bounded regex checks,
  and dozens of crash-class edge fixes (inf/NaN validation, surge-safe
  encodings, malformed-log coercion).
- **TUI** — approval state can no longer leak on a print failure; `/exit`
  and Ctrl+D refuse mid-turn; `/theater cf` no longer mutates the global
  log branch; ANSI/control sequences from model/tool/file text are
  stripped before reaching the terminal; subagent stopping moved off the
  key-handler thread; the swarm pulse obeys app shutdown; borders fit
  real terminal widths (approve bar, busy tail, overlays, live pane);
  `run()` teardown is finally-guarded with SIGTERM/SIGHUP handling.

## Keys

| Key | Action |
|---|---|
| `Enter` | send |
| `Enter` while a turn is running | queue a follow-up; it starts after the current turn finishes |
| `Esc+Enter` | newline inside the box |
| `/` | slash-command completion menu |
| `Ctrl+T` or `/model` | model selector |
| `Ctrl+E` or `/effort` | effort selector |
| `↑↓` / `PgUp` / `PgDn` / `Tab` / `Home` / `End` | navigate selectors **and** the `/` completion menu |
| `Ctrl+R` | search input history |
| `Ctrl+L` | clear screen |
| `Ctrl+X Ctrl+E` | open input in $EDITOR |
| `Ctrl+C` | cancel a running turn (mid-stream) / clear input |
| `Ctrl+D` | quit |

## Slash commands

`/model` `/effort` `/help` `/history` `/new` `/save` `/approve`
`/reasoning` `/usage` `/clear` `/about` `/exit`

- `/agents` — rich crew dashboard; `/agents roles` shows specialist modes;
  `/agents detail <id>` inspects one worker; `/agents results [batch-id]`
  collects a batch; `/agents spawn [role] <read-only task>` starts one;
  `/agents wait [id|all]` waits up to 30 seconds; `/agents stop <id|all>`
  requests cancellation. Use natural-language tasks for parallel read-only work
  and approved, file-scoped coding delegation.

Event-log commands:

- `/goal set <statement> | <clause1> | <clause2>` — set a goal contract
  (prefix a clause with `!` to make it an anti-clause);
  `/goal done <clause>` · `/goal status` · `/goal clear`
- `/autonomy <0-5>` — observer → advisor → assistant → collaborator (default)
  → pilot → autonomous
- `/state` — live projection of the event log (cost, goal, dead-ends, verdicts)
- `/rewind <seq>` — rewind the timeline (bare `/rewind` lists recent seqs)
- `/fork [name]` — branch the timeline and continue on the fork
- `/verify` — verify the event log's Merkle spine
- `/memory` — recent episodes + dead-end ledger
- `/judge <type> <arg>` — deterministic check (`exit_code`, `file_exists`,
  `file_contains`, `file_matches`, `command_output_contains`), or pass a full
  JSON predicate
- `/auto [on|off|status]` — the AutoPilot self-routing brain (on by default)
- `/prompt [main|master|list]` — choose the system prompt: `main` (compact)
  or `master` (adds the optional `project.txt` specification when present)
- `/mastermind` — the prompt-coherence ledger (sealed prompts, gate,
  composed context, lineage)
- `/dashboard` — live observability: cost, goal, councils, router, spec,
  memory, health in one screen
- `/router` — task classification and routing history; model: DeepSeek V4.1 Flash 1017
- `/spec` — speculative execution: prefetch stats + hit-rate
- `/recall <question>` — semantic (meaning-based) memory recall
- `/mission [start|tick|list|abandon]` — daemon mission control
- `/heal` — self-healing ledger: root causes captured + healed
- `/skills` — the skill forge: self-authored, safety-gated tools
- `/focus <1-20>` — deep-work mode: auto-continues until done · `/focus off`
- `/render [on|off]` — rendered-markdown replies (streaming stays live in the border)
- `/council <proposition>` — convene an adversarial debate
- `/analyze <path>` — static analysis: taint flows, complexity, cycles
- `/graph [index|query|impact]` — knowledge graph of code + session
- `/coverage` — real line-coverage ledger (sys.settrace)
- `/fuzz` — property-based fuzzing ledger: crashes + shrunk reproducers
- `/mutate <file> <suite-cmd>` — mutation testing: can your tests catch bugs?

## Effort levels

`low` · `medium` · `high` · `extrahigh` · `ultrahigh` — each raises max
tokens, temperature, and reasoning effort.

## Models & providers

Nineteen models ship across six providers:

| Model | Provider | Tag | Context |
|---|---|---|---|
| `deepseek-v4.1-flash-1017` (default) | Gwarden | gwarden | 1.0m |
| `gemini-4-argon` | Gwarden | gwarden | 1.0m |
| `mistral-large-4` | Kios | kios | 262k |
| `ernie-5.5-flash-preview` | Kios | kios | 128k |
| `mistralai/mistral-large-4-1t-a52b` | NVIDIA | nvidia (BYOK) | 262k |
| `baidu/ernie-5.5-flash-preview:free` | Naga | naga · free | 1.0m |
| `inclusionai/ling-3.2-flash:free` | Naga | naga · free | 1.0m |
| `swe-2-flash-medium` | Devin CLI | devin · free | 262k |
| `muse-ember-1.1-free` | OpenCode CLI | opencode · free | 1.0m |
| `deepseek-v4.1-flash-free` | OpenCode CLI | opencode · free | 200k |
| `big-pickle` | OpenCode CLI | opencode · free | 200k |
| `flint-v1.1-free` | OpenCode CLI | opencode · free | 262k |
| `hy4-flash-free` | OpenCode CLI | opencode · free | 1.0m |
| `iceman-free` | OpenCode CLI | opencode · free | 262k |
| `mimo-v2.6-flash-free` | OpenCode CLI | opencode · free | 200k |
| `nemotron-3.5-lightning-free` | OpenCode CLI | opencode · free | 262k |
| `nemotron-3.5-super-vl-free` | OpenCode CLI | opencode · free | 1.0m |
| `seaglass-alpha-free` | OpenCode CLI | opencode · free | 1.0m |
| `subq-savant-1.4-free` | OpenCode CLI | opencode · free | 4.0m |

`deepseek-v4.1-flash-1017` is the fastest route we measured
(~1s to first token); it is the default and runs with reasoning disabled so
answers stream immediately. Unknown or retired model ids fail immediately
instead of retrying the provider's 503 for ~14s.

Zero-config: API keys for Kios, Gwarden and Naga are embedded in the build,
so they work right after installation with no setup. Override anytime via the
`<PROVIDER>_API_KEY` environment variable or `~/.fullagent/<provider>_api_key`
(keep the file private); the env var takes precedence, then the key file,
then the embedded key. A key file that exists but is not valid UTF-8 fails
closed (no key) instead of silently falling back to the embedded one, and
`FULLAGENT_DISABLE_EMBEDDED_KEYS=1` opts out of the embedded keys entirely
for a process. NVIDIA is BYOK-only — set `NVIDIA_API_KEY` to enable
`mistralai/mistral-large-4-1t-a52b`. The Devin provider uses your local
`devin auth login` session (`devin acp`), no key needed.

| Provider | Base URL | Key required? |
|---|---|---|
| Kios API | `https://kiosapi.com/v1` | No (embedded zero-config key) |
| Gwarden API | `https://gwarden.su/v1` | No (embedded zero-config key) |
| NVIDIA API | `https://integrate.api.nvidia.com/v1` | Yes (`NVIDIA_API_KEY`) |
| Naga API | `https://api.naga.ac/v1` | No (embedded zero-config key) |
| Devin CLI | `devin://local` | No (`devin auth login` session) |
| OpenCode CLI | `opencode-cli://local` | No (`opencode auth` login; local binary required) |

`/models list` shows configured models; `/model` or Ctrl+T opens the selector.
The turn stays on its selected model during an outage; no automatic provider
or model failover is performed.

Config (model, effort, auto-approve) persists in
`~/.fullagent/config.json`; sessions save to `~/.fullagent/sessions/`.
If `~/.fullagent` is not writable, state transparently falls back to
`$TMPDIR/fullagent-<uid>` — the app never crashes on a read-only home.

## Layout

```
main.py            launcher — python main.py
fullagent/
  __init__.py      package
  config.py        providers, models, effort levels, paths
  systemprompt.py  the ONE home of every system prompt (single source)
  mastermind.py    prompt coherence: sealed vault, gate, composer, lineage
  tools.py         17 core tools: files, shell, search, real-time web (118 registered on the agent)
  client.py        streaming OpenAI-compatible client (SSE, retries, cancel)
  devincli.py      Devin CLI backend — `devin acp` subprocess as a model
  opencodecli.py   OpenCode CLI backend — free Zen models via `opencode run`
  agent.py         agent loop: LLM <-> tools, event-sourced on the kernel
  kernel.py        Temporal Kernel: append-only, content-addressed event log
  memory.py        episodic memory + dead-end ledger (fold-derived)
  goal.py          goal contracts with machine-checkable done-criteria
  judge.py         deterministic verification predicates (no LLM judging)
  roles.py         role capability catalog for deterministic planning
  workflows.py     saved multi-step pipelines — phased orchestration (serial steps)
  autopilot.py     self-routing: auto goal mode / real-time web
  router.py        task classification and routing through Union Alpha
  semantic.py      semantic vector memory — meaning-based recall
  speculate.py     speculative execution — prefetch read-only tool calls
  dashboard.py     live observability — real-time ledger projection
  daemon.py        mission control — resumable long-running missions
  healer.py        self-healing — root-cause capture, fix, retry, lesson
  skills.py        skill forge — self-authored, safety-gated tools
  council.py       adversarial debate — thesis/antithesis + blind judge
  taint.py         static analysis — taint flows, complexity, import cycles
  kgraph.py        knowledge graph — entities + typed relations, impact
  cov.py           real line coverage — sys.settrace measurement
  fuzz.py          property-based fuzzing — generators + crash shrinking
  mutate.py        mutation testing — AST mutants vs the test suite
  tui.py           persistent double-line box, overlays, streaming, approval
  __main__.py      entry point
```

The event log lives at `~/.fullagent/eventlog.jsonl` (override the directory
with `FULLAGENT_HOME`). Each module ships a self-test
(`python -m fullagent.kernel`, `.memory`, `.goal`, `.taint`, …) — run them
all, including the `promptcore/` and `enforcex/` subpackages, with:

```bash
python run_selftests.py        # 152 module self-tests, isolated subprocesses
python -m pytest tests -q      # 901 tests
```

CI ([build-binaries.yml](.github/workflows/build-binaries.yml)) runs both
suites on every `v*` tag before building release binaries.

## System prompts — one file, one delivery path

Every system prompt the model ever sees lives in **`fullagent/systemprompt.py`**
and nowhere else — the module imports it. Three structural guarantees:

- **Single source of truth.** Edit a prompt in `systemprompt.py` and it
  changes wherever the main agent requests are built.
- **One system message.** `systemprompt.with_system()` guarantees exactly
  one system message, at position 0. Mid-history "system" hints are removed
  because providers merge them inconsistently — the sealed prompt is the
  only system voice.
- **Wire-level integrity.** `PromptGate.seal_wire()` runs on the exact
  payload about to be sent (after pruning, budget capping and compaction
  retries). It re-seats a missing or tampered prompt and records the
  restore in the event log.
- **Live reload.** The vault watches `systemprompt.py`'s
  `(mtime_ns, size)`. Edit the file in a running session and the next
  `resolve()` reloads the module and re-seals changed prompts — no restart.
  Runtime-registered prompts survive the reload. A broken edit is logged
  as `prompt.reload_failed` and the last good prompt stays in force.

> **Source vs installed binary.** Editing `systemprompt.py` only affects a
> run started from this checkout (`python3 main.py`). The standalone release
> binary and a `pip install` carry their own bundled copy of `fullagent/`;
> they will not see edits in your clone. Run from source while iterating on
> prompts, or reinstall after editing.

Two prompts ship in the registry, switchable live with `/prompt`:

| Name | Size | What it is |
|---|---|---|
| `main` | ~5k chars | the compact sovereign-agent prompt (default) |
| `master` | `main` + optional spec | MAIN plus `fullagent/project.txt` when that optional file is present; otherwise it degrades to MAIN (no empty banner) |

The file also owns every non-conversational prompt: `subagent_prompt()` for
delegated workers, and `INTERNAL_RULES` plus task builders for subsystem
model calls (daemon steps, council/debate speakers, the fast dual path, the
work compiler and program synthesis). Those internal calls share one base
contract but keep their strict output formats — the compiler still returns
only JSON, the synthesizer only source.

Add more prompts later by dropping a constant in `systemprompt.py` and
registering it in the `PROMPTS` map (or call `register()` at runtime).

## Output budget — 200k tokens

Every effort level requests **200,000 output tokens** (`config.MAX_TOKENS`).
The client clamps requests to the Kios backend's **131,072-token** completion
ceiling and the remaining context window before sending them to Kios.

## Mastermind — coherence, not coercion

`fullagent/mastermind.py` makes the prompt the coherent center of every
request. It does not, and cannot, override a model's own safety training or
a provider's server-side policy — if a request is refused upstream, no
client-side prompt layout changes that. What it *does* guarantee is that the
prompt you edit is the prompt that is actually sent. Four deterministic
mechanisms:

| Mechanism | What it does |
|---|---|
| **PromptVault** | Every prompt is sealed with a sha256 fingerprint and recorded in the event log. Prompts registered at runtime are sealed on demand; a changed prompt is re-sealed — no stale copy is ever served. |
| **PromptGate** | The turn-start door to the model. `gate.dispatch()` guarantees `messages[0]` carries the sealed prompt byte-for-byte at the front, re-seats it if anything shadowed it, and seals a `prompt.dispatch` lineage event. |
| **Wire gate** | `gate.seal_wire()` runs on the exact payload at send time, after `prune_messages`, `bound_prompt`, prewarm and compaction rebuilds. It enforces one system message at index 0, removes every competing mid-history system message, and restores a dropped or tampered prompt. Restores are recorded as `prompt.wire_restore`; cleanups as `prompt.wire_clean`. |
| **CoherenceComposer** | Live context (constitution, goal, web mode, memory) is composed beneath the sealed prompt as one document. Each section is framed as *input to* the prompt, ordered by authority and deduplicated, so it cannot pose as a second policy. |

The agent loop no longer injects "[MANDATORY COMPLIANCE]" user messages or
mid-history system hints. Those compete with the real prompt and are
discounted by modern models; runtime guidance now travels in the user
channel, explicitly tagged as subordinate. Inspect the live ledger with
`/mastermind`.

## v3 — eight advanced subsystems

All eight are event-sourced on the same Temporal Kernel: every decision,
prediction, heal, skill and verdict is a sealed event, and every status
view is a pure fold. Nothing keeps private state, so nothing can drift
from the log.

| Module | What it does | Command |
|---|---|---|
| **router.py** | A deterministic difficulty classifier scores each task and records routing decisions. This build routes all tasks to Union Alpha; no alternate models or cost-saving switches are available. | `/router` |
| **semantic.py** | Hippocampus 2.0. Every episode, fact and dead-end is embedded via signed feature hashing (stdlib only, no numpy) and recalled by cosine similarity — "how did we solve a similar problem before?", including remembering what *failed*. The index is a pure projection of the log and refreshes itself. Recall is injected into the memory context section each turn. | `/recall <q>` |
| **speculate.py** | While the model thinks, the agent predicts the read-only calls it will likely make (paths in your message, search verbs, siblings of recent reads) and prefetches them in a background pool. When the model actually asks, the result is served from cache — a hit instead of an execution. Only whitelisted read-only tools can ever be prefetched; a speculative write is structurally impossible. | `/spec` |
| **dashboard.py** | The X-ray: cost, tokens, goal progress bar, council activity, routing spend, speculation hit-rate, memory counts, verdicts, loop alerts and budget events — one screen, always agreeing with the kernel because it is a fold. | `/dashboard` |
| **daemon.py** | Mission Control. A mission is a queue of steps advanced one tick at a time; every attempt is sealed *before* execution and every tick checkpoints, so a restart resumes with attempt counts intact (a crash mid-step still counts against its retry budget). A step that exhausts its retries BLOCKS the mission visibly — never silently skipped. Wake conditions are deterministic fold predicates over events sealed since the last daemon event. | `/mission` |
| **healer.py** | When a tool fails, the healer captures the error, classifies it against a root-cause taxonomy (16 patterns; unknown is honest, never guessed), and seals the lesson. With a fixer + recheck attached it runs the full loop: fix → re-run the original check → only a green re-run counts as healed. Every tool error in the agent loop is captured automatically. | `/heal` |
| **skills.py** | The self-evolving tool author. A new skill (Python function) passes four gates before it can run: parse → shape (entry fn + docstring) → safety (AST scan: no subprocess/eval/exec/forbidden imports/dunder access/globals — and no *aliasing* of forbidden names or filesystem reads either) → its own shipped test cases, all under hard timeouts so a non-terminating draft can't hang the gate. Passing skills persist to `~/.fullagent/skills/` and register as live tools; failures are sealed with the exact reason. | `/skills` |
| **council.py** | Adversarial debate for high-stakes calls: THESIS argues for, ANTITHESIS argues against and must attack the thesis's strongest point, then a BLIND judge sees only the two anonymised arguments (never the question's framing) and decides on argument strength alone. Verdicts carry winner, confidence and reason. | `/council <q>` |

## v4 — five professional engineering subsystems

Same discipline as v3: pure stdlib, deterministic, no model calls, every
result sealed into the Temporal Kernel as an event, every status view a
pure fold. These are real engineering tools, not estimates.

| Module | What it does | Command / Tool |
|---|---|---|
| **taint.py** | Real static analysis over the AST (not regex): taint tracking from declared sources (input, env, network, file reads) to sinks (eval, exec, subprocess, sql, writes) with the exact propagation path; cyclomatic complexity per function with hotspots; module-level import-cycle detection via iterative DFS. | `/analyze <path>` · tool `analyze_code` |
| **kgraph.py** | The knowledge graph: entities (modules, functions, classes, files, goals, episodes, facts) and typed relations (defines, calls, imports, touches, learned) built straight from the AST and the event fold. Queries are real graph operations — BFS reachability, reverse lookups, and impact sets ("what breaks if I change X?"). | `/graph [index\|query\|impact]` · tools `graph_index`, `graph_query`, `graph_impact` |
| **cov.py** | Genuine line coverage, not an estimate: `sys.settrace` (the same hook `coverage.py` uses) records every executed line of the target while a subject runs, compared against executable lines derived from the AST. The trace only records — never alters control flow — and is always restored. | `/coverage` · tool `measure_coverage` |
| **fuzz.py** | Property-based fuzzing: typed generators (int, str, list, dict, bytes) biased toward boundaries (0, -1, empty, huge, unicode), plus mutated inputs. Crashes are SHRUNK to a minimal reproducer — the difference between "it crashed somewhere" and "here is the smallest input that breaks it." Deterministic under a seed. | `/fuzz` · tool `fuzz_target` |
| **mutate.py** | Mutation testing — answers what tests alone cannot: *can your tests actually catch bugs?* AST NodeTransformers generate real mutants (operator flips, condition negations, broken returns); the suite runs against each. Killed = suite caught it; survived = a real hole. Score = killed / (killed + survived). The original file is always restored. | `/mutate <file> <suite-cmd>` |

---

<div align="center">

**FullAgent** — *Pure Python · Event-Sourced · Self-Healing*

`python main.py` → banner · `~/.fullagent/config.json` → persistence · `FULLAGENT_HOME` → override

</div>
