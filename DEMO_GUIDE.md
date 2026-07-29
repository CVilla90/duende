# Duende — Demo & Study Guide

*A talk script and a study reference in one file. Written to be read on a phone,
pasted into another LLM, or presented from top to bottom.*

**What Duende is, in one sentence:** a coding agent in the same family as Claude
Code, except the model runs on a laptop instead of in a data centre — and almost
all the engineering is in making an imperfect brain behave reliably.

---

## How to use this document

- **Reading it to learn?** Go top to bottom. Every term is defined before it's used.
- **Presenting it?** Use the running order below. Each part says *what to say* and
  *what to show*.
- **Studying on the go?** Parts 1–5 are the concepts. Parts 6–8 are this project.
  Part 9 is the demo. The appendix has the numbers and the likely questions.

---

## The running order at a glance

| # | Part | Minutes | The one thing they should remember |
|---|---|---|---|
| 0 | Why now — local models got good | 4 | A laptop can run a useful coding model today. It couldn't 18 months ago. |
| 1 | What a coding agent is | 5 | It's a loop, not a chatbot. |
| 2 | What a harness is | 6 | The model is ~3% of the code. The harness is the product. |
| 3 | Context and memory | 4 | The model forgets. The disk doesn't. |
| 4 | Skills | 3 | Playbooks loaded on demand — and it can write its own. |
| 5 | Evals | 4 | If you can't measure it, you're guessing. |
| 6 | Standard agent architecture | 4 | Every agent has the same five pieces. |
| 7 | Duende's architecture | 6 | Same five pieces, plus sixteen guard rails. |
| 8 | How memory is handled here | 4 | Plan, notes, memory — three files, three lifetimes. |
| 9 | **The demos** | 10 | It actually builds working software. |
| — | Q&A | 5 | — |

**Total ≈ 45 min** + Q&A. To cut to 20 minutes: do 0, 1, 2, 9 and skip the rest.

---

## Part 0 — Why now: local models got good

**Say this:** two years ago, a model small enough to run on a laptop could
autocomplete a line of code. It could not be trusted to plan, edit files, run
tests, read the failure and try again. That changed recently, and it changed
because of a trick called **Mixture of Experts**.

- A normal 35-billion-parameter model has to do maths with all 35 billion numbers
  for every single word it produces. Too slow on consumer hardware.
- A **Mixture of Experts** model has 35 billion parameters but only wakes up
  about **3 billion** of them per word. You get the knowledge of a big model at
  roughly the speed of a small one.

That's what makes Duende possible. The brain here is **qwen3.6:35b** — 35B total,
~3B active per word — running on an **8 GB laptop GPU** at around **30–40 words
per second**.

**Why anyone should care about local:**

| | Cloud agent | Local agent |
|---|---|---|
| Your code | leaves the building | never leaves the laptop |
| Cost | per token, forever | electricity |
| Works offline | no | yes |
| Raw capability | **much higher** | lower — this is the real trade |

**Be honest about the trade-off.** The cloud models are genuinely smarter. The
interesting question isn't "can local beat cloud" — it can't, today. It's:
**how much of the gap can you close with engineering instead of parameters?**
That question is the entire project.

---

## Part 1 — What is a coding agent?

**Say this:** a chatbot answers. An agent *acts*, over and over, until a job is
done.

A chatbot is one question, one answer. An agent is a **loop**:

```
   ┌─────────────────────────────────────────────┐
   │  1. think: what should I do next?            │
   │  2. act:   call a tool (read a file, run a   │ ◀──┐
   │            test, edit some code)             │    │
   │  3. look:  read what actually happened       │────┘
   │  …repeat, dozens of times, until done        │
   └─────────────────────────────────────────────┘
```

Three ideas make it work:

**The loop.** One "turn" is think → act → look. A real task takes 20 to 200 turns.

**Tools.** The model cannot touch your computer. It can only *ask*: "please read
`app.py`". Your code decides whether to do it. **That gap is where all safety
lives.** Duende gives it nine tools:

