@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=%~dp0.conda\python.exe"
if not exist "%PYTHON%" (
    echo Project Python environment is missing. Run:
    echo conda create --prefix ".conda" python=3.10 pip -y
    goto failed
)
set "PATH=%~dp0.conda;%~dp0.conda\Library\bin;%~dp0.conda\Scripts;%PATH%"
"%PYTHON%" -c "import flask" >nul 2>&1
if errorlevel 1 (
    "%PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
if not defined AI4M_SIMULATION set "AI4M_SIMULATION=1"
echo AI4PM: http://127.0.0.1:8765
if "%AI4M_SIMULATION%"=="1" echo Automatic 30-minute classroom simulation.
"%PYTHON%" app.py
:failed
pause
