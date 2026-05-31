$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $Root ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$Requirements = Join-Path $Root "requirements.txt"
$EnvFile = Join-Path $Root ".env"
$EnvExample = Join-Path $Root ".env.example"
$CheckScript = Join-Path $Root "scripts\check_environment.py"
$MainScript = Join-Path $Root "main.py"
$PythonCheck = Join-Path $env:TEMP ("voice_calendar_python_check_" + [guid]::NewGuid().ToString("N") + ".py")
$DefaultPipIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"
$PipIndexUrl = $env:PIP_INDEX_URL
if ([string]::IsNullOrWhiteSpace($PipIndexUrl)) {
    $PipIndexUrl = $DefaultPipIndexUrl
}
$PipInstallArgs = @("--index-url", $PipIndexUrl)

Set-Location $Root

@"
import sys
if (3, 10) <= sys.version_info[:2] <= (3, 12):
    print(sys.version.split()[0])
    raise SystemExit(0)
raise SystemExit(1)
"@ | Set-Content -LiteralPath $PythonCheck -Encoding ASCII

$SelectedPythonExe = $null
$SelectedPythonArgs = @()
$PythonVersion = $null
$PythonCandidates = @(
    @{ Exe = "py"; Args = @("-3.12") },
    @{ Exe = "py"; Args = @("-3.11") },
    @{ Exe = "py"; Args = @("-3.10") },
    @{ Exe = "python"; Args = @() }
)

try {
    foreach ($candidate in $PythonCandidates) {
        $candidateExe = [string]$candidate.Exe
        $candidateArgs = @($candidate.Args)

        if (-not (Get-Command $candidateExe -ErrorAction SilentlyContinue)) {
            continue
        }

        $previousPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $versionOutput = & $candidateExe @candidateArgs $PythonCheck 2>$null
            $exitCode = $LASTEXITCODE
        } catch {
            $versionOutput = $null
            $exitCode = 1
        } finally {
            $ErrorActionPreference = $previousPreference
        }

        if ($exitCode -eq 0) {
            $SelectedPythonExe = $candidateExe
            $SelectedPythonArgs = $candidateArgs
            $PythonVersion = ($versionOutput | Select-Object -First 1)
            break
        }
    }
} finally {
    Remove-Item -LiteralPath $PythonCheck -ErrorAction SilentlyContinue
}

if (-not $SelectedPythonExe) {
    throw "Unsupported Python version. Install Python 3.10-3.12, then rerun this script."
}

Write-Host "Using Python $PythonVersion"

if (Test-Path $VenvPython) {
    & $VenvPython --version > $null 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Existing .venv cannot run on this machine. Recreating it..."
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
    }
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating local virtual environment: $VenvDir"
    & $SelectedPythonExe @SelectedPythonArgs -m venv $VenvDir
}

if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host ".env was created. Fill DASHSCOPE_API_KEY before using voice features."
}

Write-Host "Using Python package index: $PipIndexUrl"

Write-Host "Updating packaging tools..."
& $VenvPython -m pip install @PipInstallArgs --upgrade pip setuptools wheel

Write-Host "Installing/checking dependencies..."
& $VenvPython -m pip install @PipInstallArgs --no-build-isolation -r $Requirements

Write-Host "Checking runtime environment..."
& $VenvPython $CheckScript

Write-Host "Setup complete. Next time, use: powershell -ExecutionPolicy Bypass -File .\start_windows.ps1"
Write-Host "Starting Voice Calendar Tool..."
& $VenvPython $MainScript
