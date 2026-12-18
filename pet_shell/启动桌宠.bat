@echo off
chcp 65001 >nul
cd /d "%~dp0"
python pet_app.py
if errorlevel 1 pause
