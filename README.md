# Duende 🕯️

**A little spirit that lives in your machine and writes code.**

Duende is a research project: build a coding agent that aspires to Claude Code / Codex
quality, but runs **100% locally** on consumer hardware — no API keys, no cloud, no
per-token bill. The brain is an open-weights model served by Ollama (or llama.cpp);
the body is a harness engineered around one thesis:

> **With a small local brain, the harness is most of the product.**
> Frontier hosted agents can afford sloppy harnesses because the model recovers.
> A local model cannot — so every point of reliability has to be engineered:
> strict tools, repair loops, ruthless context budgeting, memory, and skills.

## Why "Duende"

In Iberian and Latin American folklore, a *duende* is a small household spirit that
lives in your home and does chores while you sleep. García Lorca borrowed the word for
something else: *duende* as the ineffable spark that separates competent execution from
inspired execution. A tiny local daemon that does your chores and occasionally shows
real spark — that is exactly the project.

## The hardware thesis

Target machine: a laptop RTX 3070 Ti (8 GB VRAM) + 32 GB system RAM. That is not enough
for a big dense model, but it is exactly enough for a **sparse MoE with expert offload**:

- **Brain: `qwen3.6:35b` (Qwen3.6-35B-A3B)** — 35B total parameters, only **3B active
  per token**. Attention + KV cache live on the GPU; the expert weights live in system
  RAM. SWE-bench Verified **73.4**, Terminal-Bench 2.0 **51.5** — a full tier above any
  dense model that fits in 8 GB, at the generation speed of a 3B model.
- **Utility model: a small dense sibling** (`qwen3:4b` for now) — fully GPU-resident,
  used for cheap subtasks: compaction summaries, memory notes, triage. Same two-tier
  pattern Claude Code uses with Haiku-class models.

## Status

| Phase | What | Status |
|---|---|---|
| 0 | Model selection research, environment setup (Ollama 0.32.1, `qwen3.6:35b` pulled) | ✅ 2026-07-18 |
| 1 | Core loop: streaming backend, 6 tools, repair, REPL + one-shot CLI | ✅ **built & verified** |
| 1.5 | Terminal UX: prompt_toolkit editor, block paste, thinking spinner, `/terminal-setup` | ✅ 2026-07-18 |
| 2 | Context lifecycle: watermark → memory note → compact → re-inject note → continue; verification pressure; PLAN.md long-task discipline | ✅ **2026-07-19 built & live-verified** |
| 2.5 | Trustworthy terminal: shell anti-freeze (stdin closed, tree-kill, streamed output), no-dead-air status lines, permission auto-mode + risk classifier + single-keypress menus, `/session` accounting | ✅ 2026-07-19 |
| 3 | Skills: progressive-disclosure skill store, self-authored skills, 11 seed skills, launch-time drift warning | ✅ **2026-07-19 built** |
| 4 | Blast-radius rails: `git_guard` · `gh_guard` · `proc_guard` · `env_guard` · `reaper` (job-object process containment) · snapshots | ✅ 2026-07-24 |
| 5 | Long-horizon autonomy: claim guard, stall / drought / unfinished-plan rails, goalpost + plan-truth rails, mid-run checkpoints, variant-thrash and paralysis detectors, nudge refill | ✅ 2026-07-26 |
| 6 | Vision: `see_image` tool + `framestats` measured-frame reporting | ✅ 2026-07-25 |
| 7 | Subagents, llama.cpp fast path | ⬜ |

**Long tasks:** Duende can now work for hours in one session. It plans big tasks
into `.duende/PLAN.md` (checkboxes it updates as it goes), the harness watches the
real context fill after every step, and past ~75% it checkpoints working state to
`.duende/notes/<session>.md` on disk *before* pruning old turns — then keeps going
with the note + plan re-injected. Tool results show the model a `[ctx: NN%]` gauge
so it wraps up sub-tasks cleanly. Notes are archived, never deleted.

**Across sessions:** quitting writes a final handoff note, and the next session
launched in the same workspace auto-loads the plan + latest note into its system
prompt — so you can close the terminal, come back tomorrow, and just say
"continue". For someone else's handoff doc, say "continue — read HANDOFF.md
first" and it reads it before acting. That note is drafted by the helper model,
which takes real time (39–107s measured), so the wait is **bounded** by
`note_timeout` and **skippable**: the line ticks
`✍ writing handoff note… 41s/180s max · 2,150 tok · Ctrl+C skips`, and a Ctrl+C
costs you only the prose — the checkpoint, including the list of files actually
modified, is written either way.

