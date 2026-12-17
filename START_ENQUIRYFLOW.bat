@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -c "import fastapi,uvicorn,pydantic,httpx" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -m app.launch
if errorlevel 1 (
  echo EnquiryFlow could not start. See the error above.
  pause
  exit /b 1
)
exit /b
:error
echo Setup failed. Ensure Python 3.12 is installed and internet is available for pip.
pause
exit /b 1
