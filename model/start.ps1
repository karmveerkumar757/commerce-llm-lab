param([int]$Port = 8012)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = (Get-Command python.exe).Source
if (-not (Test-Path 'runtime')) { New-Item -ItemType Directory -Path 'runtime' | Out-Null }
$env:OLLAMA_MODELS = "$PWD\runtime\models"
$env:OLLAMA_HOST = '127.0.0.1:11439'
$env:HF_HUB_OFFLINE = '1'
if (-not (Get-NetTCPConnection -LocalPort 11439 -State Listen -ErrorAction SilentlyContinue)) {
    $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
    $server = Start-Process -FilePath "$ollama" -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardError "$PWD\runtime\ollama.log"
    $server.Id | Set-Content 'runtime/ollama.pid'
    Start-Sleep 4
}
& "$python" -m uvicorn src.serving_api:app --host 127.0.0.1 --port $Port