**Under supervision:** every turn, tool call, nudge, and compaction is appended
live to `.duende/trace/<session>.jsonl` — tail it from another terminal to watch
a long run, or post-mortem an abort. The harness also pushes back when the model
misbehaves, through **sixteen rails** — the loop detector (3 strikes → rethink,
5 → report the blocker), plan staleness, and a family built specifically for
unattended runs: a **claim guard** that checks a final report against the
harness's own record of what ran, a **plan-truth** rail that checks a ticked
checkbox against the disk, a **goalpost** rail that catches an acceptance item
reworded down to what was achieved, and **stall / drought / unfinished-plan**
rails that refuse to let a run end quietly with its budget unspent.

Every rail was written after watching the failure it prevents happen in a real
run. The full table, each with the incident behind it, is in `ARCHITECTURE.md`.

**Verified on target hardware** (2026-07-18): the 35B brain runs at **~40 tok/s
steady-state** (6.5 tok/s cold while experts page in) at a 77%/23% CPU/GPU split
with the full 32K context held. Eval T3 — find a seeded bug, fix it, prove it with
tests — passed in 6 steps, 0 failures, 358 output tokens, with a surgical
read→edit→verify trajectory. Full numbers in `EVAL.md`; design in `ARCHITECTURE.md`.

## What it has built

The hardest task pointed at the harness so far is `demos/minecraft_clone/` — a
playable browser voxel game from a one-paragraph brief. It passes **12 of 12**
gates on a hidden acceptance suite: the world renders, WASD walks, gravity and
jumping behave, left click breaks the block under the crosshair, right click
places against the targeted face, and clicking at open sky correctly destroys
nothing. Serve it and play it:

```powershell
venv\Scripts\python -m http.server 8321 --directory demos\minecraft_clone
```

Two lessons from that build outlived the game itself:

- **The brief outperformed every rail.** Sixteen runs. Each relaunch with a
  sharper brief moved the outcome more than any single guard did. Rails stop a
  run from going wrong; they don't make it go right.
- **The evaluation lied before the agent did.** The acceptance suite certified a
  hack and failed correct fixes — and one false pass was authored by the
  *supervisor*, not the model. Whatever grades the work needs a negative control
  as much as the work does.

## Quickstart

```powershell
# from Brainstorm/Duende
py -m venv venv
venv\Scripts\pip install -r requirements.txt

# interactive REPL (brain model, defined in duende/config.py)
venv\Scripts\python -m duende

# one-shot mode, any model, any workspace
venv\Scripts\python -m duende -p "list the files here and summarize the project" --model qwen3:4b --workspace sandbox
```

## Profiles — coding, and Purple Team

A **profile** is a named starting bundle of brain + sampling + persona. `coding` (the
default) is the qwen3.6:35b generalist. `purple` swaps in Cisco's **Foundation-Sec-1.1-8B**
and runs the *same harness* as a cybersecurity agent — `Duende · Purple Team`. One
codebase, not a fork: the rails, context engine, permissions and git guards are
model-agnostic and *more* necessary for a weaker 8B, not less.

```powershell
# boot as Purple Team (needs the foundation-sec:* Ollama tags — see scripts/setup_models.ps1)
venv\Scripts\python -m duende --profile purple
.\duende-pt.ps1        # same thing, shorter — forwards extra args (-p, --workspace, …)
# or flip live inside the REPL:
/profile purple      # brain + params + persona swap together
/profile coding      # back to qwen
```

**100% local, no cloud** — there is no network CVE lookup and there won't be one (it
would break the thesis). Security work goes through `run_command` (grep/awk/nmap/scanners)
plus skills that teach it; CVE *honesty* (assert only what you can verify offline, hedge
the rest) is a skill, not an API call.

