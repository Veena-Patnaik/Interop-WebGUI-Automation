# Set up the suite on Windows.
#   powershell -ExecutionPolicy Bypass -File tools\bootstrap.ps1
#   powershell -ExecutionPolicy Bypass -File tools\bootstrap.ps1 -Offline
param([switch]$Offline)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
& $py -c "import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.8+ required" }

if (-not (Test-Path .venv)) { & $py -m venv .venv }
& .\.venv\Scripts\Activate.ps1

if ($Offline) {
  pip install --no-index --find-links=wheelhouse -r requirements.txt
} else {
  pip install -r requirements.txt
}

if (-not (Test-Path config\secrets.yaml)) {
  Copy-Item config\secrets.example.yaml config\secrets.yaml
}
Write-Host "Ready. Edit config\secrets.yaml, then:"
Write-Host "  python run_sanity.py preflight --lab vizag"
