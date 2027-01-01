param(
    [Parameter(Mandatory=$true)][string]$Directory,
    [switch]$All,
    [switch]$VerifyOnly
)
$ErrorActionPreference = 'Stop'
$ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
$variants = if ($All) { 'q4','q8','f16' } else { 'q4' }

function Confirm-ExportHash([string]$Path, [string]$Expected) {
    if ($Expected -notmatch '^[0-9a-f]{64}$' -or (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Expected) {
        throw "Checksum mismatch or missing digest for $Path"
    }
    Write-Output "Verified $Path"
}

Push-Location -LiteralPath $Directory
try {
    $selection = if (Test-Path -LiteralPath 'selection.json') {
        Get-Content -LiteralPath 'selection.json' -Raw | ConvertFrom-Json
    }
    $checksums = if ($All -and (Test-Path -LiteralPath 'checksums.json')) {
        Get-Content -LiteralPath 'checksums.json' -Raw | ConvertFrom-Json
    }
    foreach ($variant in $variants) {
        $weights = "commerce-$variant.gguf"
        $config = "Modelfile.$variant"
        foreach ($file in $weights,$config) {
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file" }
        }
        if ($variant -eq 'q4' -and $null -ne $selection) {
            Confirm-ExportHash $weights $selection.sha256
        } elseif ($variant -ne 'q4' -and $null -ne $checksums) {
            Confirm-ExportHash $weights $checksums.$weights
            Confirm-ExportHash $config $checksums.$config
        } elseif ($VerifyOnly) {
            throw "No checksum manifest for $variant"
        } else {
            Write-Warning "No checksum manifest for $variant. Only import trusted local exports."
        }
    }
    if ($VerifyOnly) { return }

    $previousHost = $env:OLLAMA_HOST
    try {
        $env:OLLAMA_HOST = '127.0.0.1:11439'
        foreach ($variant in $variants) {
            $config = "Modelfile.$variant"
            $temporary = $null
            try {
                if ($variant -eq 'f16') {
                    # Keep the Drive file byte-identical while opting into mapped weights on Windows.
                    $text = Get-Content -Raw -LiteralPath $config
                    if ($text -notmatch '(?im)^\s*PARAMETER\s+use_mmap\s+') {
                        $config = Join-Path $PWD ("Modelfile.f16." + [guid]::NewGuid().ToString('N'))
                        [IO.File]::WriteAllText($config, $text.TrimEnd() + [Environment]::NewLine + 'PARAMETER use_mmap true' + [Environment]::NewLine)
                        $temporary = $config
                    }
                }
                & $ollama create "commerce-$variant" -f $config
                if ($LASTEXITCODE -ne 0) { throw "Could not import $variant" }
            } finally {
                if ($temporary) { Remove-Item -LiteralPath $temporary }
            }
        }
        & $ollama list
    } finally {
        $env:OLLAMA_HOST = $previousHost
    }
} finally {
    Pop-Location
}
