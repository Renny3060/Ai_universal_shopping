# Auxiliar do iniciar.bat: diz se o Universal Shopping já está a correr e que porta usar.
# Saída (uma linha):  ESTADO:PORTA:API   com ESTADO = ATIVO (já a correr) ou LIVRE (pode arrancar), e API = 1 se a API já responde.
function Responde($url) { try { return (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { return $false } }
function PortaLivre($p) { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', $p); $c.Close(); return $false } catch { return $true } }

$api = if (Responde 'http://127.0.0.1:8000/health') { 1 } else { 0 }
foreach ($p in 80, 8502) {
    if (Responde "http://127.0.0.1:$p/_stcore/health") { Write-Output "ATIVO:${p}:$api"; exit 0 }
}
# Porta 80 dá o endereço mais limpo (sem ":porta"); se estiver ocupada por outro programa, usa-se a 8502.
$porta = if (PortaLivre 80) { 80 } else { 8502 }
Write-Output "LIVRE:${porta}:$api"
