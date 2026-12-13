# Final verification run: full pytest suite, 500-case evaluation, red-team report, demo check.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\run_final_checks.ps1 <log dir>
param([string]$LogDir = "evaluation\reports\final_run")
New-Item -ItemType Directory -Force $LogDir | Out-Null
$py = ".venv\Scripts\python.exe"
"started $(Get-Date -Format o)" | Out-File "$LogDir\status.txt"
& $py -m pytest -q -p no:cacheprovider -rs *> "$LogDir\pytest.txt"
"pytest exit $LASTEXITCODE $(Get-Date -Format o)" | Out-File -Append "$LogDir\status.txt"
$env:BENCHMARK_MODE = "1"
& $py -m evaluation.evaluation *> "$LogDir\evaluation.txt"
"evaluation exit $LASTEXITCODE $(Get-Date -Format o)" | Out-File -Append "$LogDir\status.txt"
Remove-Item Env:BENCHMARK_MODE
& $py -m evaluation.redteam *> "$LogDir\redteam.txt"
"redteam exit $LASTEXITCODE $(Get-Date -Format o)" | Out-File -Append "$LogDir\status.txt"
& $py scripts\verify_demo.py *> "$LogDir\verify_demo.txt"
"verify_demo exit $LASTEXITCODE $(Get-Date -Format o)" | Out-File -Append "$LogDir\status.txt"
"done" | Out-File -Append "$LogDir\status.txt"
