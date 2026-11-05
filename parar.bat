@echo off
rem Para a interface (portas 80 ou 8502) e a API (porta 8000) deste projeto. Nao toca em mais nada
rem (por exemplo, outras apps Streamlit noutras portas). Os processos sao identificados pela linha de comandos.
powershell -NoProfile -Command "$n = 0; Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -and ($_.CommandLine -match 'streamlit run frontend.*--server\.port (80|8502)\b' -or $_.CommandLine -match 'uvicorn backend\.main:app.*--port 8000') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $n++ }; Write-Host ('Processos parados: ' + $n)"
echo Concluido.
