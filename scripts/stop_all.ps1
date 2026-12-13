# Stops the backend (:8000), the frontend (:8501) and Neo4j (:7687) started by start_all.ps1.
# MySQL (Windows service) and Ollama are left running; add -All to stop Ollama too.
# Usage:  powershell -ExecutionPolicy Bypass -File .\scripts\stop_all.ps1 [-All]
param([switch]$All)
$ports = @(8000, 8501, 7687)
foreach ($port in $ports) {
    $pids = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($p in $pids) { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue }
    Write-Host ("Port {0}: {1}" -f $port, $(if ($pids) { "stopped" } else { "was not running" }))
}
if ($All) { Get-Process ollama* -ErrorAction SilentlyContinue | Stop-Process -Force; Write-Host "Ollama: stopped" }
Write-Host "MySQL service left running (stop it with an Administrator terminal: Stop-Service MYSQL80)."
