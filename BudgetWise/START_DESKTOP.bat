@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.10 or newer and enable Add Python to PATH.
  pause
  exit /b 1
)
echo Checking BudgetWise desktop requirements...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Could not install requirements. Check your internet connection and Python installation.
  pause
  exit /b 1
)
echo Launching BudgetWise desktop window...
python desktop.py
if errorlevel 1 pause
