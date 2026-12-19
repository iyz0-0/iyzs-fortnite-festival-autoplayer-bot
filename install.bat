@echo off
title iyz setup
cd /d "%~dp0"
echo Installing the Python packages iyz uses...
python -m pip install -r requirements.txt
echo.
echo Finished. If anything above is red, sort that out and run install.bat again.
echo Your settings are in settings.json
pause