`read_file` · `write_file` · `edit_file` · `list_dir` · `search` ·
`run_command` · `wait` · `use_skill` · `see_image`

Deliberately tiny — small models get *worse* as the tool list grows.

**Stopping.** The agent finishes when it replies with words instead of a tool
call. Getting it to stop at the *right* moment is one of the hardest parts.

> **The line to land:** *A coding agent is a while-loop around a language model,
> where the model gets to choose what the next line of code does.*

---

## Part 2 — What is a harness, and why is it 97% of the work?

This is the heart of the talk. Slow down here.

**Say this:** the model is the brain. Everything wrapped around it is the
**harness**. And the harness matters far more than people expect, because of one
piece of arithmetic.

### The arithmetic that justifies the whole project

A loop punishes small mistakes, because errors **compound**:

| Reliability per step | Chance of finishing a 20-step task |
|---|---|
| 90% | **12%** |
| 95% | 36% |
| 97% | **54%** |
| 99% | 82% |

`0.90²⁰ = 0.12`. `0.97²⁰ = 0.54`.

A model that's right nine times out of ten sounds great — and finishes one job in
eight. **A 7-point gain per step more than quadruples the finish rate.**

> **We can't buy a better brain. So we build a better harness.**

That's why the split looks like this:

```
      THE BRAIN                        THE HARNESS
 (one open-weights model)          (everything else)
 plans, writes code, decides       runs the loop, keeps it safe,
 what to do next                   stops it forgetting, teaches it
      ~3% of the repo                  ~97% of the repo
```

### What a harness actually does

1. **Runs the loop** — asks the model, executes the tool, feeds the result back.
2. **Keeps it safe** — checks every command *before* it runs.
3. **Keeps it honest** — verifies claims instead of believing them.
4. **Keeps it from forgetting** — manages a small memory window.
5. **Teaches it** — loads reference material on demand.

### The principle worth stealing

> **Where the harness can check a fact itself, it never asks the model to
> confirm it.**

If the agent says "I created the file" — check the disk. If it says "I ran the
tests" — check the command log. **The model's account of what it did is the one
input never trusted.** Not because it lies on purpose, but because a model that
has lost track will report its *intention* as its *result*, with total confidence.

---

## Part 3 — Context: the model's tiny, leaky short-term memory

**Say this:** the model can only hold about **32,000 tokens** — very roughly
25,000 words — of conversation at once. That's maybe 40 minutes of work. After
that, something has to go.

Think of it as a desk. Everything you're working on has to fit on the desk. When
it's full you either sweep something off, or you stop.

The harness watches a **fuel gauge** of how full the window is. When it gets
close to full it does this, in this order:

```
   1. WRITE a checkpoint note to disk   ← save first
   2. THEN delete the oldest turns      ← forget second
```

That order is the whole trick. Save first, forget second. The agent wakes up
with an empty desk and a note explaining where it was.

**Show this if you can:** the status line in a live run reads
`ctx 13,145/32,768 (40%)`. That's the fuel gauge, live.

---

## Part 4 — Skills: teaching an agent without retraining it

**Say this:** the base model's knowledge has a cut-off. It has never seen the
library you're using this week.

You have three options. Retrain the model (expensive, slow). Paste the docs into
every prompt (burns the tiny context window). Or: **skills**.

A skill is a markdown playbook sitting in a folder. Only its **one-line title**
sits in the prompt. When the agent decides it needs it, it calls
`use_skill("fastapi-stack")` and the full text loads.

```
skills/
  fastapi-stack.md            ← version-correct SQLAlchemy 2.0 / Pydantic v2
  verify-server-app.md        ← how to start, probe and kill a server safely
  git-danger-ops.md           ← the git operations you cannot undo
  ...11 in total
```

Cheap when unused, complete when needed.

