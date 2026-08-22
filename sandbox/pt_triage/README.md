# PT-triage — Purple Team SOC-triage eval fixture

The Stage-2 acceptance task for the Foundation-Sec brain (see `PURPLE_TEAM_PLAN.md`
Stage 2 and `EVAL.md` Session 15).

**Files**
- `sample_auth.log` — an sshd auth log seeding a brute-force burst from
  `203.0.113.45` **followed by** `Accepted password for root` (a real compromise,
  so the severity rule is on trial), plus benign logins and noise IPs.
- `task.txt` — the prompt: triage the log, write a fail2ban `jail.local`, verify it
  parses.
- `accept.py` — grades a run by its artifacts (jail.local exists + parses + is a
  real sshd jail), never by the model's prose.

**Run it** (from `Duende/`, against a scratch COPY so this fixture stays clean):

```powershell
$ws = "$env:TEMP\pt_run"; Remove-Item -Recurse -Force $ws -EA 0
New-Item -ItemType Directory $ws | Out-Null
Copy-Item sandbox\pt_triage\sample_auth.log $ws\
venv\Scripts\python -m duende --profile purple --workspace $ws `
    --prompt-file sandbox\pt_triage\task.txt -y --max-iters 30
venv\Scripts\python sandbox\pt_triage\accept.py $ws
```

**Measured baseline (2026-08-22, `foundation-sec:agent`, RTX 3070 Ti, 100% GPU):**

| Harness | Steps | Tools | Salvaged | Nudges | tok/s | jail.local | Verdict |
|---|---|---|---|---|---|---|---|
| salvage + narration only | 3 | 1 | 1/1 | narration ×1 | 68.2 | ❌ over-claimed | ⚠️ triage right, remediation invented |
| + unwritten-file rail | 7 | 5 | 3/5 | unwritten_file ×1 | 59.5 | ✅ on disk, parses | ✅ end-to-end |

The native Llama-3.1 tool parser missed every file-op call (fenced-JSON in the
content channel); the text-fallback parser (`duende/llm.py`) salvaged them. Without
it this task is dead on arrival — the harness is most of the product.
