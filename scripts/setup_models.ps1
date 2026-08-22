<#
.SYNOPSIS
  Build the Foundation-Sec brain tags Duende's "purple" (Purple Team) profile uses.

.DESCRIPTION
  Idempotent: re-running just recreates the tags from the committed Modelfiles.
  `ollama create` pulls the base GGUF from Hugging Face on first run, so a fresh
  machine needs nothing pre-pulled. Requires Ollama on PATH.

  foundation-sec:agent  -> tool-calling brain Duende drives (needed for --profile purple)
  foundation-sec:chat   -> plain chat tag for talking to the model directly (optional)

.EXAMPLE
  ./scripts/setup_models.ps1
#>

$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Error "ollama not found on PATH. Install Ollama first: https://ollama.com"
    exit 1
}

Write-Host "Building foundation-sec:agent (tool-calling; used by 'duende --profile purple')..."
ollama create foundation-sec:agent -f (Join-Path $here "Modelfile.foundation-sec-agent")
if ($LASTEXITCODE -ne 0) { Write-Error "foundation-sec:agent build failed"; exit 1 }

Write-Host "Building foundation-sec:chat (interactive Q&A; optional)..."
ollama create foundation-sec:chat -f (Join-Path $here "Modelfile.foundation-sec-chat")
if ($LASTEXITCODE -ne 0) { Write-Error "foundation-sec:chat build failed"; exit 1 }

Write-Host ""
Write-Host "Done. Sanity check (Capabilities should list 'tools'):"
Write-Host "  ollama show foundation-sec:agent"
