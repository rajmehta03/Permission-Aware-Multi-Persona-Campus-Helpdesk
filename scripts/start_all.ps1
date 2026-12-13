# Starts the whole SRM KTR Campus Assistant on this laptop:
#   MySQL (service check), Neo4j "CampusHelpdesk", Ollama (qwen2.5:3b + embeddinggemma),
#   database migrations, FastAPI backend on :8000 and Streamlit frontend on :8501.
# Usage (from the project folder, in a VS Code PowerShell terminal):
#   powershell -ExecutionPolicy Bypass -File .\scripts\start_all.ps1
# Logs: .\logs\backend.log, .\logs\frontend.log, .\logs\neo4j.log
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force $Logs | Out-Null
$Neo4jHome = "$env:USERPROFILE\.Neo4jDesktop2\Data\dbmss\dbms-2555a7e0-1506-49bc-a0c8-efee590aa087"

function Test-Port($port) { [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }
function Wait-Port($port, $seconds) {
    for ($i = 0; $i -lt $seconds; $i += 2) { if (Test-Port $port) { return $true }; Start-Sleep 2 }
    return (Test-Port $port)
}
function Say($ok, $msg) { if ($ok) { Write-Host "[ OK ] $msg" -ForegroundColor Green } else { Write-Host "[FAIL] $msg" -ForegroundColor Red } }

Write-Host "`n=== SRM KTR Campus Assistant: starting ===`n" -ForegroundColor Cyan

# 1. MySQL (Windows service; starting it needs an Administrator terminal)
$svc = Get-Service MYSQL80 -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -ne "Running") {
    try { Start-Service MYSQL80 -ErrorAction Stop } catch {
        Write-Host "       MySQL is stopped and this terminal is not Administrator." -ForegroundColor Yellow
        Write-Host "       Run in an Administrator PowerShell:  Start-Service MYSQL80   then run this script again." -ForegroundColor Yellow
    }
}
Say (Wait-Port 3306 20) "MySQL on port 3306"

# 2. Neo4j
if (-not (Test-Port 7687)) {
    if (Test-Path "$Neo4jHome\bin\neo4j.bat") {
        $env:NEO4J_HOME = $Neo4jHome
        Start-Process -FilePath "$Neo4jHome\bin\neo4j.bat" -ArgumentList "console" -WorkingDirectory $Neo4jHome `
            -WindowStyle Hidden -RedirectStandardOutput "$Logs\neo4j.log" -RedirectStandardError "$Logs\neo4j.err.log"
    } else { Write-Host "       Neo4j DBMS folder not found; start 'CampusHelpdesk' in Neo4j Desktop." -ForegroundColor Yellow }
}
Say (Wait-Port 7687 90) "Neo4j on port 7687"

# 3. Ollama
if (-not (Test-Port 11434)) {
    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollama) { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
    Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden
}
$ollamaUp = Wait-Port 11434 40
$models = if ($ollamaUp) { (& ollama list) -join " " } else { "" }
Say ($ollamaUp -and $models -match "qwen2.5:3b" -and $models -match "embeddinggemma") "Ollama on port 11434 with qwen2.5:3b and embeddinggemma"

# 4. Backend + frontend (stop old copies first so the latest code runs)
foreach ($port in 8000, 8501) {
    Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
}
Start-Sleep 2
Push-Location $Root
& $Py -m backend.database.migrations 2>&1 | Select-String -NotMatch "INFO" | ForEach-Object { "       $($_.Line)" }
Start-Process -FilePath $Py -ArgumentList "-m","uvicorn","backend.main:app","--host","127.0.0.1","--port","8000" `
    -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput "$Logs\backend.out.log" -RedirectStandardError "$Logs\backend.log"
Start-Process -FilePath $Py -ArgumentList "-m","streamlit","run","frontend\app.py","--server.port","8501","--server.headless","true" `
    -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput "$Logs\frontend.log" -RedirectStandardError "$Logs\frontend.err.log"
Pop-Location
Say (Wait-Port 8000 60) "Backend (FastAPI) on http://127.0.0.1:8000"
Say (Wait-Port 8501 60) "Frontend (Streamlit) on http://localhost:8501"

# 5. Health summary from the running backend
try {
    $h = (Invoke-RestMethod http://127.0.0.1:8000/api/health -TimeoutSec 20).data
    Say ($h.relational_db.status -eq "healthy") "Backend sees MySQL ($($h.relational_db.status))"
    Say ($h.graph_db.status -eq "healthy") "Backend sees Neo4j ($($h.graph_db.status))"
    Say ($h.local_llm_runtime.status -eq "healthy") "Backend sees Ollama ($($h.local_llm_runtime.status))"
    Say ($h.vector_store.status -eq "ready") "ChromaDB vector store ($($h.vector_store.status))"
} catch { Say $false "Backend health check (see logs\backend.log)" }

Write-Host "`nOpen http://localhost:8501   (the first answer may take ~20 s while the model warms up)" -ForegroundColor Cyan
Write-Host "Stop everything:  powershell -ExecutionPolicy Bypass -File .\scripts\stop_all.ps1`n" -ForegroundColor Cyan
