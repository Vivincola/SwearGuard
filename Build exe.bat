@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv 2>nul || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller -q
".venv\Scripts\pyinstaller.exe" --noconfirm --onedir --windowed --name SwearGuard --icon assets\icon.ico --collect-all vosk --hidden-import pystray._win32 swearguard.pyw
echo.
echo Done! The app is in dist\SwearGuard\ - run SwearGuard.exe.
echo (Models download on first launch. The GitHub release zip has them built in.)
pause
