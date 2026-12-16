@echo off
cd /d "%~dp0"
set PY="C:\Users\MSI\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
if not exist %PY% set PY=python
%PY% housing_monitor.py --setup-telegram
pause