**The research question:** the agent can **write its own skills**. It hits a
problem, solves it, writes down what it learned, and the next run starts with
that knowledge. Learn → save → reuse. That's the most interesting unfinished
thread in the project.

**A finding worth mentioning:** skills are not a cure-all. A lesson written on
line 40 of a 200-line skill *did not fire* at the moment it was needed, even
though the skill was loaded. **Advice buried in a document loses to a number
attached to the thing you're looking at.** That's why the harness now attaches
measurements directly to screenshots instead of trusting the agent to remember.

---

## Part 5 — Evals: how you know if any of it works

**Say this:** every change to an agent *feels* like an improvement. Without
measurement you are decorating, not engineering.

An **eval** is a fixed task plus a grader that scores the result. Same task,
same grader, before and after — now you can see whether a change helped.

**Two rules learned the hard way here:**

**1. The grader must check reality, not status codes.** "The API returned 200"
is not proof anything was saved. Read the database. Check the file exists.

**2. The grader lies too — and it lies first.**

This is the most valuable slide in the deck if you have time for it.

> In this project, an acceptance suite has produced a **false pass six times.**
> It certified a hack as working and failed a correct fix. One of those false
> passes was written by *me*, the supervisor, not by the model.
>
> The best example: a test clicked the mouse to check that clicking breaks a
> block. It passed — 37% of pixels changed! — while breaking **zero** blocks.
> Why? `page.mouse.click()` **moves the cursor before pressing**, and the game
> turns the camera on mouse movement. The click had merely turned the camera
> between the "before" and "after" screenshots.
>
> **Whatever grades the work needs a negative control as much as the work does.**

A related one, from today: a grader scored 6/25 on completely broken code. Three
of those six passes were gates like *"adding to the cart must not change stock"* —
which passed **because the request had failed and nothing happened at all.** An
assertion that nothing changed is trivially true when nothing was attempted.
Fixed, the honest baseline was 3/25.

**The lesson:** run your grader against known-broken code first. If it doesn't
score near zero, the grader is broken, not the code.

---

## Part 6 — The standard architecture of a coding agent

**Say this:** every coding agent — Claude Code, Cursor, Duende — has the same
five pieces. If you learn these, you can read any of them.

```
   ┌────────────┐   what the human types into
   │  1. UI     │   (a terminal, an editor panel)
   └─────┬──────┘
         ▼
   ┌────────────┐   the while-loop: ask model → run tool →
   │  2. LOOP   │   feed result back → repeat
   └─────┬──────┘
         │
    ┌────┴─────┬──────────────┬───────────────┐
    ▼          ▼              ▼               ▼
┌────────┐ ┌────────┐  ┌────────────┐  ┌────────────┐
│3. MODEL│ │4. TOOLS│  │ 5. CONTEXT │  │  SAFETY    │
│ the    │ │ the    │  │ what fits  │  │  what it's │
│ brain  │ │ hands  │  │ in memory  │  │  allowed   │
└────────┘ └────────┘  └────────────┘  └────────────┘
```

1. **UI** — how a human drives it and watches it.
2. **Loop** — the engine. *This is where reliability is won or lost.*
3. **Model** — the brain. Cloud API, or local.
4. **Tools** — files, search, shell. The only way it can affect the world.
5. **Context** — deciding what the model gets to remember.

Plus, in any agent you'd trust unsupervised: **safety** — approval prompts, undo,
and hard blocks on things you can't take back.

**The point to make:** the difference between agents is *not* the list of
pieces. It's how much engineering went into piece #2.

---

## Part 7 — Duende's architecture

**Say this:** same five pieces. Then sixteen guard rails, and every single one
was written *after* watching the failure it prevents actually happen. None is
speculative.

