@echo off
REM ======================================================================
REM  Build OwnerIT Telegram Broadcast for Windows
REM  Needs: Python 3.12 or 3.13 (64-bit) from python.org, "Add to PATH" ticked.
REM  Optional: Inno Setup 6 for a one-click installer.
REM  Output:
REM    dist\TelegramBroadcast\TelegramBroadcast.exe          (portable folder)
REM    installer-output\TelegramBroadcast-Setup-1.1.0.exe     (if Inno Setup found)
REM ======================================================================
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)

echo [1/5] Creating virtual environment...
if not exist venv-win (%PY% -m venv venv-win || goto :fail)
call venv-win\Scripts\activate.bat || goto :fail

echo [2/5] Installing dependencies...
python -m pip install --upgrade pip || goto :fail
python -m pip install -r requirements-dev.txt || goto :fail

echo [3/5] Running tests...
set QT_QPA_PLATFORM=offscreen
python -m pytest -q || goto :fail
set QT_QPA_PLATFORM=

echo [4/5] Building the app with PyInstaller...
pyinstaller --noconfirm --clean packaging\TelegramBroadcast.spec || goto :fail
start "" /wait dist\TelegramBroadcast\TelegramBroadcast.exe --demo --smoke-test
if errorlevel 1 (echo Smoke test of the built exe FAILED & goto :fail)
start "" /wait dist\TelegramBroadcast\TelegramBroadcast.exe --self-check
if errorlevel 1 (echo Self-check FAILED - see %%APPDATA%%\OwnerIT Telegram Broadcast\self-check.txt & goto :fail)

echo [5/5] Building installer (optional)...
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
  %ISCC% packaging\installer.iss || goto :fail
  echo Installer: installer-output\TelegramBroadcast-Setup-1.1.0.exe
) else (
  echo Inno Setup not found - skipping installer. The app is in dist\TelegramBroadcast\
)

echo.
echo BUILD OK
endlocal
exit /b 0

:fail
echo.
echo BUILD FAILED - see messages above.
endlocal
exit /b 1
