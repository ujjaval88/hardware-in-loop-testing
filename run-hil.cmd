@echo off
setlocal
cd /d "%~dp0" || exit /b 2
python run_all.py --hil %*
exit /b %errorlevel%
