# Detached launcher for the T8 run.
# The agent harness must outlive the tool call that starts it, so this script is
# launched via Start-Process and owns the run for its full duration.
#
# Do NOT set $ErrorActionPreference='Stop' here, and do NOT use `*>`: in
# PowerShell 5.1 a native exe's stderr write becomes a NativeCommandError, which
# under 'Stop' terminates this script and kills the run with it (happened once).
# Separate streams, default 'Continue', python -u so the log is live not buffered.
# Derived from this script's own location (it lives in <root>/sandbox), so the
# committed file carries no machine's absolute paths — same rule as launch_run.ps1.
$root = Split-Path -Parent $PSScriptRoot

# The isolated run venv FIRST on PATH, so `python`/`pip`/`pytest`/`alembic` inside
# run_command resolve there and never to the work venv that owns bare `python`.
$env:PATH = "$root\sandbox\t8_env\Scripts;" + $env:PATH

Set-Location $root
# PowerShell 5.1 builds a NATIVE command line without escaping embedded double
# quotes, so a `"` in the prompt splits the -p argument and argparse rejects the
# remainder (cost one failed launch). Escape them on the way through.
$prompt = (Get-Content -Raw "$root\sandbox\t8_resume.txt") -replace '"', '\"'

& "$root\venv\Scripts\python.exe" -u -m duende `
    -p $prompt `
    -y `
    --max-iters 120 `
    --workspace "$root\sandbox\t8_shop" `
    > "$root\sandbox\t8_run2.log" 2> "$root\sandbox\t8_run2.err"
