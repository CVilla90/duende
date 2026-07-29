# Grade a workspace against a hidden acceptance suite — ALWAYS on a copy.
#
#   powershell -File .../sandbox/grade_run.ps1 demos/minecraft_clone mc_accept
#
# Why a copy, every time: the suite starts a server in the target directory and
# writes screenshots into it. Run it against the LIVE workspace and it mutates
# the artifact it is grading, races the agent if a run is still going, and — as
# happened in Session 12 — regenerates a file some test was using as a fixture.
# A fixture an agent can overwrite is not a fixture, and a grader that writes
# into its subject is not an observer.
#
# The copy also keeps the suite honest about what it is grading: only the files
# a user would actually get. If the game needs something that lives outside the
# copied set, that is a finding, not an inconvenience.

param(
    [Parameter(Mandatory = $true, Position = 0)] [string] $Workspace,
    [Parameter(Position = 1)] [string] $Suite = 'mc_accept',
    [string] $Python = '',
    [switch] $Keep
)

$root = Split-Path -Parent $PSScriptRoot

if ([System.IO.Path]::IsPathRooted($Workspace)) { $ws = $Workspace }
else { $ws = Join-Path $root $Workspace }
if (-not (Test-Path $ws)) { throw "workspace not found: $ws" }
$ws = (Resolve-Path $ws).Path

$accept = Join-Path $root "sandbox\$Suite\accept.py"
if (-not (Test-Path $accept)) { throw "suite not found: $accept" }

# The eval interpreter, not the agent's and not bare `python` (which on this
# machine is an unrelated project's venv — see duende/env_guard.py).
if (-not $Python) {
    $Python = Join-Path $root 'sandbox\mc_env\Scripts\python.exe'
}
if (-not (Test-Path $Python)) { throw "eval python not found: $Python" }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$copy = Join-Path $env:TEMP "duende_grade_$stamp"
New-Item -ItemType Directory -Force $copy | Out-Null

# Only what a user would receive. Excluding .duende/ also keeps the agent's own
# notes, plan and snapshots out of reach of a suite that must not read them.
$exclude = @('.duende', '__pycache__', 'node_modules', '.git')
Get-ChildItem $ws -Force | Where-Object { $exclude -notcontains $_.Name } | ForEach-Object {
    Copy-Item $_.FullName -Destination $copy -Recurse -Force
}

Write-Host "workspace : $ws"
Write-Host "graded copy: $copy"
Write-Host "suite      : $accept"
Write-Host ""

& $Python $accept $copy
$code = $LASTEXITCODE

if ($Keep) {
    Write-Host ""
    Write-Host "copy kept at: $copy"
} else {
    Remove-Item -Recurse -Force $copy -ErrorAction SilentlyContinue
}
exit $code
