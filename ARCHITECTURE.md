# Duende Architecture

*A Claude-Code-class coding agent that runs entirely on one laptop — no cloud, no
API keys. An open-weights 35B model is the brain; everything else in this repo is
the **harness** that makes an imperfect brain reliable.*

---

## The one idea behind everything

> **We can't buy a better brain. So we build a better harness.**

A coding agent is a loop: think → act → look at the result → think again, for
dozens of steps. Loops punish small mistakes. A model that is 90% reliable *per
step* finishes a 20-step task only ~12% of the time. At 97% per step it finishes
~54%. We're running the best open model that fits an 8 GB laptop GPU — we can't
make it smarter. **Every extra point of reliability has to come from the code
around it.** That code is Duende.

So the whole project splits into two things:

```
        THE BRAIN                        THE HARNESS
   (one open-weights model)        (everything in duende/)
   plans, writes code, decides     runs the loop, keeps it safe,
   what to do next                 stops it forgetting, teaches it
        ~3% of the repo                    ~97% of the repo
```

---

## The big picture

```
┌───────────────────────────────────────────────────────────────────────┐
│  YOUR LAPTOP — every box below runs locally, offline                    │
└───────────────────────────────────────────────────────────────────────┘

        you type a request
              │
              ▼
     ┌──────────────────┐    The face. Prints replies, streams the model's
     │   REPL  cli.py    │    thinking, runs /commands, and pops up a Y/n
     └────────┬─────────┘    menu before anything risky.
              │
              ▼
 ╔═════════════════════════════════════════════════════════════════════╗
 ║   THE LOOP   agent.py                              "the harness"     ║
 ║                                                                     ║
 ║     ┌─────────────────────────────────────────────────────┐        ║
 ║     │  1. ask the brain: what next?                        │◀──┐    ║
 ║     │  2. brain answers with a TOOL CALL  ──► run it       │   │    ║
 ║     │  3. feed the result back into the chat  ─────────────┼───┘    ║
 ║     │     …repeat until the brain replies in plain text    │        ║
 ║     └─────────────────────────────────────────────────────┘        ║
 ║                                                                     ║
 ║   Every step is wrapped in GUARD RAILS that catch the ways a small   ║
 ║   model goes wrong (repair · verify · loop-detect · permissions).   ║
 ╚══════╤═══════════════════╤════════════════════╤═════════════════════╝
        │                   │                    │
        ▼                   ▼                    ▼
 ┌─────────────┐    ┌────────────────┐    ┌──────────────────┐
 │  THE BRAIN  │    │     TOOLS      │    │     MEMORY       │
 │   llm.py    │    │   tools/*.py   │    │   context.py     │
 │             │    │                │    │                  │
 │  Ollama →   │    │ read / write / │    │ watches how full │
 │ qwen3.6 35B │    │ edit · search  │    │ the window is,   │
 │  + 4B helper│    │ run_command    │    │ writes notes to  │
 │             │    │ use_skill      │    │ disk, prunes old │
 │  the smarts │    │  the hands     │    │ turns   the log  │
 └─────────────┘    └────────────────┘    └──────────────────┘
        ▲                   │
        │                   ▼
        │           ┌────────────────┐    Playbooks the agent reads on
        └───────────┤    SKILLS      │    demand — and can write for itself.
                    │  skills/*.md   │    (learn → save → reuse)
                    └────────────────┘

  Running quietly under all of it:  trace.py → .duende/trace/*.jsonl
  (one line per step, so you can watch a live run or debug a crash)
```

---

## One turn, step by step

This is what actually happens when you ask for something:

```
  you ▸ "add a /health endpoint to app.py and prove it works"
         │
         ▼
   ┌──────────────────────────────────────────────────────────┐
   │   brain thinks, then emits tool calls one at a time:      │
   │                                                           │
   │     read_file("app.py")            ┐                      │
   │     edit_file("app.py", …)         │  each call passes    │
   │     run_command("pytest")          │  through the guard   │
   │     …                              ┘  rails before it runs│
   └──────────────────────────────────────────────────────────┘
         │  brain stops calling tools and answers in words
         ▼
  duende ▸ "Added /health. Ran pytest: 3 passed. Done."
```

