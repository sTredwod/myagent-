$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama) {
    Write-Host 'Ollama is not installed. Open the official Windows download page:' -ForegroundColor Yellow
    Write-Host 'https://ollama.com/download/windows' -ForegroundColor Cyan
    Start-Process 'https://ollama.com/download/windows'
    throw 'Install Ollama, restart PowerShell, then run .\setup_ai.ps1 again.'
}

Write-Host 'Downloading/checking the Qwen3 8B chat model (~5.2 GB if not present)…' -ForegroundColor Cyan
ollama pull qwen3:8b
if ($LASTEXITCODE -ne 0) { throw 'Qwen3 model download failed. Check Ollama and your internet connection.' }

Write-Host ''
Write-Host 'Downloading/checking the Nomic embedding model for local RAG (~274 MB if not present)…' -ForegroundColor Cyan
ollama pull nomic-embed-text
if ($LASTEXITCODE -ne 0) { throw 'Embedding model download failed. Check Ollama and your internet connection.' }

Write-Host ''
Write-Host 'AI setup complete. Qwen3 is ready for chat and nomic-embed-text is ready for the local knowledge base.' -ForegroundColor Green
