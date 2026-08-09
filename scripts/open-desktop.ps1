# DataSail 桌面端一键启动（Windows）
# 等价于 scripts/open-desktop.sh：确保后端在跑 → 打开桌面 App
# 用法：powershell -ExecutionPolicy Bypass -File scripts\open-desktop.ps1
#       （或在 PowerShell 中直接运行；首次运行建议先构建并安装，见 docs/build-windows.md）
$ErrorActionPreference = 'Stop'

# 输出统一使用 UTF-8（避免中文在 GBK 控制台下乱码；PowerShell 5.1 必需）
try { chcp 65001 | Out-Null } catch { }

if ($env:OS -ne 'Windows_NT') {
  Write-Host '[!!] 本脚本仅支持 Windows（PowerShell）。macOS/Linux 请使用 scripts/open-desktop.sh'
  exit 1
}

# 切换到仓库根目录（脚本位于 scripts/）
Set-Location (Split-Path -Parent $PSScriptRoot)
$Root = Get-Location

$ProductName = 'DataSail'
$BackendUrl  = if ($env:DATASAIL_API_BASE) { $env:DATASAIL_API_BASE } else { 'http://127.0.0.1:8000' }

function Test-BackendHealth {
  try {
    Invoke-WebRequest -UseBasicParsing -Uri "$BackendUrl/api/health" -TimeoutSec 2 | Out-Null
    return $true
  } catch {
    return $false
  }
}

# ---------------------------------------------------------------
# 0) 检查 Windows 安装包（NSIS 优先，其次 MSI）
# ---------------------------------------------------------------
$BundleRoot = Join-Path $Root 'desktop/src-tauri/target/release/bundle'
$Installer  = $null

$nsis = Get-ChildItem (Join-Path $BundleRoot 'nsis') -Filter 'DataSail_*_x64-setup.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($nsis) {
  $Installer = $nsis.FullName
} else {
  $msi = Get-ChildItem (Join-Path $BundleRoot 'msi') -Filter 'DataSail_*.msi' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($msi) { $Installer = $msi.FullName }
}

if (-not $Installer) {
  Write-Host "[!!] 未找到 Windows 安装包：$BundleRoot\nsis\（或 \msi\）"
  Write-Host '     请先在 Windows 上执行桌面端构建：'
  Write-Host '       cd desktop'
  Write-Host '       npm install'
  Write-Host '       npm run tauri build -- --bundles msi,nsis'
  Write-Host '     详细步骤见 docs/build-windows.md'
  exit 1
}
Write-Host "[ok] 安装包已存在：$Installer"

# ---------------------------------------------------------------
# 1) 后端健康检查：不在跑就启动（优先 backend/.venv，其次 uv run）
#    Windows venv 路径是 Scripts/ 而不是 bin/！
# ---------------------------------------------------------------
if (Test-BackendHealth) {
  Write-Host "[ok] 后端已在运行：$BackendUrl"
} else {
  Write-Host '[..] 后端未运行，正在启动…'
  $BackendDir = Join-Path $Root 'backend'
  $Python     = Join-Path $BackendDir '.venv/Scripts/python.exe'
  $OutLog     = Join-Path $env:TEMP 'datasail-backend.out.log'
  $ErrLog     = Join-Path $env:TEMP 'datasail-backend.err.log'

  if (Test-Path $Python) {
    Start-Process -FilePath $Python `
      -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000') `
      -WorkingDirectory $BackendDir `
      -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -WindowStyle Hidden
  } elseif (Get-Command uv -ErrorAction SilentlyContinue) {
    Start-Process -FilePath 'uv' `
      -ArgumentList @('run', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000') `
      -WorkingDirectory $BackendDir `
      -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -WindowStyle Hidden
  } else {
    Write-Host '[!!] 找不到 Python 运行环境（backend\.venv\Scripts\python.exe 或 uv），请先安装依赖'
    exit 1
  }

  # 等待健康检查通过（最多 15 秒）
  $Started = $false
  for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    if (Test-BackendHealth) { $Started = $true; break }
  }
  if (-not $Started) {
    Write-Host '[!!] 后端启动超时，日志见：'
    Write-Host "      $OutLog"
    Write-Host "      $ErrLog"
    exit 1
  }
  Write-Host '[ok] 后端已启动'
}

# ---------------------------------------------------------------
# 2) 打开桌面 App：已安装则直接启动，未安装则引导运行安装器
# ---------------------------------------------------------------
$AppExeCandidates = @(
  (Join-Path $env:LOCALAPPDATA "$ProductName\$ProductName.exe"),   # NSIS 默认按当前用户安装
  (Join-Path $env:ProgramFiles  "$ProductName\$ProductName.exe")   # 按机器安装
)
$AppExe = $AppExeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($AppExe) {
  Write-Host '[ok] 打开 DataSail（登录 admin/admin123）'
  Start-Process -FilePath $AppExe
} else {
  Write-Host "[..] 未检测到已安装的 $ProductName.exe，正在启动安装器：$Installer"
  Write-Host '     请按提示完成安装；安装完成后重新运行本脚本即可一键启动。'
  Start-Process -FilePath $Installer
}
