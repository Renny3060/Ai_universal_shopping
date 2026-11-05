@echo off
rem Cria o atalho "Universal Shopping" (com o logotipo) nesta pasta e no Ambiente de trabalho.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\criar_atalho.ps1"
pause