Because the 8B isn't agent-tuned, the profile leans on three harness additions that help
any weak brain: a **text-fallback tool-call parser** (salvages a call the runtime left in
the content channel — measured load-bearing: the native Llama-3.1 parser missed most of
the 8B's file-op calls), a **narration nudge** (wrote a command, ran nothing → run it),
and an **unwritten-file rail** (claims a file written/verified that isn't on disk → do it).
The purple profile also **inlines** a matched security skill's playbook rather than only
naming it, because the 8B won't fetch a skill on its own.

The rails make the *artifact* reliable but not a weak brain's cross-step *planning*: measured,
the 8B goes 0/3 on a 4-step read→prove→fix→re-prove task (`sandbox/pt_codereview/`, EVAL 18)
and under-reads its evidence. So purple is a **read-only analysis persona** — it investigates
and writes a findings report; a human applies the fix (EVAL 19). It plays to the 8B's
strength (single-artifact analysis) and away from its ceiling. See `PURPLE_TEAM_PLAN.md` and
`EVAL.md` Sessions 15–19 for the full measured behaviour.

## Terminal controls

| Key | Action |
|---|---|
| `Enter` | send |
| `Ctrl+J` or `Alt+Enter` | insert newline (compose multi-line prompts) |
| `Shift+Enter` | same, after running `/terminal-setup` once (terminals can't natively tell Shift+Enter from Enter; the command teaches Windows Terminal to send a distinct sequence) |
| `←→↑↓` | move around the buffer; `Up` on the first line recalls history |
| paste | multi-line blocks (tracebacks, logs) land as ONE block — embedded newlines don't send |

Model reasoning is hidden behind a `✨ thinking…` spinner by default; `/thinking show`
streams it dim. Something on screen is ALWAYS animating while Duende works —
`✨ thinking… ~430 tok · 12s`, `✨ composing…` (tool-call generation),
`⚡ run_command 47s · <live output>`, `⛁ compacting… 8s · 225 tok` — so a still
screen means genuinely wedged. Every one of them carries **elapsed seconds and a
number that moves**, which an animation alone does not: the exit handoff spun a
pretty spinner over a silent 100-second model call for weeks, and "is it working
or is it stuck?" is not a question a spinner can answer.

**Permissions**: `duende [auto] ❯` — auto mode runs safe-classified commands
silently and asks for the rest via single-keypress menus (dangerous commands always
ask). **Shift+Tab** flips auto/manual anywhere. Denying with a reason sends your
words back to the model.

**GitHub / git identity**: git is the highest-blast-radius thing an agent can do,
so it gets a dedicated guard (`duende/git_guard.py`). Generic rails always apply —
it never pushes to `main`/`master` directly, never commits a secret (`.env`, keys),
never writes global git config, and never pushes silently. On top of that you can
pin an **identity policy**: the *only* email allowed to author commits and the
*only* remote prefixes allowed to receive pushes. **Nothing is hardcoded** — the
first time a task needs git, Duende detects the GitHub accounts already on your
machine (via `gh` + your ssh config) and asks which to use, with **none
pre-selected** (your machine's default is often the wrong account on a multi-account
setup). Choose *once*, *this session*, or *always* (saved to `~/.duende/config.toml`,
never the repo). Run `/git-setup` anytime to (re)choose. Power users / CI can skip
the prompt by setting `DUENDE_GIT_EMAIL` and `DUENDE_GIT_REMOTE_PREFIXES` (comma-
separated) instead.

Slash commands are listed by `/help` (generated from the command registry, so it is
always complete): `/help`, `/exit`, `/clear`, `/compact`, `/note`, `/plan`,
`/session`, `/stats`, `/model <name>`, `/profile coding|purple`, `/think on|off`,
`/thinking show|hide`, `/git-setup`, `/terminal-setup`. History persists in
`.duende/history`.

## Layout

```
Duende/
  README.md          ← you are here
  ARCHITECTURE.md    ← design doc: principles, loop, every rail + why it exists
  EVAL.md            ← research log: runs, models, tok/s, successes/failures
  HANDOFF.md         ← session-to-session working state (gitignored; local only)
  requirements.txt
  duende/            ← the package (see ARCHITECTURE.md for the map)
  skills/            ← 11 seed skills; copied into a workspace's .duende/skills/
  tests/             ← 512 harness unit tests (FakeBackend, no Ollama needed)
  demos/             ← finished things the agent built, kept as evidence
  sandbox/           ← disposable playground the agent works in during evals
```

`sandbox/` and `demos/` hold the *scaffolding* in git — graders, launch scripts,
task briefs, deliverables — but not the products of a run. Throwaway virtualenvs,
run transcripts, screenshots and the workspaces the agent git-init'd for itself
stay on disk and out of the repo; `.gitignore` says which and why. `_attic/` is a
quarantine for files an audit retired but did not delete.

Run the harness suite with `venv\Scripts\python -m pytest`. `pytest.ini` limits
collection to `tests/` on purpose: a bare repo-wide run would also collect the
agent's own ad-hoc verification scripts under `demos/` and `sandbox/`, several of
which start a real web server at module level — so merely *collecting* them
launches processes.