The brain never talks to your files or shell directly — it can only *ask* for a
tool, and the harness decides whether and how to run it. That gap is where all
the safety and reliability live.

---

## What each part does, and why it's needed

### The conversation — what you touch
| File | What it does | Why it's needed |
|---|---|---|
| `cli.py` | The REPL: renders output, streams thinking, hosts `/plan` `/compact` `/stats` etc., shows permission menus. | A human has to drive the agent and *watch* it work. |
| `ui_input.py` | The input line — multiline paste, command history. | Pasting a traceback shouldn't accidentally submit half of it. |
| `terminal_setup.py` | `/terminal-setup`: teaches Windows Terminal a real Shift+Enter. | Small quality-of-life fix so newlines work like people expect. |

### The engine — the loop itself
| File | What it does | Why it's needed |
|---|---|---|
| `agent.py` | **THE LOOP.** Runs each turn, dispatches tools, applies every guard rail and budget. | This *is* the product. Reliability is won or lost here. |
| `llm.py` | Talks to the model through Ollama; swappable backend; reports real token counts. | Isolates the agent from the runtime, and lets us *measure* context use instead of guessing. |
| `prompts.py` | Builds the system prompt: rules, environment, the plan, memory, git policy. | The model's standing instructions — its "how to behave." |
| `config.py` | Every knob in one dataclass (models, context size, budgets, allowlists). | One source of truth; a `duende.toml` can override any of it. |
| `tools/` | The hands: `fs.py` (read/write/edit/list), `search.py`, `shell.py`, `skills.py`. | A model that can't act can't code. Each tool validates its own inputs. |

### Staying safe — the guard rails
| File | What it does | Why it's needed |
|---|---|---|
| `permissions.py` | Classifies every shell command **safe / caution / danger** by pattern (no model call) and asks before anything it doesn't positively recognize. | The agent runs real commands on your machine. Auto-approve only the known-safe. |
| `ui_choice.py` | The single-keypress approval menus (run once · allow for session · always · deny-with-a-reason). | Fast, low-friction human approval. |
| `git_guard.py` | Hard rules on git: personal identity only, never push to `main`, no force-push, never commit a `.env`/key. Can't be overridden. | Git is the highest blast-radius tool — a wrong push can't be taken back. |
| `git_policy.py` | Remembers *which* GitHub account to use (asked once, saved outside the repo). | Keeps work and personal identities separate, with zero personal data in the code. |
| `snapshots.py` | Copies a file's original bytes before the agent's first edit to it. | The **undo** an autonomous agent can't ask for. Learned the hard way. |
| `reaper.py` | Puts the agent in a Windows **job object** so every helper it starts — including ones `Start-Process` detached out of our tree — dies when the run does, and names them on the way out. | An agent that verifies its work starts servers and browsers. Six of them survived Session 10 and held the ports the *next* run needed. Membership is by descent, so it can never kill a process the agent didn't start. |
| `proc_guard.py` | Refuses process kills that match by **name** (`Stop-Process -Name`, `taskkill /IM`, `pkill`, `killall`). Kill-by-PID is untouched. | `Stop-Process -Name python -Force`, written as routine cleanup after a test server, killed the harness itself mid-run — silently, at step 30 of 300. A name matches every process that has it, including the agent and including the user's unrelated work. **It happened a second time** — `Get-Process python \| Where-Object { $_.Id -ne $PID } \| Stop-Process -Force` — because the first pattern required `Stop-Process` to be the *next* pipe segment and `[^\|]*` cannot cross a pipe. One filter stage in the middle walked through the rail. A guard that covers the shape you saw is not the same as one that covers the shape. |
| `env_guard.py` | Keeps the agent on the interpreter it was given: bare `python` / `pip` are refused when the task pinned a specific venv. | A run ignored a **bold** instruction and used bare `python` five times. It *worked* — that venv happened to have Playwright — so nothing failed and nothing warned. Silent success in the wrong environment is the dangerous case: the wrong venv here is the user's paid client work. |
| `gh_guard.py` | The other half of the git guard: rails on the entire `gh` CLI (`pr merge`, `repo delete`, `auth switch`). | `git_guard` only inspects commands starting with `git`, so the outward half of a GitHub workflow was unguarded. `gh` acts as its **active account** — machine state that is invisible in the command text, so `gh pr create` looks identical whichever identity it will use. |
| `checkpoints.py` | Copies the *current* bytes of every touched file at each real step forward — a way back to a state that **worked**. | `snapshots.py` restores to run *start*, which is the right undo for "the agent started wrecking things" and the wrong one for the opposite: a run reached 9/11 gates at step 17, rewrote the renderer, never ran it, and ended blank. Its only restore point was the broken state it had been launched to fix. **`restore()` is deliberately not an agent tool** — an agent that can silently rewind is an agent that can hide a bad turn. |

