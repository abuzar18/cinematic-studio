<#
.SYNOPSIS
  Sets up the story writers. Both use your existing subscription, no API key.
    claude : Claude Code CLI (already installed here). Uses your Claude plan.
    codex  : OpenAI Codex CLI. Uses your ChatGPT plan after `codex login`.
  You can use either, or "manual" (paste into claude.ai / chatgpt.com yourself).
.EXAMPLE
  .\setup\03-writers.ps1            # check both
  .\setup\03-writers.ps1 -InstallCodex
#>
[CmdletBinding()]
param([switch]$InstallCodex)
$ErrorActionPreference = 'Stop'

if (Get-Command claude -ErrorAction SilentlyContinue) {
    Write-Host "claude: $(claude --version)" -ForegroundColor Green
    $probe = 'Reply with the single word OK.' | claude -p --output-format text --tools '""' --no-session-persistence --strict-mcp-config 2>&1
    if ("$probe" -match '\bOK\b') { Write-Host 'claude: signed in and answering' -ForegroundColor Green }
    else {
        Write-Host "claude: not answering: $probe" -ForegroundColor Yellow
        Write-Host "  fix: claude auth login" -ForegroundColor Yellow
        Write-Host "  for long unattended renders: claude setup-token, then" -ForegroundColor Yellow
        Write-Host "       [Environment]::SetEnvironmentVariable('CLAUDE_CODE_OAUTH_TOKEN','<token>','User')" -ForegroundColor Yellow
    }
} else {
    Write-Host 'claude: not installed. See https://docs.claude.com/claude-code' -ForegroundColor Yellow
}

if ($InstallCodex -and -not (Get-Command codex -ErrorAction SilentlyContinue)) {
    npm install -g @openai/codex
    if ($LASTEXITCODE) { throw 'npm install @openai/codex failed' }
}
if (Get-Command codex -ErrorAction SilentlyContinue) {
    Write-Host "codex: $(codex --version)" -ForegroundColor Green
    Write-Host "codex: if not signed in yet, run 'codex login' and choose 'Sign in with ChatGPT'." -ForegroundColor Cyan
} else {
    Write-Host 'codex: not installed (optional). Re-run with -InstallCodex to add the ChatGPT option.' -ForegroundColor Gray
}
