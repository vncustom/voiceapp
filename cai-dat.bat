@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Cai dat Long Tieng (chi can chay 1 lan) ===
where python >nul 2>nul
if errorlevel 1 (
  echo Chua co Python. Hay cai Python 3.10 - 3.13 tai https://www.python.org/downloads/ ^(tich "Add python.exe to PATH"^) roi chay lai file nay.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Dang tao moi truong ao .venv ...
  python -m venv .venv
  if errorlevel 1 ( echo Tao .venv that bai. & pause & exit /b 1 )
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo Cai thu vien that bai, kiem tra mang roi chay lai. & pause & exit /b 1 )
rem Giong VieNeu: cai --no-deps de khong keo theo PyTorch, gradio... (app chi can ban chay CPU/ONNX)
".venv\Scripts\python.exe" -m pip install --no-deps "vieneu==3.8.3"
if errorlevel 1 ( echo Cai giong VieNeu that bai, app van chay voi cac giong Microsoft. )
echo.
echo Xong. Bay gio bam dup vao chay-app.bat de mo app.
pause
