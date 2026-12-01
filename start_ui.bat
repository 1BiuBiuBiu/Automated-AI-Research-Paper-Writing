@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY=%~dp0.venv\Scripts\python.exe"
) else (
    where conda >nul 2>nul
    if %errorlevel%==0 (
        for /f "delims=" %%i in ('conda run -n paper_orchestra python -c "import sys; print(sys.executable)" 2^>nul') do (
            if exist "%%i" set "PY=%%i"
        )
    )
)

if "%PY%"=="" (
    for /f "delims=" %%i in ('where python 2^>nul') do (
        if "!PY!"=="" set "PY=%%i"
    )
)

if "%PY%"=="" (
    echo [ERROR] Python executable not found. Please install Python 3.11+ or create .venv.
    pause
    exit /b 1
)

echo Using Python: %PY%

"%PY%" -c "import streamlit" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Installing dependencies from requirements.txt...
    "%PY%" -m pip install -r "%~dp0requirements.txt"
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
)

echo Checking for existing Paper Orchestra UI on port 8501...
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%%'\" | Where-Object { $_.CommandLine -like '*frontend*app.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>nul
timeout /t 1 /nobreak >nul

echo Launching Paper Orchestra UI at http://localhost:8501 ...
"%PY%" -m streamlit run "%~dp0frontend\app.py" --server.port 8501
set "EXIT_CODE=%errorlevel%"
if %EXIT_CODE% neq 0 (
    echo [ERROR] Streamlit exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
