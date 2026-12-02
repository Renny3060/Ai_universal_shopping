@echo off
rem Arranca o Universal Shopping (interface + API) e abre o browser. Uso local.
rem Endereco: http://universalshopping.localhost  (ou ...:8502 se a porta 80 estiver ocupada)
rem Primeira vez: cria o ambiente e instala tudo sozinho. Para parar: parar.bat
setlocal
title Universal Shopping
cd /d "%~dp0"
set "NOME=universalshopping.localhost"
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=%~dp0"

if not exist "venv\Scripts\python.exe" (
  echo Primeira execucao: a preparar o ambiente. Acontece uma so vez e demora alguns minutos...
  where python >nul 2>nul
  if errorlevel 1 (
    echo Falta o Python 3.11 ou mais recente. Instala-o em https://www.python.org/downloads/ e volta a abrir este ficheiro.
    pause
    exit /b 1
  )
  python -m venv venv
  if errorlevel 1 ( echo Nao consegui criar o ambiente virtual. & pause & exit /b 1 )
  "venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 ( echo Falhou a instalacao das dependencias. Verifica a ligacao a internet. & pause & exit /b 1 )
  "venv\Scripts\python.exe" -m playwright install chromium
)

set "ESTADO=" & set "PORTA=" & set "API="
for /f "tokens=1,2,3 delims=:" %%a in ('powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\porta.ps1"') do (set "ESTADO=%%a" & set "PORTA=%%b" & set "API=%%c")
if not defined PORTA ( echo Nao consegui verificar as portas. & pause & exit /b 1 )

if "%PORTA%"=="80" ( set "URL=http://%NOME%" ) else ( set "URL=http://%NOME%:%PORTA%" )

if "%ESTADO%"=="ATIVO" (
  echo O Universal Shopping ja esta a correr. A abrir %URL%
  start "" "%URL%"
  exit /b 0
)

rem Ollama (LLM local): arranca-o se estiver instalado e ainda nao estiver a responder. Sem ele a pesquisa continua, so sem o LLM.
where ollama >nul 2>nul
if not errorlevel 1 (
  powershell -NoProfile -Command "try { Invoke-WebRequest 'http://127.0.0.1:11434/api/tags' -UseBasicParsing -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
  if errorlevel 1 start "Universal Shopping - Ollama" /min ollama serve
)

if not "%API%"=="1" start "Universal Shopping - API" /min "venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
start "Universal Shopping - Interface" /min "venv\Scripts\python.exe" -m streamlit run frontend\app.py --server.port %PORTA% --server.address 127.0.0.1 --server.headless true

echo A arrancar (pode demorar ate meio minuto)...
rem Espera ate a interface responder (maximo 90 s) e so depois abre o browser.
powershell -NoProfile -Command "$ok=$false; 1..45 | ForEach-Object { try { if ((Invoke-WebRequest 'http://127.0.0.1:%PORTA%/_stcore/health' -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { $ok=$true; break } } catch {}; Start-Sleep -Seconds 2 }; if ($ok) { exit 0 } else { exit 1 }"
if errorlevel 1 (
  echo A interface nao respondeu a tempo. Verifica as janelas minimizadas na barra de tarefas.
  pause
  exit /b 1
)
echo Pronto: %URL%
start "" "%URL%"
endlocal
