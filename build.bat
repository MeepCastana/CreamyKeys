@echo off
REM Builds dist\CreamyKeys\CreamyKeys.exe
REM --onedir (not --onefile): onefile unpacks itself to a temp folder on
REM every launch, which was the 3-5 second startup delay.
REM --exclude-module pkg_resources: pygame imports it optionally; bundling it
REM breaks startup with some setuptools versions ("jaraco package is required").
pip install -r requirements.txt pyinstaller || exit /b 1
pyinstaller --noconfirm --clean --name CreamyKeys --onedir --windowed ^
  --exclude-module pkg_resources --hidden-import pystray._win32 ^
  --icon ico.ico --add-data "ico.ico;." --add-data "sounds;sounds" ^
  keyboard_sounds.py
