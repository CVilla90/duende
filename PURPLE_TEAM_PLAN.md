# Duende · Purple Team — staged implementation plan

**Premise.** Give Duende a second *brain profile*: swap the qwen3.6:35b generalist for
Cisco's **Foundation-Sec-1.1-8B** and run the same harness as a cybersecurity agent —
`Duende · Purple Team`. Same spirit, different brain + persona. **One codebase, not a
fork.** The rails, context engine, permissions and git guards are model-agnostic and
*more* necessary for a weaker 8B, not less.

> Build this in stages. Each stage ends **green (tests pass) and usable**, so a session
> can stop at any stage boundary. Pick up the next session at the first unchecked stage.

---

## Status — what is already proven (feasibility done 2026-08-21)

- ✅ **The GGUF ships with NO chat template.** Raw, it runs as base completion (garbage).
  Fixed by baking templates in Ollama:
  - `foundation-sec:chat` — Llama-3 chat template (interactive Q&A).
  - `foundation-sec:agent` — **Llama-3.1 *tool-calling* template**; reports the `tools`
    capability and emits real `tool_calls`. This is the one Duende drives.
  - Modelfiles live in `foundation-sec-lab/` (`Modelfile.chat`, `Modelfile.agent`).
- ✅ **Native tool-calling works** with `:agent` (a bare `tools` payload to `:chat`
  returns **HTTP 400** — no tool block in its template).
- ⚠️ **It is NOT agent-tuned, and it shows** (measured, 4-step probe):
  | Case | Result |
  |---|---|
  | simple `list_dir` | ✅ clean tool call |
  | "read this file" | ⚠️ called `read_file` but **hallucinated the path** (`/path/to/…`) |
  | "count failed logins" | ⚠️ right tool, invented `/var/log/auth.log` over the real file |
  | security-heavy prompt | ❌ **narrated** the command in prose, no tool call |
- ✅ **Honest about unknowns** — refused to invent fake CVEs; solid SOC log triage;
  ~50–93 tok/s, 100% GPU. Full test notes in `../foundation-sec-lab/TESTS.md` findings.

**Conclusion:** viable, but Stage 2 (reliability) is load-bearing, not optional — the 8B
leans on the harness far harder than qwen does.

---

## Locked decisions

