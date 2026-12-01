$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$py = $null
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPy) {
    $py = $venvPy
} elseif (Get-Command conda -ErrorAction SilentlyContinue) {
    try {
        $condaPy = (& conda run -n paper_orchestra python -c "import sys; print(sys.executable)" 2>$null | Select-Object -Last 1).Trim()
        if ($condaPy -and (Test-Path $condaPy)) {
            $py = $condaPy
        }
    } catch {}
}

if (-not $py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}

if (-not $py) {
    Write-Error "Python executable not found. Please install Python 3.11+ or create .venv."
    exit 1
}

Write-Host "Using Python: $py"

& $py -c "import streamlit" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing dependencies from requirements.txt..."
    & $py -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to install dependencies."
        exit $LASTEXITCODE
    }
}

Write-Host "Checking for existing Paper Orchestra UI on port 8501..."
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" | Where-Object { $_.CommandLine -like '*frontend*app.py*' } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 1

Write-Host "Launching Paper Orchestra UI at http://localhost:8501 ..."
& $py -m streamlit run (Join-Path $PSScriptRoot "frontend\app.py") --server.port 8501
exit $LASTEXITCODE
