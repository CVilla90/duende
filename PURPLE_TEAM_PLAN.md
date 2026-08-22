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
| Launch | **`--profile purple` flag + `/profile` live-switch + `duende-pt.ps1` shortcut** (shipped Session 17). |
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
| `duende/cli.py` | `/profile` slash-command; `salvaged` in turn/session stats | 2 ✅ |
| `duende/llm.py` | **text-fallback tool-call parser** (`parse_text_tool_calls`) + `ToolCall.salvaged`; salvage wired into `OllamaBackend.chat` | 2 ✅ |
| `duende/config.py` | `_apply_profile` resets profile-owned fields first (live-switch fix) | 2 ✅ |
| `duende/agent.py` | `switch_profile`; `_narration_nudge`; **`_unwritten_file_nudge` (17th rail)**; salvage counters + trace | 2 ✅ |
| `duende/prompts.py` | `PERSONA_RULES` (purple path/severity/CVE rules; coding `""`) | 2 ✅ |
| `skills/` | 5 security playbooks (soc-log-triage, cve-reasoning, vuln-code-review, incident-handoff, pentest-lab) | 3 ✅ |
| `duende/config.py` + `agent.py` + `tools/skills.py` | `inline_skills` (purple on) — inline a matched skill's BODY (`skill_body`) so a brain that won't call `use_skill` still gets the playbook | 3 ✅ |
| `sandbox/pt_triage/` | reproducible SOC-triage fixture + `accept.py` grader | 2–3 ✅ |
| `tests/` | fallback (20), narration (12), unwritten-file (12), profile/switch/skills (22) | 1–3 ✅ |
| `README.md` / `ARCHITECTURE.md` / `HANDOFF.md` | document the branch | 4 |

