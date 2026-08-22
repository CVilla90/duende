---
name: incident-handoff
description: Write a security incident report / handoff — a factual timeline, severity with evidence, scope, remediation taken vs pending, and a clean next-analyst handoff
---
For "write up this incident / hand this off / document what happened / incident
report" tasks. The reader is the next responder at 3am — they act on what you
write, so every line must be evidence they can re-check, not your impression.

1. SEPARATE FACT FROM INFERENCE, always. "Log shows Accepted password for root
   from 203.0.113.45 at 09:01:22" is fact. "The attacker likely pivoted" is
   inference — label it. A handoff that blurs the two gets the next analyst
   chasing your guess as if it were data.

2. STRUCTURE the report file (INCIDENT.md at the workspace root):
   - SUMMARY: one line — what happened, to what, how bad.
   - SEVERITY: Low/Med/High/Critical WITH the specific evidence (rate the
     OUTCOME — a successful breach is not "Medium"; see [[soc-log-triage]]).
   - TIMELINE: timestamped events in order, each with its source line/file.
   - SCOPE: what is confirmed affected vs what is unknown/unchecked. Unknown is
     a first-class entry, never silently omitted.
   - IOCs: the concrete indicators (IPs, users, hashes, files) you actually saw.
   - REMEDIATION: DONE (with the verification that proves it) vs PENDING (with
     who/what is needed). Never mark pending work done.

3. GROUND EVERY CLAIM in a real artifact. Cite file:line or the command whose
   output you read. If you did not verify it, write "unverified".

4. HAND OFF CLEANLY: end with "NEXT STEPS" — the exact commands/checks the next
   analyst should run, and the open questions. Assume they have your files but
   not your memory.

5. Do NOT dramatize or pad. Terse, dated, checkable. The report IS the
   deliverable; its value is that someone can trust it without redoing your work.