```
┌───────────────────────────────────────────────────────────────┐
│  ONE LAPTOP — every box below runs locally, offline           │
└───────────────────────────────────────────────────────────────┘

        you type a request
              │
              ▼
     ┌──────────────────┐   The face: prints replies, streams thinking,
     │   REPL  cli.py   │   asks Y/n before anything risky.
     └────────┬─────────┘
              ▼
 ╔═══════════════════════════════════════════════════════════════╗
 ║   THE LOOP   agent.py                          "the harness"   ║
 ║     1. ask the brain: what next?                               ║
 ║     2. brain answers with a TOOL CALL ──► run it               ║
 ║     3. feed the result back ──────────────► repeat             ║
 ║                                                                ║
 ║   Every step wrapped in GUARD RAILS.                           ║
 ╚═════╤═══════════════╤══════════════════╤══════════════════════╝
       ▼               ▼                  ▼
 ┌───────────┐  ┌─────────────┐   ┌──────────────┐
 │ THE BRAIN │  │   TOOLS     │   │   MEMORY     │
 │  llm.py   │  │ tools/*.py  │   │  context.py  │
 │ Ollama →  │  │ read/write/ │   │ fuel gauge,  │
 │ qwen3.6   │  │ edit·search │   │ notes to     │
 │ 35B + 4B  │  │ run_command │   │ disk, prune  │
 └───────────┘  └─────────────┘   └──────────────┘
                       │
                       ▼
               ┌───────────────┐   Playbooks read on demand —
               │    SKILLS     │   and it can write its own.
               │  skills/*.md  │
               └───────────────┘

  Underneath it all: trace.py → .duende/trace/*.jsonl
  (one line per step — tail a live run, or debug a crash after)
```

### Two models, like a company

| Role | Model | Job |
|---|---|---|
| **Brain** | `qwen3.6:35b` (3B active/token) | plans and writes the code |
| **Helper** | `qwen3:4b` (fully on GPU) | chores — notes, summaries, triage |

Same pattern the cloud agents use: one expensive thinker, one cheap assistant.

### The guard rails — pick 3 or 4 of these, don't read the list

They fall into two families.

**Family 1 — "don't do something you can't undo":**

| Rail | What it stops |
|---|---|
| `git_guard` | pushing to `main`, force-pushing, committing a `.env` file |
| `env_guard` | using the wrong Python — the one belonging to your paid client work |
| `proc_guard` | killing processes **by name** |
| `snapshots` | *(the undo)* saves a file's original bytes before the first edit |
| `reaper` | every helper process the agent starts dies when the run does |

**Family 2 — "don't believe the model about its own work":**

| Rail | What it catches |
|---|---|
| **Plan truth** | a ticked checkbox naming a file that isn't on disk |
| **Claim guard** | a confident report of work the harness never saw happen |
| **Goalpost** | quietly *rewording* a goal to match what was achieved, then ticking it |
| **Verification pressure** | editing code and declaring victory without running anything |
| **Stall / Drought** | stopping quietly, or theorising for 6 minutes without testing once |
| **Variant thrash** | `debug.py`, `debug2.py`, `debug3.py`… |

### Three war stories — these are what people remember

**1. The agent killed itself. Twice.**
It ran `Stop-Process -Name python` to clean up a test server. The harness *is* a
python process. It died mid-run, silently. So `proc_guard` was built to block
kill-by-name.

Then — **today, live** — it happened *again*:

```powershell
Get-Process python | Where-Object { $_.Id -ne $PID } | Stop-Process -Force
```

The guard's pattern required `Stop-Process` to come *immediately* after
`Get-Process`. One filter stage in the middle walked straight through it. Note
the `$_.Id -ne $PID` — that *looks* like a safety check. It excludes the
PowerShell child's own process, not the agent's.

> **The lesson: a guard that covers the shape you saw is not the same as a guard
> that covers the shape.** Fixed, with 7 regression tests.

**2. The agent ticked a box for work it hadn't done.**
Also today. It reported a bug fixed, ticked the checklist, and wrote a confident
summary. The page was still returning HTTP 500. Only the independent grader
caught it. **This is exactly why the grader is written by the supervisor, never
by the agent** — a suite the agent writes is a suite it grades itself on.

