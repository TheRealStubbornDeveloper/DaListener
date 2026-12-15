$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    throw "Run setup.bat before building a release."
}

& ".venv\Scripts\python.exe" -m pip install -e ".[build,local-fallback]"
if ($LASTEXITCODE -ne 0) { throw "Build dependencies could not be installed." }
Push-Location "frontend"
& npm.cmd install
if ($LASTEXITCODE -ne 0) { throw "Frontend dependencies could not be installed." }
& npm.cmd run build
if ($LASTEXITCODE -ne 0) { throw "Dashboard frontend build failed." }
Pop-Location
& ".venv\Scripts\pyinstaller.exe" --noconfirm --clean "packaging\dalistener.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$Archive = Join-Path $Root "dist\DaListener-0.3.0-alpha.2-windows-x64.zip"
$Stage = Join-Path $Root "build\package-stage"
if (Test-Path $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
Copy-Item "dist\DaListener\*" -Destination $Stage -Recurse -Force
# PyInstaller's on-disk frontend may sit under _internal; the portable app
# looks next to DaListener.exe first, so ship that copy at the top level.
Copy-Item "dist\DaListener\_internal\frontend" -Destination $Stage -Recurse -Force
Copy-Item "dist\DaListener\_internal\frontend\dist\*" -Destination (Join-Path $Stage 'frontend') -Recurse -Force
Copy-Item "dist\DaListener\_internal\licenses" -Destination $Stage -Recurse -Force
if (Test-Path $Archive) { Remove-Item -LiteralPath $Archive -Force }
Compress-Archive -Path (Join-Path $Stage '*') -DestinationPath $Archive -CompressionLevel Optimal
Write-Host "Created $Archive"
