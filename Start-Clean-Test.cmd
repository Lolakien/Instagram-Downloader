@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    python -m venv .venv || goto failed
)
"%PY%" -c "import PySide6.QtWidgets, playwright.sync_api, httpx, PIL" >nul 2>&1
if errorlevel 1 (
    "%PY%" -m pip install -e ".[gui]" || goto failed
)
"%PY%" -c "from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); installed=Path(p.chromium.executable_path).is_file(); p.stop(); raise SystemExit(not installed)"
if errorlevel 1 (
    "%PY%" -m playwright install chromium || goto failed
)
"%PY%" -B -m instagram_downloader.gui --clean-test || goto failed
exit /b 0
:failed
echo Clean test could not start. Review the error above.
pause
exit /b 1
