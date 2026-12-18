@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv-build\Scripts\python.exe"
if not exist "%PY%" py -3.12 -m venv .venv-build
if errorlevel 1 exit /b 1
"%PY%" -m pip install -r requirements.txt "pyinstaller>=6.10,<7"
if errorlevel 1 exit /b 1
if exist dist\KickYT (
  echo dist\KickYT already exists. Move it first to preserve local data.
  exit /b 1
)
"%PY%" -m PyInstaller --clean --onedir --console --hide-console hide-early --name KickYT ^
 --add-data "panel.html;." --add-data "p2.html;." ^
 --collect-all streamlink --collect-all streamlink_cli --collect-all curl_cffi ^
 --collect-data googleapiclient --copy-metadata streamlink --hidden-import pystray._win32 ui.py
if errorlevel 1 exit /b 1
dist\KickYT\KickYT.exe --smoke-test
if errorlevel 1 exit /b 1
dist\KickYT\KickYT.exe --streamlink --version
if errorlevel 1 exit /b 1
echo Ready: dist\KickYT\KickYT.exe
