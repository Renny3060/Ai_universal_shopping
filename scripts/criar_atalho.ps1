# Cria o atalho "Universal Shopping.lnk" com o logotipo, a apontar para iniciar.bat (um .bat não pode ter ícone próprio; o atalho pode).
$raiz = Split-Path -Parent $PSScriptRoot
$icone = Join-Path $raiz 'frontend\static\brand\universal-shopping.ico'
if (-not (Test-Path $icone)) { Write-Host 'Falta o icone. Corre: python -m scripts.make_logo'; exit 1 }

$destinos = @($raiz, [Environment]::GetFolderPath('Desktop'))
$shell = New-Object -ComObject WScript.Shell
foreach ($pasta in $destinos) {
    $lnk = $shell.CreateShortcut((Join-Path $pasta 'Universal Shopping.lnk'))
    $lnk.TargetPath = Join-Path $raiz 'iniciar.bat'
    $lnk.WorkingDirectory = $raiz
    $lnk.IconLocation = "$icone,0"
    $lnk.Description = 'Universal Shopping: compara precos com portes e garantia'
    $lnk.Save()
    Write-Host ('Atalho criado: ' + (Join-Path $pasta 'Universal Shopping.lnk'))
}
