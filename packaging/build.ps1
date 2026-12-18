# WorkingPet-Clean Windows 打包脚本
# 用法：
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# 可选：
#   $env:WP_BUILD_PYTHONPATH = "D:\path\to\app_lib;D:\path\to\pyi_lib"

$ErrorActionPreference = "Stop"

$PackagingDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Resolve-Path (Join-Path $PackagingDir "..")

Set-Location $PackagingDir

Write-Host "[1/3] 项目根目录: $ProjectRoot"
python -c "import PyInstaller, PySide6; print('PyInstaller/PySide6 可用')"

Write-Host "[2/3] 开始构建..."
python -m PyInstaller (Join-Path $PackagingDir "WorkingPet-Clean.spec") `
  --noconfirm --clean --distpath (Join-Path $PackagingDir "dist") `
  --workpath (Join-Path $PackagingDir "build")

Write-Host "[3/3] 构建完成:"
Write-Host (Join-Path $PackagingDir "dist\WorkingPet-Clean\WorkingPet-Clean.exe")
