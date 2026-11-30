$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --name LaptopUsageTracker `
    --distpath dist_desktop `
    --workpath build\pyinstaller `
    --specpath build\pyinstaller `
    --add-data "$PSScriptRoot\browser_extension;browser_extension" `
    --collect-all psycopg `
    --hidden-import psycopg_binary.pq `
    desktop_app.py

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Copy-Item "$PSScriptRoot\.env.example" `
    "$PSScriptRoot\dist_desktop\LaptopUsageTracker\.env.example" `
    -Force
