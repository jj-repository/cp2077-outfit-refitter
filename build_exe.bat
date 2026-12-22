@echo off
rem Builds the one-folder Windows version in dist\OutfitRefitter\ (players then need no Python).
rem numpy / scipy pinned to the versions the selftest runs with (newer ones changed float results in the last digit).
rem Run from this folder with Python 3.11+ installed. Uses a local .venv so nothing else is changed.
if not exist .venv python -m venv .venv
.venv\Scripts\python -m pip install numpy==2.4.4 scipy==1.17.1 pyyaml pyinstaller || exit /b 1
.venv\Scripts\python -m PyInstaller --noconfirm --clean --onedir --windowed --name OutfitRefitter --version-file version_info.txt ^
  --add-data "bodies.json;." --add-data "lang;lang" --add-data "README.md;." --add-data "LICENSE;." --add-data "THIRD_PARTY_LICENSES.txt;." outfit_refitter.py || exit /b 1
echo.
echo Done: dist\OutfitRefitter\OutfitRefitter.exe