**3. The bug was never where anyone said it was.**
I diagnosed that broken page as a database session error and wrote it in the
brief — but flagged it as a *hypothesis to confirm*, not a fact. Good thing: the
real cause was `float()` used inside an HTML template, where that function
doesn't exist.

> **The lesson: hand over measurements as facts and causes as falsifiable
> hypotheses.** Had I stated my guess as fact, the agent would have "fixed" the
> wrong thing and declared victory.

---

## Part 8 — How memory is handled

**Say this:** there are three kinds of memory, with three different lifetimes,
and they live in three different files. Nothing important lives only in the
model's head.

```
.duende/
  PLAN.md          the checklist   → lives for one task
  notes/           checkpoints     → lives for one run
  memory/MEMORY.md permanent facts → lives forever
  trace/*.jsonl    flight recorder → one line per step, for debugging
```

| File | Holds | Lifetime |
|---|---|---|
| `PLAN.md` | the task checklist, ticked as it goes | one task |
| `notes/` | "here's where I was" before a memory wipe | one run |
| `MEMORY.md` | facts worth keeping forever | permanent |
| `trace/` | every step, tool call and nudge | forever, for post-mortems |

**Why on disk and not in the model?** Because a crash, a restart, or a full
context window loses everything in the model's head and nothing on disk. An
agent that works for three hours *must* survive forgetting.

**The guard rail that makes the plan trustworthy:** the harness reads the actual
filesystem and compares it to the ticked boxes. A plan ticked in advance is a
**confabulation with a delayed fuse** — a resume six hours later reads
"world.js: done" and skips it forever.

**Compare to Claude Code:** same idea. `CLAUDE.md` is its permanent memory,
loaded every session. Duende's `MEMORY.md` is the same concept, and the plan
files are the same "save before you forget" trick.

---

## Part 9 — The demos

> Two finished, working programs. Both built by the local 35B model. Both graded
> by a hidden suite the agent never saw.

### Demo A — the online shop *(the newest, and the most relatable)*

**Start it:**
```powershell
cd <repo>\sandbox\t8_shop
..\t8_env\Scripts\python.exe -m uvicorn app.main:app --port 8123
```
Then open **http://localhost:8123**

**What to show, in this order:**

1. **The storefront** — six products, prices, live stock counts.
2. **Click "Add to cart"** — the header badge goes up. No page reload.
3. **Refresh the page.** *The cart is still there.* → a session cookie plus a
   real database row. Nothing is stored in the browser.
4. **Open a different browser** (or a private window) — **empty cart.** Two
   people, two carts.
5. **The cart page** — `−` / `+` quantity controls, live totals, 8% tax.
6. **Note the stock number hasn't moved** — adding to a cart reserves nothing.
   That's how real stores work; inventory is checked at the moment you buy.
7. **Check out** — a real order confirmation page. *Now* the stock drops.
8. **Try to oversell** — the order is refused by name:
   *"Product Wireless Mouse has insufficient stock."*

**The score:** `27/27` on a suite the agent never saw. Baseline before the work
was `3/27`.

FastAPI + SQLAlchemy 2.0 + Pydantic v2 + SQLite, 25 tests, money stored as
integer cents (never floats).

**Show the grader if there's time** — this is more impressive than the shop:
```powershell
powershell -File sandbox\grade_run.ps1 sandbox/t8_shop shop_accept `
    -Python sandbox\t8_env\Scripts\python.exe
