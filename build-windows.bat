@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv-build\Scripts\python.exe"
if exist dist\KickYT (
  echo dist\KickYT already exists. Move it first to preserve local data.
  exit /b 1
)
if exist dist\KickYT-windows-x64.zip exit /b 1
if exist dist\KickYT-windows-x64.zip.sha256 exit /b 1
if not exist "%PY%" (
  if defined pythonLocation (
    "%pythonLocation%\python.exe" -m venv .venv-build
  ) else (
    py -3.12 -m venv .venv-build
  )
)
if errorlevel 1 exit /b 1
"%PY%" windows_smoke.py prerequisites
if errorlevel 1 exit /b 1
"%PY%" -m pip install -r requirements.txt "pyinstaller>=6.10,<7" "sigstore==4.6.0"
if errorlevel 1 exit /b 1
"%PY%" -m pip check
if errorlevel 1 exit /b 1
"%PY%" -m PyInstaller --clean --onedir --console --hide-console hide-early --name KickYT ^
 --exclude-module tkinter --exclude-module _tkinter --add-data "playlist_picker.html;." ^
 --runtime-hook windows_media_hook.py --add-data "task_tools.html;." ^
 --add-data "panel.html;." --add-data "p2.html;." --add-data "overlay.html;." ^
 --collect-all streamlink --collect-all streamlink_cli --collect-all curl_cffi ^
 --hidden-import sigstore._store --collect-submodules sigstore_models ^
 --collect-data googleapiclient --copy-metadata streamlink --hidden-import pystray._win32 ^
 --hidden-import PIL.JpegImagePlugin --hidden-import PIL.PngImagePlugin ui.py
if errorlevel 1 exit /b 1
if not exist build\helper mkdir build\helper
"%PY%" -m PyInstaller --clean --onefile --console --specpath build\helper --name KickYT-Recovery ^
 --exclude-module kickyt --exclude-module automation --exclude-module ui "%CD%\program_recovery.py"
if errorlevel 1 exit /b 1
move /y dist\KickYT-Recovery.exe dist\KickYT\_internal\KickYT-Recovery.exe
if errorlevel 1 exit /b 1
"%PY%" windows_media.py
if errorlevel 1 exit /b 1
if "%~1"=="--defer-package" exit /b 0
"%PY%" windows_smoke.py package
if errorlevel 1 exit /b 1
echo Ready: dist\KickYT-windows-x64.zip
