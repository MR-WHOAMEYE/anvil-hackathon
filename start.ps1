# start.ps1 — NEXUS Production Startup Script (Windows PowerShell)
# Usage: .\start.ps1

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  NEXUS - Autonomous Engineering Intelligence Platform" -ForegroundColor Cyan
Write-Host "  Production Startup" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Validate .env exists
if (-not (Test-Path ".env")) {
    Write-Host "[ERROR] .env file not found. Copy .env.example and fill in your keys." -ForegroundColor Red
    exit 1
}

# Check required keys
$envContent = Get-Content ".env" -Raw
$missingKeys = @()

if ($envContent -notmatch "LITELLM_API_KEY=\S") { $missingKeys += "LITELLM_API_KEY" }
if ($envContent -notmatch "LITELLM_BASE_URL=\S") { $missingKeys += "LITELLM_BASE_URL" }

if ($missingKeys.Count -gt 0) {
    Write-Host "[WARN] Missing required .env keys: $($missingKeys -join ', ')" -ForegroundColor Yellow
    Write-Host "       LLM calls will fail until these are set." -ForegroundColor Yellow
    Write-Host ""
}

# Create data directories
New-Item -ItemType Directory -Force -Path "nexus_data" | Out-Null

# Check Python
try {
    $pythonVersion = python --version 2>&1
    Write-Host "[OK] Python: $pythonVersion" -ForegroundColor Green
} catch {
    Write-Host "[ERROR] Python not found in PATH." -ForegroundColor Red
    exit 1
}

# Health check before start
Write-Host "[INFO] Starting NEXUS server on http://localhost:8000" -ForegroundColor Cyan
Write-Host "[INFO] Dashboard: http://localhost:8000/dashboard" -ForegroundColor Cyan
Write-Host "[INFO] API docs:  http://localhost:8000/docs" -ForegroundColor Cyan
Write-Host "[INFO] Health:    http://localhost:8000/health" -ForegroundColor Cyan
Write-Host ""
Write-Host "Press Ctrl+C to stop." -ForegroundColor DarkGray
Write-Host ""

python -m uvicorn nexus.main:app `
    --host 0.0.0.0 `
    --port 8000 `
    --reload `
    --reload-dir nexus `
    --log-level warning