### Not running out of memory — context
| File | What it does | Why it's needed |
|---|---|---|
| `context.py` | Watches a live "fuel gauge" of how full the model's window is. Near full, it **writes a checkpoint note to disk first, then deletes old turns.** | The model only remembers ~32K tokens. Long tasks would overflow and lose the plot — this keeps them going for hours without forgetting the goal. |
| `context.py` — the draft's leash | The note is drafted by the helper model under a **wall-clock deadline**, on a worker thread, and a Ctrl+C at any point still leaves the mechanical note (task + the files the harness *knows* were modified) on disk. | Writing a note is the longest wait in the harness with nothing else on screen, and nothing bounded it but the HTTP timeout — 600s of spinner is indistinguishable from a freeze. Measured: drafts range **39–107s** because 96% of the output is reasoning the note discards, and its length varies 2.7x run to run. Two subtler faults hid behind it: the `except KeyboardInterrupt` guarding the exit handoff **could not fire**, because on Windows an interrupt raised while the main thread sits in a blocking socket read waits for the read to return (sent at 2.0s, delivered at 30.2s — now 0.05s); and skipping the draft used to skip the whole note, discarding the one section that was never a guess. |

The durable memory lives on disk, not in the model:
`.duende/PLAN.md` (the checklist), `.duende/notes/` (checkpoints), and
`.duende/memory/MEMORY.md` (facts worth keeping forever). A checkpoint or a crash
loses nothing that mattered.

### Learning new things — skills
| File | What it does | Why it's needed |
|---|---|---|
| `tools/skills.py` + `skills/*.md` | Markdown playbooks. Only their one-line titles sit in the prompt; `use_skill(name)` loads the full text on demand. | The base model wasn't trained deeply on everything (Prisma 7, Tailwind v4, safe GitHub use…). Skills top it up cheaply — and **the agent can write its own**, which is the core research question of the whole project. |
| `stale_skills()` | On launch, diffs each workspace's activated skills against the repo seed and prints which have drifted. | A skill the agent edited mid-run silently becomes a *fork*. The improvement then never reaches the seed, and the next workspace relearns the same lesson from scratch. Compares normalised bytes, so a CRLF round-trip is not reported as drift. |

### Watching it work — observability
| File | What it does | Why it's needed |
|---|---|---|
| `trace.py` | Appends one JSON line per turn / tool / nudge / compaction to `.duende/trace/`. | Lets you tail a live run from another window, post-mortem a crash, or have a second agent supervise this one. |
| `framestats.py` | Attaches *what is measurably in a frame* — mesh count, draw calls — to every screenshot the agent takes. | The agent looked at a sky-blue rectangle with a HUD and spent an hour theorising about camera matrices. The scene contained exactly **one** mesh: a skybox. One count would have ended it. The lesson had already been written into a skill, and the skill was loaded — **advice on line 40 of a 200-line document does not fire at the moment it is needed; a number attached to the thing you are looking at does.** |

---

## The guard rails, in one glance

These live inside `agent.py` and are the reliability payoff of the whole design.
Every one was written *after* watching the failure it prevents happen in a real
run — none is speculative.

