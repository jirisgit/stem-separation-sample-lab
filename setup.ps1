# Creates the Python environment and downloads the model (1.37 GB). Safe to run again.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { throw 'ffmpeg is missing. Install it with: winget install Gyan.FFmpeg' }
if (-not (Test-Path .venv)) { py -3.13 -m venv .venv; if ($LASTEXITCODE) { throw 'Python 3.13 is needed.' } }
# torch must come from PyPI: Windows Application Control blocks the pytorch.org CPU build here.
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE) { throw 'Installing the packages failed.' }

$model = 'models\mvsep_mega_53.ckpt'
$sha = 'c62820893bbf86d4e734f966bd142d9157cfc8bb8e79e9d8f9ea553f3ff3519f'
if (-not (Test-Path $model)) {
    New-Item -ItemType Directory -Force models | Out-Null
    curl.exe -L --fail --retry 5 -C - -o "$model.part" 'https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.21/mvsep_mega_model_bs_roformer_53_stems_v1.ckpt'
    if ($LASTEXITCODE) { throw 'The model download failed. Run setup again to continue it.' }
    if ((Get-FileHash "$model.part" -Algorithm SHA256).Hash -ne $sha) { Remove-Item "$model.part"; throw 'The downloaded model is damaged. Run setup again.' }
    Move-Item "$model.part" $model
}
Write-Host 'Ready. Start "Sample Lab.cmd" or "Stem Splitter.cmd".'
