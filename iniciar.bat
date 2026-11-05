@echo off
rem Arranca o Universal Shopping (interface + API) e abre o browser. Uso local.
rem Interface: http://localhost:8502   API: http://localhost:8000/docs
rem (porta 8502 em vez da 8501 habitual, para nao chocar com outras apps Streamlit)
setlocal
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
  echo Falta o ambiente virtual. Cria-o uma vez com:
  echo   python -m venv venv
  echo   venv\Scripts\pip install -r requirements.txt
  echo   venv\Scripts\python -m playwright install chromium
  pause
  exit /b 1
)

set PYTHONIOENCODING=utf-8
set PYTHONPATH=%~dp0

start "Universal Shopping - API" /min "venv\Scripts\python.exe" -m uvicorn backend.main:app --port 8000
start "Universal Shopping - Interface" /min "venv\Scripts\python.exe" -m streamlit run frontend\app.py --server.port 8502 --server.address 127.0.0.1 --server.headless true

echo A arrancar (pode demorar ate meio minuto)...
rem Espera ate a interface responder (maximo 90 s) e so depois abre o browser.
powershell -NoProfile -Command "$ok=$false; 1..45 | ForEach-Object { try { if ((Invoke-WebRequest 'http://localhost:8502/_stcore/health' -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { $ok=$true; break } } catch {}; Start-Sleep -Seconds 2 }; if ($ok) { Start-Process 'http://localhost:8502'; Write-Host 'Pronto: http://localhost:8502' } else { Write-Host 'A interface nao respondeu a tempo. Verifica as janelas minimizadas.' }"
echo.
echo Para parar tudo, executa parar.bat.
endlocal
