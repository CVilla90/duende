---
name: verify-server-app
description: Verify any server-based app (Next.js, Express, FastAPI, Flask, ...) when commands cannot run forever — build with a long timeout, then start/probe/stop in ONE terminating command. Use BEFORE claiming a server app or API route works.
---

# Verifying server apps

run_command waits for the command to EXIT. A dev server never exits — running
one just burns the timeout and gets tree-killed. Verify in two stages instead.

## Stage 1 — build/compile first (slow is normal)

- Builds and installs legitimately take minutes. Pass a bigger timeout:
  `run_command(command="npx next build", timeout=300)`.
- A failing build is a REAL defect: read the FIRST error, not the last line.
- Next.js: success writes `.next/BUILD_ID`. No BUILD_ID = it has never built.
- The typechecker compiles EVERY .ts/.tsx in the tree — delete dead files.

## Stage 2 — start, probe, stop: ONE command that terminates on its own

PowerShell pattern (adapt port, paths, endpoints):

```powershell
$p = Start-Process cmd -ArgumentList '/c npx next start -p 3123' -PassThru -WindowStyle Hidden -RedirectStandardOutput srv.log -RedirectStandardError srv.err
$ok = $false
foreach ($i in 1..15) {
  Start-Sleep -Seconds 2
  try { $r = Invoke-WebRequest http://localhost:3123 -UseBasicParsing -TimeoutSec 3; $ok = $true; break } catch {}
}
if ($ok) {
  "HOME: $($r.StatusCode)"
  try {
    $api = Invoke-WebRequest http://localhost:3123/api/contact -Method POST -Body '{"name":"t","email":"t@t.io","message":"probe"}' -ContentType 'application/json' -UseBasicParsing -TimeoutSec 10
    "API: $($api.StatusCode) $($api.Content)"
  } catch { "API FAILED: $($_.Exception.Message)" }
} else { "SERVER NEVER CAME UP"; Get-Content srv.log, srv.err -ErrorAction SilentlyContinue | Select-Object -Last 20 }
taskkill /PID $($p.Id) /T /F | Out-Null
```

- `taskkill /T` kills the whole tree (cmd -> npx -> node); `Stop-Process` alone
  orphans the node child and the port stays busy.
- Use an uncommon port (3123) so a stray server on 3000 can't fake a pass.
- Probe failed? READ `srv.log` / `srv.err` — the answer is in the server's own
  output, not in your source code.

## Prove the side effect, not just the status code

A 200 from a POST is not proof. Check the row landed:

```powershell
py -c "import sqlite3; c = sqlite3.connect('prisma/dev.db'); print(c.execute('SELECT COUNT(*), MAX(rowid) FROM ""Submission""').fetchone())"
```

(Adjust table name from prisma/schema.prisma.)

## Rules

- NEVER "verify" by grepping or re-reading your own source — that proves
  nothing (seen live: an agent shipped a broken app "verified" by grep).
- For static HTML (no server), use the verify-web-app skill instead.
- Clean up: kill every process you started, delete probe artifacts (srv.log,
  srv.err) or add them to .gitignore.
