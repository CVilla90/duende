#Requires -Version 5.1
<#
.SYNOPSIS
  Launch Duende as Purple Team (the `purple` profile) — a shortcut for
  `venv\Scripts\python -m duende --profile purple`.

.DESCRIPTION
  Resolves this repo's venv relative to the script's own location, so it works
  from any working directory. Any extra arguments pass straight through, so
  one-shot and overrides still work:

    .\duende-pt.ps1                       # interactive Purple Team REPL
    .\duende-pt.ps1 -p "triage sample_auth.log"   # one-shot
    .\duende-pt.ps1 --workspace sandbox\pt_triage

  Needs the foundation-sec:* Ollama tags — see scripts\setup_models.ps1.
#>
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root 'venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Error "venv not found at $py — run: py -m venv venv; venv\Scripts\pip install -r requirements.txt"
    exit 1
}
& $py -m duende --profile purple @args
exit $LASTEXITCODE
