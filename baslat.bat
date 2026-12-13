@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" python -m venv .venv
if errorlevel 1 goto hata
"%PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto hata
"%PY%" ui.py
if errorlevel 1 goto hata
exit /b 0
:hata
echo Baslatma basarisiz. Yukaridaki hatayi kontrol edin.
pause
exit /b 1
