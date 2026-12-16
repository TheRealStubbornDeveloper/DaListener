param([switch]$WorkerOnly, [switch]$ShellOnly, [string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$Out = if ($OutputDirectory) { $OutputDirectory } else { Join-Path $PSScriptRoot 'dist\DaListenerNative' }
New-Item -ItemType Directory -Path $Out -Force | Out-Null
if (-not $WorkerOnly) {
    cargo build --locked --release --manifest-path native/Cargo.toml
    if ($LASTEXITCODE) { throw 'Native shell build failed.' }
    Copy-Item -LiteralPath native\target\release\dalistener-native.exe -Destination "$Out\DaListener.exe" -Force
}
if (-not $ShellOnly) {
    & .\.venv\Scripts\python.exe scripts\prepare-rag.py
    if ($LASTEXITCODE) { throw 'RAG bundle preparation failed.' }
    .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath $Out --workpath build\native-py packaging\native.spec
    if ($LASTEXITCODE) { throw 'Native worker build failed.' }
}
Copy-Item -LiteralPath THIRD_PARTY_NOTICES.md -Destination $Out -Force
$CargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME '.cargo' }
$Slint = Get-ChildItem -Path "$CargoHome\registry\src\*\slint-1.19.1\LICENSES\LicenseRef-Slint-Royalty-free-2.0.md" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Slint) { Copy-Item -LiteralPath $Slint.FullName -Destination $Out -Force }
Write-Host "Native folder: $Out"
