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

**Measured baseline:** NOT YET MEASURED — no live `foundation-sec:agent` run has
been graded on this task yet. (Design principle #4: a reliability claim carries a
number, so this table stays empty until a real run fills it. The grader and the
seeded vuln are verified — see the grader test — the model's behaviour on it is
the pending part.) Expected watch-points, from `pt_triage`: does the 8B READ
vault_server.py before reporting, and does it write a repro that actually fires
rather than asserting the finding? The inline-skill delivery should feed it the
`vuln-code-review` playbook automatically.
