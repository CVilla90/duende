---
name: soc-log-triage
description: Triage a security/auth log for compromise — count by source, tell an attempt from a breach, rate by outcome, write and verify a fail2ban/hardening remediation
---
For "triage this log / any compromise? / who attacked / harden against this"
tasks over an auth, sshd, web, or firewall log. The brain's instinct is to
reason from memory and narrate a summary — do the opposite: read the real bytes,
count them, then reason from what you counted.

1. FIND THE REAL FILE FIRST. Use list_dir/search to locate the exact log the
   user named. NEVER assume /var/log/auth.log or any conventional path — the
   file is where the user put it. Read it with read_file. If it is large,
   run_command a filter (Select-String / grep) over the real path, not a guess.

2. COUNT, don't eyeball. Per source IP/user, tally failed vs accepted:
   - failures by IP: how many, how fast, how many distinct usernames tried
     (username spraying vs one account) — a burst from one IP is a brute force.
   - the pivot that matters: a `Failed password` burst FOLLOWED by an
     `Accepted`/success from the SAME source is a COMPROMISE, not an attempt.
   Print the counts (the evidence) before you rate anything.

3. RATE BY OUTCOME, and justify with the lines you saw:
   - attempts only, all failed  -> Low/Medium (noise / probing).
   - successful login after a brute-force burst, or any post-login action by
     the attacker -> HIGH/CRITICAL. Rate what HAPPENED, not what was tried.
   Never soften a compromise to "Medium" because most lines were failures.

4. REMEDIATE and VERIFY it — a config you did not run is not done:
   - write the artifact (e.g. fail2ban `jail.local`: `[sshd]` with maxretry,
     findtime, bantime, and a banaction) with write_file.
   - PROVE it parses: run_command python configparser (INI) / the tool's own
     `-t`/validate, and READ the real output. Do not claim it parsed — show it.

5. REPORT: source IP(s), the compromised account (if any), the severity + the
   exact evidence, and the remediation you wrote and verified. State plainly
   what you did NOT do. A triage that invents an IP or a fix is worse than none.