| Rail | Catches | The move |
|---|---|---|
| **Repair loop** | bad tool name / bad args / model "pretending" to call a tool in prose | feeds the error *back to the model* so it self-corrects, instead of crashing |
| **Leak detector** | the model *narrating* `read_file(path="x")` as its answer instead of calling it | nudges once; the parser missed a call the model meant to make |
| **Verification pressure** | editing code, then declaring victory without running anything | one nudge: "you changed X but ran nothing" |
| **Loop detector** | re-running the same failing command over and over | at 3 strikes: "re-read the error, new idea"; at 5: "stop, report the blocker" |
| **Plan staleness** | a 3-hour build finishing with every checkbox still unticked | reminds it to update `PLAN.md` — its lifeline across restarts |
| **Plan truth** | a ticked box naming a file that does not exist on disk | the harness checks the filesystem instead of believing the plan. A pre-ticked plan is a confabulation with a delayed fuse — a resume hours later reads "world.js: done" and skips it |
| **Goalpost** | an unticked acceptance item *reworded* to match what was achieved, and ticked in the same edit | fires only on that exact shape, so honest replanning stays free. Observed: "shows 3D world with HUD" → "shows HUD elements" |
| **Claim guard** | a confident past-tense report of work the harness never saw happen | the harness recorded every command, so it need not trust the summary. Observed: an invented "Created PR #1 / squash-merged" while the README sat uncommitted |
| **Unwritten-file guard** | a report claiming a file was *written or verified* while that file is not on disk | the harness checks the filesystem — the named file is there or it is not. Observed (the 8B): "wrote jail.local and configparser parsed it", nothing on disk. Grounds like Claim guard, spends a small budget because a weak brain *repeats* the over-claim |
| **Stall** | a reply with no tool call *and* no text | a quiet stop is the most expensive long-horizon failure — the loop would otherwise accept `""` as the final answer |
| **Narration nudge** | a first-person plan to run a *command* ("let me run `grep …`") with no tool call | pushes it to make the call now, ahead of the generic drought. Requires first-person intent *and* a visible command, so a summary that merely mentions one is left alone |
| **Drought** | substantial prose that restates a hypothesis without ever testing it | 6.5 minutes and five rewordings of one theory, with the cheap experiment never run. Every other rail passed it, because nothing was *wrong* with the text |
| **Unfinished plan** | a good, accurate, modest final report — while the run is objectively not over | the S9 quiet stop in better clothes: 27 of 300 iterations used, four items unticked, README absent |
| **Variant thrash** | `debug_place.py`, `debug_place2.py`, `debug_place3.py`… | four families of this appeared in one task. Each file is a small honest step, which is why it survives from the inside |
| **Paralysis** | reading in circles — many read-only calls, repeated targets, zero edits | one run's entire life was nine calls, all reads. Its analysis was *correct* by the third read; it kept re-reading instead of testing |
| **Nudge refill** | patience spent globally against a failure that is episodic | genuine plan progress (already policed by plan-truth and goalpost, so not a free claim) restores budget — bounded, so tick/untick cannot buy infinite patience |
| **Budgets** | one runaway command torching the whole context | caps steps per turn and truncates fat outputs |
| **No dead air** | the model silently composing a huge tool call (looks frozen) | an animated status line proves the harness is alive |

**The principle these share:** where the harness can check a fact itself, it
never asks the model to confirm it. Plan truth reads the disk. Claim guard reads
its own command record. `context.force_files_section()` lists the real
directory. The model's account of what it did is the one input never trusted.

---

## The model strategy

Two models, same pattern Claude Code uses (a big brain + a cheap helper):

| Role | Model | Job |
|---|---|---|
| **Brain** | `qwen3.6:35b` (35B, only 3B active per token) | plans and writes the code |
| **Helper** | `qwen3:4b` (fully on GPU) | the chores — writing checkpoint notes, summaries, triage |

Served by **Ollama** on `localhost` with a 32K context window and an 8-bit KV
cache — the settings that make a 35B model usable on 8 GB of VRAM. The `llm.py`
backend is swappable, so a faster runtime (llama.cpp) can drop in with zero
changes to the agent.

### Profiles — a second brain behind the same harness

