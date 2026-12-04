@echo off
chcp 65001 >nul
cd /d "%~dp0long-tieng"
if not exist "..\.venv\Scripts\python.exe" (
  echo Chua cai dat. Hay chay cai-dat.bat truoc.
  pause
  exit /b 1
)
set PYTHONUTF8=1
"..\.venv\Scripts\python.exe" app.py
echo.
echo App da dung.
pause
