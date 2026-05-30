$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$MainScript = Join-Path $Root "main.py"

Set-Location $Root

if (-not (Test-Path $VenvPython)) {
    throw "Local virtual environment was not found. Run run_windows.ps1 once before using start_windows.ps1."
}

& $VenvPython $MainScript
