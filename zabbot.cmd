@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" scripts\menu.py
) else (
    uv run python scripts\menu.py
)
if errorlevel 1 pause