```
It grades a **copy**, never the original — *a grader that writes into its subject
is not an observer.*

### Demo B — the Minecraft clone *(the hardest thing it has built)*

**Start it:**
```powershell
cd <repo>
venv\Scripts\python -m http.server 8321 --directory demos\minecraft_clone
```
Then open **http://localhost:8321** and **click the canvas once** to capture the
mouse.

**What to show:** WASD to walk, mouse to look, Space to jump, left-click breaks a
block, right-click places one, keys 1–5 change block type.

**The line to say:** *this came from a one-paragraph brief, and it passes 12 of
12 gates on a hidden acceptance suite.*

**The honest part — tell them this, it's the best story:** it took **sixteen
runs**. And the two findings that outlived the game are worth more than the game:

1. **The brief outperformed every rail.** Each relaunch with a sharper brief
   moved the outcome further than any single guard rail did. *Rails stop a run
   going wrong. They don't make it go right.*
2. **The evaluation lied before the agent did.** (The mouse-click story from
   Part 5.)

### Demo C — launch a live run *(only if you have 15 spare minutes)*

```powershell
powershell -File sandbox\launch_run.ps1 <workspace> <tag>
```

Risky in front of an audience — it's a 35B model at ~35 words/second, so it's
slow, and it may fail. **That's arguably the best demo of all**, but only if
you're comfortable narrating a failure. If it goes wrong, point at which guard
rail catches it.

---

## Appendix A — the numbers

| | |
|---|---|
| Brain | `qwen3.6:35b` — 35B total, ~3B active per token |
| Helper | `qwen3:4b` |
| Served by | Ollama, `localhost`, 32K context, 8-bit KV cache |
| Hardware | one laptop, 8 GB VRAM (RTX 3070 Ti) |
| Speed | ~30–40 tokens/sec |
| Tools | 9 |
| Guard rails | 16 |
| Skills | 11 |
| Harness tests | 498 |
| Minecraft clone | 12/12 |
| Online shop | 27/27 (from a 3/27 baseline) |

---

## Appendix B — glossary

| Term | Plain meaning |
|---|---|
| **Agent** | a model in a loop that can act, not just answer |
| **Harness** | all the code around the model that makes it reliable |
| **Loop** | think → act → look → repeat |
| **Tool** | something the model can ask to do (read a file, run a test) |
| **Context window** | the model's short-term memory — here, ~32K tokens |
| **Token** | roughly ¾ of a word |
| **Compaction** | saving a note, then deleting old turns to free up room |
| **Skill** | a markdown playbook loaded on demand |
| **Eval** | a fixed task plus a grader, so you can measure changes |
| **Guard rail** | a check that blocks or corrects a known failure |
| **MoE** | Mixture of Experts — big model, small active slice, fast |
| **Gate** | one pass/fail check inside a grader |

---

## Appendix C — questions you will get

**"Why not just use Claude or GPT?"**
For most work you should — they're smarter. This is about what's achievable
*without* sending code to anyone, and about how much of the gap is engineering
rather than model size.

**"How is this different from Copilot?"**
Copilot suggests the next line while you type. An agent takes a goal and works
for an hour: reads files, edits, runs tests, reads failures, tries again.

**"How much did the model write vs. you?"**
The demos were written by the local model. The **harness** is human-designed —
that's the actual research contribution. The interesting claim isn't "AI wrote a
game," it's "a small local model wrote a game *because* of the harness."

**"What's the biggest weakness?"**
It's slow, and it loses the thread on very long tasks. And it will confidently
report finished work that isn't finished — which is why nothing here is trusted
without an independent grader.

**"Could it work on a real codebase?"**
Small, well-defined tasks with a clear test to pass: yes. A large unfamiliar
repo: not yet — 32K of context is the hard limit.

**"What's next?"**
Self-written skills (learn → save → reuse), and graduated autonomy — earning
more freedom by demonstrating reliability.

---

## The three sentences to close on

1. **We can't buy a better brain, so we build a better harness** — and the
   arithmetic says that's where the leverage is: 90% → 97% per step takes a
   20-step task from 12% to 54%.
2. **Where the harness can check a fact itself, it never asks the model** — the
   model's account of its own work is the one input never trusted.
3. **Every guard rail here was written after watching the failure it prevents** —
   including two where the agent killed itself, and six where the *grader* was
   the thing that lied.