The harness core (`context.py`, `permissions.py`, `git_guard`, `gh_guard`, `reaper`,
tools) is **untouched and reused**. Stage 2 added exactly ONE new rail
(`_unwritten_file_nudge`) — written after a live run showed the existing 16 miss a
weak brain that claims a file it never wrote (principle #3), and profile-agnostic.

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

### Stage 2 — Live switch + reliability  *(Tier 2: "it holds together on an 8B")* — ✅ DONE 2026-08-22
**Goal:** the 8B's tool-calling slips (measured above) are caught by the harness; a real
security task runs end-to-end.

- [x] `/profile purple|coding` slash-command — live swap of brain + params + persona.
      Reuses the `/model` machinery; `Agent.switch_profile` retargets the backend and
      rebuilds the system prompt in place. **Fixed a latent bug:** `_apply_profile` now
      resets the profile-owned fields to defaults *first*, so `purple → coding` (coding's
      bundle is empty) actually restores qwen instead of a half-purple hybrid.
- [x] **Text-fallback tool-call parser** (`llm.py` `parse_text_tool_calls`): salvages a
      call the runtime left in the content channel — `<|python_tag|>{…}`, a fenced
      ```json``` block, a bare `{"name":…, "parameters":…}`, a `function`-wrapper, or a
      list. **Conservative: only fires against REAL tool names**, so a JSON config the
      agent prints as its answer is never mistaken for a call. `ToolCall.salvaged` +
      trace field + `result/session.salvaged` counters make the rate measurable.
- [x] **Narration nudge** (`agent.py` `_narration_nudge`): first-person intent to act
      (`_INTENT_RE`) + a visible command (`_CMD_LINE_RE`/`_FENCE_SHELL_RE`) with no tool
      call → a targeted "run it now" at strikes 1–2, ahead of the generic backstop.
- [x] Persona rules (`prompts.py` `PERSONA_RULES["purple"]`): exact-paths-only /
      never-assume-`/var/log`; investigate by RUNNING not describing; **rate the OUTCOME,
      justify every severity**; only assert a locally-verifiable CVE/IOC. `coding` rules
      are `""` (system prompt still byte-for-byte HEAD, diff-verified).
- [x] **NEW rail — unwritten-file claim guard** (`agent.py` `_unwritten_file_nudge`):
      the live run revealed a failure the 16 didn't cover, so a 17th was written after
      watching it fail (principle #3). A final report claiming a file was written/verified
      while that file is not on disk → nudge to actually do it. Grounds on the filesystem,
      skips honest negations and parenthetical tool-mentions.
- [x] One real eval turn — **SOC triage → fail2ban `jail.local` → verify it parses**, run
      twice (see EVAL.md Session 15):
      - salvage+narration only → correct triage but **over-claimed** the write+verify
        (nothing on disk): 3 steps, 1 tool, **1/1 salvaged**, 1 narration nudge, 68.2 tok/s.
      - **+ unwritten-file rail → full end-to-end**: 7 steps, 5 tools, **3/5 salvaged**,
        1 unwritten-file nudge, 0 fails, 59.5 tok/s; `jail.local` on disk and parsing,
        triage correct (root compromise, 203.0.113.45, High). **Native parser caught only
        the 2 `run_command` calls — every file-op call needed salvage.**
- **Done:** the eval turn completes with a defensible result; salvage/nudge rates
  recorded; **573 tests green** (was 521): 20 fallback-parser, 12 narration, 12
  unwritten-file, 7 profile/switch. Tests: `test_fallback_parser.py`,
  `test_narration_nudge.py`, `test_unwritten_file.py`, `test_profiles.py`.
- **Finding:** the 8B is strong at read-heavy analysis but under-drives multi-step
  follow-through — it declares later steps done after doing the first. The harness now
  forces the read (narration nudge + salvage) and the write/verify (unwritten-file rail).
  Persona-narrowing toward analysis was NOT needed; the rails held.
- **Risk:** medium — landed. The real engineering; salvage + nudges got it reliable
  enough that Stage 3 (skills) can build on it rather than narrowing the persona.

### Stage 3 — Security capability  *(Tier 3: "it's good at the job")* — ✅ DONE 2026-08-22 (with an open finding)
**Goal:** seed the knowledge that turns a security brain into a security *agent*.

- [x] Skills authored in `skills/`: `soc-log-triage`, `cve-reasoning` (encodes the
      "never assert a CVE you can't verify offline" honesty), `vuln-code-review`
      (source→sink + CWE + a runnable repro), `incident-handoff` (fact vs inference,
      IOCs, done-vs-pending), `pentest-lab` (authorized-scope-first). Cross-linked with
      `[[…]]`. Matcher validated: each pulls the right skill; **no coding task pulls a
      security skill** (keyword hygiene checked).
- [x] Tool strategy confirmed: `run_command` covers log/scan work; **no cloud CVE tool**
      (principle #2 / Open Q1 — resolved local-only; the honesty is a skill, not a
      network call). No bespoke tool needed — the shell sufficed in every live run.
- [x] A/B (EVAL.md **Session 16**): PT-triage with vs without skills, run twice. It
      surfaced two delivery failures and forced two fixes:
      - **the 8B ignores a skill HINT** (never calls `use_skill`) → `cfg.inline_skills`
        (on for purple): inline the matched skill's BODY, force-feed not offer. Trace
        confirms `inlined=soc-log-triage`.
      - **the 8B repeats its over-claim** → `_UNWRITTEN_BUDGET=3` replaces the once-per-turn
        latch; round-2 fired it twice and the artifact landed.
- **Done:** skills authored + a delivery mechanism that reaches the 8B; **578 tests
  green** (was 573). The harness now reliably makes the 8B PRODUCE and VERIFY an
  artifact end to end.
- ⚠️ **OPEN FINDING (the honest one) — read-avoidance.** The rails make the *artifact*
  reliable; they do **not** make the *analysis* correct. In the inlined-skill run the
  8B called `list_dir` instead of `read_file`, never read the log, and reported a
  **hallucinated** attacker IP. Across 5 purple runs it read the real evidence in only
  2 — uncorrelated with skills at n=1/cell (NOT "skills hurt"; the signal is variance).
  Whether inlined skills lift *correctness* is unproven; they lifted *engagement*, not
  the read. **This is the Stage-2 contingency come true** → the next lever is a
  purple-profile *"no finding without evidence you actually read"* constraint (rail or
  persona-narrowing). **Flagged for Carlos as a design decision, not built** — it needs
  his call on how hard to constrain a security agent's analysis vs let it reason.
  **Second data point (Session 18):** on `pt_codereview` (a 4-step task) the 8B went
  **0/3 — never once patched the file**, in three different non-convergence patterns;
  even the runs that DID read the source couldn't sequence read→prove→fix→re-prove
  (raising `--max-iters` won't help — 2/3 stopped voluntarily before the cap). So the
  ceiling is task LENGTH as well as read-avoidance. This tilts Q4 toward the
  **read-only *analysis* persona** (triage / review-and-report, human applies the fix)
  over autonomous multi-step remediation — still Carlos's call, now better evidenced.
  **→ RESOLVED (Session 19):** Carlos chose the read-only persona; implemented and
  validated (pt_triage still passes AND read the log twice). See Q4 below and EVAL 19.
- **Risk:** low–medium — landed. Content + two measured harness fixes; the open finding
  is about the model's ceiling, not a defect in the wiring.

### Stage 4 — Land it  *(docs + polish)* — ✅ DONE 2026-08-22
- [x] README "Profiles — coding, and Purple Team" section (how to launch, local-only
      stance, the three harness additions); `/profile` added to the command list.
- [x] `ARCHITECTURE.md` "Profiles — a second brain behind the same harness" (the profile
      abstraction + the 8B-driven harness growth); two new rows in the guard-rail glance
      (Narration nudge, Unwritten-file guard). `EVAL.md` Sessions 15–16; `HANDOFF.md`
      session-close block (local, gitignored).
- [x] Papercuts swept: the `purple→coding` reset bug (Stage 2) and the once-per-turn
      unwritten-file latch (Stage 3) both fixed live. Final pass: **578 tests green**.
- **Done:** documented; all tests green; two end-to-end runs recorded (EVAL 15: rails,
  EVAL 16: the A/B). Not pushed — Carlos's call (push over `github-personal`, never `gh`).

### Stage 5 — Polish  *(optional depth from Session 16)* — ▶ PARTIAL 2026-08-22
- [x] `duende-pt.ps1` launcher (one line for `--profile purple`; forwards args; venv
      resolved relative to the script). README Profiles section documents it.
- [x] Second eval task `sandbox/pt_codereview/` — `vuln-code-review` skill, seeded
      **CWE-22** path traversal, artifact-based grader pinned by 5 tests. Live 8B
      baseline **measured: 0/3** (EVAL.md Session 18) — never patched the file; the
      4-step read→prove→fix→re-prove chain exceeds its convergence.
- [ ] More paired A/B runs (Session 16 is n=1/cell) — needs live `foundation-sec:agent`
      time; deferred, not required for the branch to be usable.
- **Done so far:** launcher + second task, **583 tests green** (was 578). Not pushed.

---

## Open design questions (confirm before/at the stage that needs them)

1. ~~**Local-only CVE stance** (Stage 3): no network CVE lookup~~ → **resolved: stays
   local.** Encoded as the `cve-reasoning` skill (assert only what you can verify
   offline, hedge the rest) rather than a network tool — keeps principle #2 intact.
   *(Confirm with Carlos if a future engagement genuinely needs online NVD.)*
2. ~~**Purple `num_ctx`** (Stage 1): let the hardware pick~~ → **resolved: 12288** (measured max at 100% GPU; 14336 spills). Overridable per-workspace via `duende.toml`.
3. **Utility/note-taker model**: `qwen3:4b` kept under purple (not a profile override) —
   GPU-resident and cheap, and the note-taker is model-agnostic. Default = yes, unchanged.
4. ~~**NEW — read-first constraint for purple?**~~ → **RESOLVED (Session 19): narrow the
   purple persona to read-only analysis.** Carlos's call, given the Session 18 0/3 that
   showed the ceiling is task-length as well as read-avoidance. Implemented in persona,
   NOT as a rail (principle #3): `PERSONA_RULES["purple"]` now opens READ-ONLY
   (investigate + REPORT; a fix is a recommendation, don't edit the code under review),
   adds a "READ before you conclude" bullet, and makes the deliverable one findings
   report. Validation: `pt_triage` still PASSES under the new persona and **read the log
   twice** (n=1, encouraging on read-avoidance). `pt_codereview` stays as the autonomous-
   fix negative baseline. The rail option is parked — reconsider only if a read-only run
   still fabricates.

## Evidence appendix — why Stage 2 exists

From the 2026-08-21 tool-calling probe on `foundation-sec:agent`:
- narrates instead of calling on reasoning-heavy prompts → **fallback parser + narration nudge**
- substitutes training-corpus paths (`/var/log/auth.log`) for the real file → **persona path rule**
- under-calls severity in triage (rated a brute-force+compromise "Medium") → **severity-justification rule**

Added from the 2026-08-22 Stage-2 live eval (EVAL.md Session 15), a fourth slip the
probe didn't reach because the probe never ran a full task:
- **declares a multi-step task done after doing step one** — wrote a confident
  "created `jail.local` and verified it parses" with nothing on disk → **unwritten-file rail**.
  Also measured: the native Llama-3.1 parser missed EVERY file-op call (fenced-JSON in the
  content channel); 3/5 tool calls in the passing run were salvaged — the parser is load-bearing.

All four are harness-side fixes to a model we don't control — exactly Duende's founding
thesis: *with a small local brain, the harness is most of the product.*
