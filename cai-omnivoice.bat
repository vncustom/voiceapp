@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Cai OmniVoice clone (tuy chon, chi can chay 1 lan) ===
echo OmniVoice can PyTorch nen duoc cai vao moi truong rieng .venv-omnivoice, khong anh huong app chinh.
echo Tai khoang 1 GB thu vien. Lan doc dau tien app tai them khoang 3 GB mo hinh.
echo Luu y: mo hinh OmniVoice chi duoc dung phi thuong mai (giay phep CC-BY-NC).
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo Chua co Python. Hay chay cai-dat.bat truoc.
  pause
  exit /b 1
)
if not exist ".venv-omnivoice\Scripts\python.exe" (
  echo Dang tao moi truong ao .venv-omnivoice ...
  python -m venv .venv-omnivoice
  if errorlevel 1 ( echo Tao .venv-omnivoice that bai. & pause & exit /b 1 )
)
".venv-omnivoice\Scripts\python.exe" -m pip install --upgrade pip
rem Ban PyTorch chi chay CPU, nhe hon nhieu so voi ban co CUDA
".venv-omnivoice\Scripts\python.exe" -m pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 ( echo Cai PyTorch that bai, kiem tra mang roi chay lai. & pause & exit /b 1 )
".venv-omnivoice\Scripts\python.exe" -m pip install omnivoice soundfile
if errorlevel 1 ( echo Cai OmniVoice that bai, kiem tra mang roi chay lai. & pause & exit /b 1 )
echo.
echo Xong. Tat app (neu dang mo) roi bam dup chay-app.bat de mo lai, vao muc "OmniVoice clone" o thanh ben.
pause