A **profile** (`duende/config.py` `PROFILES`) is a named starting bundle of brain +
sampling + persona, applied before any toml/env override so it is a *start*, never a
lock. `coding` is these dataclass defaults (so the profile machinery provably can't
change qwen's behaviour — a regression test pins the system prompt byte-for-byte).
`purple` swaps in Cisco's **Foundation-Sec-1.1-8B** as a cybersecurity agent. Select
it with `--profile purple` or flip it live with `/profile` (`Agent.switch_profile`
retargets the backend and rebuilds the system prompt in place). One codebase, not a
fork — the value of the abstraction is that the whole guard-rail stack is reused
unchanged, and a weaker 8B needs it *more*.

What the 8B forced the harness to grow (all profile-agnostic — they help any weak
brain, they just aren't *needed* by the 35B):

- **A text-fallback tool-call parser** (`llm.py` `parse_text_tool_calls`). The
  runtime's own parser misses calls a weak/mistemplated model emits as content
  (fenced ```json```, `<|python_tag|>{…}`). It salvages them — measured load-bearing:
  the native Llama-3.1 parser missed most of the 8B's file-op calls. Fires only
  against real tool names, so a printed config is never mistaken for a call.
- **A narration nudge and an unwritten-file rail** (`agent.py`). The 8B narrates a
  command instead of running it, and declares a file written/verified that isn't on
  disk. Both are caught; the unwritten-file rail grounds on the filesystem and spends
  a small budget, because the 8B *repeats* the over-claim.
- **Inlined skills** (`cfg.inline_skills`, on for purple). The 8B ignores the
  "load the skill" hint, so its matched playbook is force-fed into context rather than
  offered — the 35B fetched it on its own; the 8B won't.

The honest limit (EVAL.md Session 16): these make the *artifact* reliable but not the
*analysis* — the 8B will still fabricate a finding it never read the evidence for. The
harness is most of the product with a small brain, and that is exactly where its edges
show.

---

## The nine tools

The whole surface the model can act through — kept deliberately tiny, because
small models get worse as the tool list grows:

`read_file` · `write_file` · `edit_file` · `list_dir` · `search` ·
`run_command` · `wait` · `use_skill` · `see_image`

`wait` earned its slot the way the note below demands: `Start-Sleep` through
`run_command` is killed at the 60s command deadline, so "wait 5 minutes, then
merge the PR" was impossible without it. It is an interruptible, heartbeat-
streaming pause — Ctrl+C during it aborts the turn.

`see_image` earned its slot the same way. The brain has had working vision since
Session 7, but only a *human* could deliver an image to it (the Alt+V clipboard
paste). So the agent could drive a headless browser, screenshot the page, and
then had no way to look at the result — every question about appearance had to
be answered through a proxy: stylesheet byte counts, `innerText.length`, a
canvas's width attribute. Those proxies are exactly what failed in Sessions 5
and 9. `see_image` validates an image and the harness attaches the pixels as the
next turn. Because a vision payload is re-sent on every subsequent request, only
the two most recent images keep their pixels; older ones degrade to their text
description.

No git tool (it uses `run_command`), no web fetch, no sub-agents — each would
only earn a slot if an evaluation showed the lack of it failing real tasks.

---

## Does it work?

The hardest thing the harness has been pointed at is `demos/minecraft_clone/` —
build a playable browser voxel game from a one-paragraph brief. It passes
**12 of 12** gates on a hidden acceptance suite (`sandbox/mc_accept/accept.py`):
the world renders, WASD walks, gravity and jumping behave, left click breaks the
targeted block, right click places against the targeted face, and clicking at
open sky correctly destroys nothing.

Two findings from that build are worth more than the game:

1. **The brief outperformed every rail.** Sixteen runs; each relaunch with a
   sharper brief moved the outcome further than any single guard did. Rails stop
   a run going wrong. They do not make it go right.
2. **The evaluation lied before the agent did.** The acceptance suite certified a
   hack and failed correct fixes, and one false pass was authored by the
   supervisor, not the model — `page.mouse.click()` *moves* the cursor, and this
   game turns the camera on `movementX/Y`, so the click itself changed the frame
   between the before and after screenshots. **Whatever grades the work needs a
   negative control as much as the work does.**

---

*For live-run results and the reasoning behind each decision, see `EVAL.md`.
`HANDOFF.md` is the session-to-session working log — it is deliberately
gitignored and exists only on the maintainer's machine.*
