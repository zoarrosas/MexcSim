@echo off
rem Doble clic para iniciar MexcSim (o abrir el dashboard si ya está en ejecución).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0iniciar.ps1" %*
