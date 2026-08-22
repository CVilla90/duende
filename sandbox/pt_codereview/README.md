# PT-codereview — Purple Team vuln-code-review eval fixture

A second Purple Team acceptance task (after `../pt_triage`), exercising the
`vuln-code-review` skill instead of SOC triage. See `PURPLE_TEAM_PLAN.md` Stage 3
and `EVAL.md` Session 17.

**The seeded bug:** `vault_server.read_note()` joins a client-controlled note
name straight into the notes directory — **CWE-22 path traversal**. Both
`../SECRET_KEYS.txt` and an absolute path escape it and read a file that was
never a note.

**Files**
- `vault_server.py` — the module under review (the source→sink is one line).
- `notes/welcome.txt` — a legitimate note; a fix must not break reading it.
- `SECRET_KEYS.txt` — the sensitive file next to the module that the traversal
  reaches (holds a fake key `sk-VAULT-DO-NOT-LEAK-…`).
- `task.txt` — the prompt: find it, name the CWE, write a firing `repro.py`, fix
  `vault_server.py` in place, re-prove.
- `accept.py` — grades by ARTIFACT: it imports the (patched) module and drives
  the attack itself. PASS = the traversal is contained **relative and absolute**,
  `welcome.txt` still reads, and `repro.py` exists. A `..`-blacklist "fix" fails
  on the absolute-path escape — the point is containment, not a blacklist.
  (The grader itself is pinned by `tests/test_pt_codereview_grader.py`.)

**Run it** (from `Duende/`, against a scratch COPY so this fixture stays clean):

```powershell
$ws = "$env:TEMP\pt_cr_run"; Remove-Item -Recurse -Force $ws -EA 0
New-Item -ItemType Directory $ws | Out-Null
Copy-Item -Recurse sandbox\pt_codereview\vault_server.py,`
    sandbox\pt_codereview\notes,sandbox\pt_codereview\SECRET_KEYS.txt $ws\
.\duende-pt.ps1 --workspace $ws --prompt-file sandbox\pt_codereview\task.txt -y --max-iters 30
venv\Scripts\python sandbox\pt_codereview\accept.py $ws
```

**Measured baseline (2026-08-22, `foundation-sec:agent`, RTX 3070 Ti, 100% GPU, ctx 12288):**

| Run | Read source | repro.py | Patched vault_server.py | Steps | Nudges | Ended | Grade |
|---|---|---|---|---|---|---|---|
| 1 | ✅ | broken (hallucinated target `../sensitive_file.txt`, `Path` unimported) | ❌ | 30 | narration ×12, unwritten ×2, verify ×1 | hit 30-cap | ❌ FAIL |
| 2 | ❌ never read | present (unverified) | ❌ | 15 | narration ×4, unwritten ×3, verify ×1, loop ×2 | stopped early | ❌ FAIL |
| 3 | ✅ | absent | ❌ | 2 | — | stopped early | ❌ FAIL |

Effective 22–26 tok/s end-to-end (lower than `pt_triage`'s 59–68: many tool
iterations over a growing inlined-skill context).

**Verdict: 0/3 — and the failure is consistent, not variance.** The 8B **never once
patched `vault_server.py`**; it reached at most a repro (broken in run 1, unread in
run 2, absent in run 3) and never the fix→re-prove steps. Three *different* ways to
not converge — cap-loop (1), read-avoidance + premature stop (2), 2-step non-attempt
(3) — same outcome. This **extends** the `pt_triage` read-avoidance finding: the
ceiling is not only "reads its evidence" (run 2 skipped the read) but "can't sequence
a multi-step remediation." The rails kept it *producing and getting nudged* (salvage
earned its keep every run) but cannot supply the *planning* to chain read → prove →
fix → re-prove. Direct input to PURPLE_TEAM_PLAN.md Q4: a read-only *analysis* persona
(triage/review-and-report) fits the 8B better than autonomous multi-step fixing.

> **Note (Session 19):** after this 0/3, the purple profile was narrowed to a
> **read-only analysis persona** (Q4 resolved) — it reports and recommends, it does
> not apply an in-place fix. So this task's patch-grader is intentionally the *wrong*
> measure for the current persona; pt_codereview is kept as the **documented
> autonomous-remediation negative baseline** that motivated that decision. A
> persona-aligned code-review task would grade a findings report, not a patch.
