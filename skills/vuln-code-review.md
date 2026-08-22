---
name: vuln-code-review
description: Review code for security vulnerabilities — hunt the real sinks, name the CWE, and PROVE each finding with a runnable repro before you call it a bug
---
For "review this for security / any vulnerabilities / is this safe / audit this
code" tasks. A vulnerability you cannot demonstrate is a hypothesis, not a
finding. Working code is not a place to guess — prove the flaw with a run.

1. MAP THE ATTACK SURFACE. search the code for where untrusted input ENTERS
   (request params, argv, file contents, env, deserialization) and where it
   REACHES a dangerous SINK. The classic sinks, by search:
   - injection: `eval`, `exec`, `os.system`, `subprocess(..., shell=True)`,
     string-built SQL, `pickle.loads`, template rendering of user input.
   - path/traversal: user value joined into a filesystem path with no check.
   - secrets: `password=`, `api_key=`, `secret=`, `sk-`, tokens hardcoded.
   - authz: a query/route with NO owner/permission check on the caller.
   Follow the data from source to sink; an unreachable sink is not a bug.

2. NAME THE CWE for each candidate (CWE-89 SQLi, CWE-78 OS command injection,
   CWE-22 path traversal, CWE-502 unsafe deserialization, CWE-798 hardcoded
   creds, CWE-285 improper authorization). The CWE names the CLASS — you can
   assert it from the code, unlike a CVE id (see [[cve-reasoning]]).

3. PROVE IT. Write a minimal repro (a test or a run_command one-liner) that
   drives the untrusted value to the sink and shows the effect — a traversal
   reading a file outside the root, an injected `;` running a second command.
   Seeing it fire is the difference between a finding and a false alarm. If you
   cannot reproduce it, say "suspected, unproven" and stop there.

4. RECOMMEND the minimal fix — do NOT apply it to the code under review (this is
   a read-only analysis profile; a human applies it). Name the exact change:
   parameterize the query, drop `shell=True` and pass a list, canonicalize+contain
   the path, move the secret to env, add the owner filter. State how it would be
   re-proven (re-run the repro; it should then FAIL to exploit).

5. REPORT per finding: file:line, CWE, the source->sink path, the repro, the
   fix, and the re-run that proves it closed. Rank by exploitability, not count.
