$ErrorActionPreference = 'Stop'
$sourceDir = $PSScriptRoot
$projectDir = Split-Path -Parent $sourceDir
$outputDir = Join-Path $projectDir '03_應用程式'
$buildDir = Join-Path $projectDir '05_打包設定\build'
$specDir = Join-Path $projectDir '05_打包設定'
$envDir = Join-Path $projectDir '05_打包設定\env'
$envPython = Join-Path $envDir 'Scripts\python.exe'

if (-not (Test-Path -LiteralPath $envPython)) {
    & python -m venv $envDir
    if ($LASTEXITCODE -ne 0) { throw '建立打包環境失敗。請先安裝 Python 3.10 或更新版本。' }
}
$hasPyInstaller = & $envPython -c 'import PyInstaller' 2>$null
if ($LASTEXITCODE -ne 0) {
    & $envPython -m pip install pyinstaller 'pyserial>=3.5,<4'
    if ($LASTEXITCODE -ne 0) { throw '安裝打包工具失敗。請確認電腦可連上 Python 套件來源。' }
} else {
    & $envPython -m pip install 'pyserial>=3.5,<4'
    if ($LASTEXITCODE -ne 0) { throw '安裝 RS-232C 元件失敗。' }
}
$pyinstaller = Join-Path $envDir 'Scripts\pyinstaller.exe'
New-Item -ItemType Directory -Force -Path $outputDir, $buildDir, $specDir | Out-Null
$source = Join-Path $sourceDir 'ha8180_receiver.pyw'
& $pyinstaller --noconfirm --clean --onefile --windowed `
    --name 'HA-8180V 連線程式' `
    --distpath $outputDir `
    --workpath $buildDir `
    --specpath $specDir `
    $source
if ($LASTEXITCODE -ne 0) { throw '應用程式打包失敗。' }
Write-Host "完成：$(Join-Path $outputDir 'HA-8180V 連線程式.exe')"