| Question | Decision |
|---|---|
| Persona / purpose | **Both / general** — full purple team: find weaknesses *and* fix/harden/triage; all tools. |
| Depth (eventual) | **All three tiers** — run → reliable → good-at-the-job. |
| Launch | **`--profile purple` flag + `/profile` live-switch.** Optional `duende-pt` alias later. |
| Enhance vs fork | **Enhance** — one codebase, a first-class `profile` concept. |
| Banner | `Duende v0.1.0 · Purple Team` (middot, matching the banner's existing `·`). |

## Design principles (hold across all stages)

1. **`coding` profile stays byte-for-byte the current default.** Adding profiles must not
   change qwen behavior at all — a regression test pins this.
2. **100% local, no cloud.** No NVD/CVE-lookup-over-the-network tool; it would break the
   project thesis. Security work goes through `run_command` (grep/awk/nmap/scanners) +
   skills that teach it. *(Open Q1 — confirm.)*
3. **Reuse the harness.** No new rails unless a stage's live run reveals a failure the
   existing 16 don't cover — same "every rail was written after watching it fail" rule.
4. **Measure, don't assume.** Every reliability claim about the 8B comes with a number
   from a real run (salvage rate, path-hallucination count, tok/s).

---

## Engineering surface (the whole change, by file)

| File | Change | Stage |
|---|---|---|
| `foundation-sec-lab/Modelfile.agent` | commit + a `scripts/setup_models.ps1` to (re)build | 1 |
| `duende/config.py` | `PROFILES` dict; `profile` / `subtitle` / `persona` fields; `load_config(profile=)` | 1 |
| `duende/cli.py` | `--profile` flag; apply profile before backend build; banner subtitle | 1 |
| `duende/prompts.py` | persona split — `coding` (verbatim) + `purple` intro & rules | 1 |
| `duende/cli.py` | `/profile purple|coding` slash-command (live brain+persona+params swap) | 2 |
| `duende/llm.py` | **text-fallback tool-call parser** — salvage narrated/JSON calls, traced | 2 |
| `duende/agent.py` | narration nudge (hook `_no_action_replies`) | 2 |
| `skills/` | seed security playbooks | 3 |
| `tests/` | profile load, coding-unchanged, purple params, fallback parser, persona, `/profile` | 1–3 |
| `README.md` / `ARCHITECTURE.md` / `HANDOFF.md` | document the branch | 4 |

The harness itself (rails, `context.py`, `permissions.py`, `git_guard`, `gh_guard`,
`reaper`, tools) is **untouched and reused**.

---

## The stages

### Stage 1 — Profiles + launch  *(Tier 1: "it runs as Purple Team")* — ✅ DONE 2026-08-22
**Goal:** `python -m duende --profile purple` boots the Purple Team banner on the
Foundation-Sec brain with the right sampling and persona, and completes a simple task.

- [x] Committable `Modelfile`s in `scripts/` (`Modelfile.foundation-sec-agent` + `-chat`,
      `FROM hf.co/…` so they build on a fresh machine) + `scripts/setup_models.ps1`
      (idempotent `ollama create`; verified it rebuilds both tags).
- [x] **Measured `num_ctx` = 12288** — the largest that stays **100% GPU** on the 3070 Ti
      (14336 spills to 10%/90% CPU/GPU; held even with the card already loaded). Set as the
      purple default.
- [x] `config.py`: `PROFILES = {coding, purple}` (coding `{}` == defaults); `profile` /
      `persona` / `subtitle` fields; `load_config(profile=)` applies the bundle first, then
      user/workspace toml, then env/CLI (later wins). Workspace `profile = "…"` also selects.
- [x] `cli.py`: `--profile` flag; banner subtitle (`Duende v0.1.0 · Purple Team`).
- [x] `prompts.py`: persona split — `coding` intro **byte-for-byte identical to HEAD**
      (diff-verified); `purple` intro (find + fix).
- [x] Tests: `tests/test_profiles.py` (9) — purple bundle, coding-unchanged regression pin,
      persona prompts, toml/CLI precedence. **Full suite 521 green** (was 512).
- **Done:** purple launches (brain `foundation-sec:agent`, ctx 12,288, ~64 tok/s, purple
  persona + reaper active); coding unchanged; tests green.
- ⚠️ **Live finding — Stage 2 confirmed necessary.** The first real run reproduced the
  narration bug exactly: the 8B emitted ` ```json {"name":"list_dir",…}``` ` as **content**
  (Ollama's Llama-3.1 parser doesn't recognize the fenced form → `tools 0`, nothing ran,
  then it hallucinated the listing). This is precisely what Stage 2's fallback parser
  salvages. So Stage 1 = plumbing complete & usable-to-launch; a task that actually
  **runs tools reliably** needs Stage 2.
- **Risk:** low. Pure wiring — landed clean.

### Stage 2 — Live switch + reliability  *(Tier 2: "it holds together on an 8B")*
**Goal:** the 8B's tool-calling slips (measured above) are caught by the harness; a real
security task runs end-to-end.

- [ ] `/profile purple|coding` slash-command — live swap of brain + params + persona
      (reuse the `/model` machinery + a per-turn system-prompt rebuild).
- [ ] **Text-fallback tool-call parser** (`llm.py`): when a reply has no native
      `tool_calls` but the content *is* one (`<|python_tag|>{…}` or a bare
      `{"name":…, "parameters":…}`), salvage it into a `ToolCall`. **Trace each salvage**
      so we can measure how often the 8B needs it. Profile-agnostic (helps any weak model).
- [ ] **Narration nudge** (`agent.py`): reply describes a command but calls nothing →
      targeted nudge via the existing `_no_action_replies` path.
- [ ] Persona rules encoding the test findings: *use the exact paths given; never assume
      `/var/log/…` — confirm with `list_dir`/`search` first*; *justify every severity call*.
- [ ] One real eval turn (e.g. "triage `sample_auth.log`, then write a fail2ban/hardening
      config and verify it parses") — report tool-call rate, salvage frequency, path
      errors, tok/s.
- **Done when:** the eval turn completes with a defensible result; salvage/nudge rates
  recorded; tests green (incl. fallback-parser unit tests).
- **Risk:** medium — this is the real engineering. If salvage + nudges don't get it
  reliable enough, that's the signal to narrow the persona toward analysis (read-heavy,
  where the 8B is strongest) before Stage 3.

### Stage 3 — Security capability  *(Tier 3: "it's good at the job")*
**Goal:** seed the knowledge that turns a security brain into a security *agent*.

- [ ] Skills (markdown, existing skill store): `soc-log-triage`, `cve-reasoning`
      (encode the "never assert a CVE you can't verify" honesty it already shows),
      `vuln-code-review` (cite CWE, prove with a repro), `incident-handoff`,
      `pentest-lab` (authorized-scope framing).
- [ ] Confirm tool strategy: `run_command` covers log/scan work; **no cloud CVE tool**
      (principle #2). Add a bespoke tool only if a live run proves the shell insufficient.
- [ ] A/B: one security task **with vs without** skills (the Duende skills-thesis method).
- **Done when:** skills measurably lift the task; tests green.
- **Risk:** low–medium. Mostly content; leans on the Stage-2 reliability being real.

### Stage 4 — Land it  *(docs + polish)*
- [ ] README section (how to launch the branch, what it's for, the local-only stance).
- [ ] `ARCHITECTURE.md` note on the profile abstraction; `HANDOFF.md`/`EVAL.md` entry.
- [ ] Sweep any harness papercuts found during Stages 1–3; final full test pass.
- **Done when:** documented, all tests green, a demonstrable end-to-end run recorded.

---

## Open design questions (confirm before/at the stage that needs them)

1. **Local-only CVE stance** (Stage 3): no network CVE lookup — agree it stays local?
2. ~~**Purple `num_ctx`** (Stage 1): let the hardware pick~~ → **resolved: 12288** (measured max at 100% GPU; 14336 spills). Overridable per-workspace via `duende.toml`.
3. **Utility/note-taker model**: keep `qwen3:4b` under the purple profile? (It's GPU-
   resident and cheap; default = yes.)

## Evidence appendix — why Stage 2 exists

From the 2026-08-21 tool-calling probe on `foundation-sec:agent`:
- narrates instead of calling on reasoning-heavy prompts → **fallback parser + narration nudge**
- substitutes training-corpus paths (`/var/log/auth.log`) for the real file → **persona path rule**
- under-calls severity in triage (rated a brute-force+compromise "Medium") → **severity-justification rule**

All three are harness-side fixes to a model we don't control — exactly Duende's founding
thesis: *with a small local brain, the harness is most of the product.*
