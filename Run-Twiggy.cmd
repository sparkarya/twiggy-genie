@echo off
setlocal
cd /d "%~dp0"
set "TWIGGY_DB=%~dp0var\review-8012.db"
set "ENABLE_EVAL_TOKEN=true"
set "EVAL_TOKEN_KEY="
py -3.12 start.py --port 8012
if errorlevel 1 pause
