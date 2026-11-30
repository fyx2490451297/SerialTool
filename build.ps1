$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

$running = Get-Process SerialTool -ErrorAction SilentlyContinue
if ($running) {
    Write-Error "SerialTool.exe is running. Close it first, then re-run."
}

& $python -m PyInstaller --noconfirm --clean SerialTool.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Done: $(Join-Path $PSScriptRoot 'dist\SerialTool.exe')"
