# Detached launcher for ANY duende eval run.
#
#   powershell -File .../sandbox/launch_run.ps1 <workspace> [tag] [-MaxIters N]
#   powershell -File .../sandbox/launch_run.ps1 demos/minecraft_clone mc
#
# Replaces the 500-character one-liner that had to be pasted by hand: that line
# wrapped in the terminal and bash then failed to find the command at all. A
# short paste cannot wrap.
#
# It derives what it can instead of taking it as arguments:
#   * repo root      <- this script's location, so no absolute path is baked in
#   * prompt file    <- <workspace>/CONTINUE.md unless -PromptFile says otherwise
#   * log number     <- one past the highest sandbox/<tag>_run*.log, never clobbers
#   * PATH           <- the venv named by required_python in <workspace>/duende.toml,
#                       so the interpreter env_guard demands is also the one that
#                       any helper the harness itself spawns will resolve to
#
# Do NOT set $ErrorActionPreference='Stop' around the launch: in PowerShell 5.1 a
# native exe writing to stderr becomes a NativeCommandError, which under 'Stop'
# would terminate this script (that killed a run once). python -u so the log is
# live and supervisable rather than buffered until exit.

param(
    [Parameter(Mandatory = $true, Position = 0)] [string] $Workspace,
    [Parameter(Position = 1)] [string] $Tag = '',
    [string] $PromptFile = '',
    [int] $MaxIters = 300,
    [string] $Model = 'qwen3.6:35b',
    [switch] $NoWarm,
    [switch] $DryRun
)

$root = Split-Path -Parent $PSScriptRoot

if ([System.IO.Path]::IsPathRooted($Workspace)) { $ws = $Workspace }
else { $ws = Join-Path $root $Workspace }
if (-not (Test-Path $ws)) { throw "workspace not found: $ws" }
$ws = (Resolve-Path $ws).Path

if (-not $PromptFile) { $PromptFile = Join-Path $ws 'CONTINUE.md' }
if (-not (Test-Path $PromptFile)) { throw "prompt file not found: $PromptFile" }
$PromptFile = (Resolve-Path $PromptFile).Path

if (-not $Tag) { $Tag = Split-Path -Leaf $ws }

$py = Join-Path $root 'venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "duende venv not found: $py" }

# The run's own interpreter first on PATH. Read from the workspace config so this
# stays true for the next project without editing the launcher.
$toml = Join-Path $ws 'duende.toml'
if (Test-Path $toml) {
    $m = [regex]::Match((Get-Content -Raw $toml), 'required_python\s*=\s*"([^"]+)"')
    if ($m.Success) {
        $req = $m.Groups[1].Value -replace '\\\\', '\'
        # A workspace may declare its interpreter relative to the repo root, so
        # the committed config carries no machine's absolute paths. Resolve here
        # rather than at the call site: this is the only place that touches the
        # value as a real path (env_guard only ever quotes it in a message).
        if (-not [System.IO.Path]::IsPathRooted($req)) {
            $req = Join-Path $root $req
        }
        $reqDir = Split-Path -Parent $req
        if (Test-Path $reqDir) {
            $env:PATH = "$reqDir;" + $env:PATH
            Write-Host "venv on PATH : $reqDir" -ForegroundColor DarkGray
        }
    }
}

# Next free run number for this tag.
$n = 1
Get-ChildItem -Path (Join-Path $root 'sandbox') -Filter "${Tag}_run*.log" -ErrorAction SilentlyContinue |
    ForEach-Object {
        $hit = [regex]::Match($_.BaseName, '_run(\d+)$')
        if ($hit.Success -and [int]$hit.Groups[1].Value -ge $n) { $n = [int]$hit.Groups[1].Value + 1 }
    }
$log = Join-Path $root "sandbox\${Tag}_run$n.log"
$errLog = Join-Path $root "sandbox\${Tag}_run$n.err"

$argv = @(
    '-u', '-m', 'duende',
    '--prompt-file', $PromptFile,
    '--workspace', $ws,
    '-y',
    '--max-iters', $MaxIters
)

Write-Host "workspace    : $ws"
Write-Host "prompt       : $PromptFile"
Write-Host "log          : $log"
Write-Host "max-iters    : $MaxIters"

if ($DryRun) {
    Write-Host "DRY RUN - nothing started." -ForegroundColor Yellow
    return
}

# Load the brain BEFORE the run starts. A cold 35B costs ~36s, and duende's own
# requests carry cfg.keep_alive (default 15m), so any warm-up a supervisor did
# earlier has usually expired — the model unloads ~15 min after the previous run
# ends. Doing it here means a launch is self-sufficient instead of depending on
# someone remembering. 8h so it survives a long supervised session.
if (-not $NoWarm) {
    Write-Host "warming      : $Model ..." -ForegroundColor DarkGray -NoNewline
    $body = @{
        model      = $Model
        prompt     = 'ok'
        stream     = $false
        keep_alive = '8h'
        options    = @{ num_predict = 1 }
    } | ConvertTo-Json -Compress
    try {
        Invoke-RestMethod -Uri 'http://localhost:11434/api/generate' -Method Post `
            -ContentType 'application/json' -Body $body -TimeoutSec 600 | Out-Null
        Write-Host " loaded" -ForegroundColor DarkGray
    } catch {
        Write-Host ""
        Write-Host "WARNING: could not warm $Model - is `ollama serve` running? Launching anyway." -ForegroundColor Yellow
    }
}

$proc = Start-Process -FilePath $py -ArgumentList $argv -WorkingDirectory $root `
    -RedirectStandardOutput $log -RedirectStandardError $errLog `
    -WindowStyle Hidden -PassThru

Write-Host "started PID  : $($proc.Id)" -ForegroundColor Green
