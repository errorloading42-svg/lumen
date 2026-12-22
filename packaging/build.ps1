# Builds dist\Lumen.exe with PyInstaller.
# Usage: powershell -ExecutionPolicy Bypass -File packaging\build.ps1

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host 'Python was not found on PATH. Install Python 3.12 and try again.'
    exit 1
}

# find_spec avoids a traceback on stderr, which PowerShell 5.1 can turn into a terminating error.
python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PyInstaller') else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host 'PyInstaller is not installed. Install it with:'
    Write-Host '    python -m pip install pyinstaller'
    exit 1
}

if (-not (Test-Path (Join-Path $root 'assets\lumen.ico'))) {
    Write-Host 'assets\lumen.ico is missing. Create it with:'
    Write-Host '    python tools\make_icon.py'
    exit 1
}

Push-Location $root
try {
    # PyInstaller logs to stderr, so success is judged by the exit code alone.
    $ErrorActionPreference = 'Continue'
    python -m PyInstaller --noconfirm --clean --distpath build/app packaging/lumen.spec
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        python packaging/make_launcher.py
        $code = $LASTEXITCODE
    }
}
finally {
    Pop-Location
}

if ($code -ne 0) {
    Write-Host "The build failed with exit code $code."
    exit $code
}

$exe = Join-Path $root 'dist\Lumen.exe'
if (-not (Test-Path $exe)) {
    Write-Host "Build finished but $exe was not found."
    exit 1
}
Write-Host "Built: $exe"
