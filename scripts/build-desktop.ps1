# DataSail 桌面端本地构建（Windows / PowerShell 版，逻辑与 build-desktop.sh 等价）
# 产物汇总到 dist\release\（NSIS/MSI 需在 Windows 上执行）。
#
# 用法（在仓库根目录下）：
#   powershell -ExecutionPolicy Bypass -File scripts/build-desktop.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/build-desktop.ps1 -Debug
#
# 网络提示：npm/cargo 超时失败时，先设置代理再重试：
#   $env:https_proxy='http://127.0.0.1:7890'; $env:http_proxy='http://127.0.0.1:7890'
param(
  [switch]$Debug
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot   # scripts\.. -> 仓库根
$Dist = Join-Path $Root "dist\release"

function Invoke-Step([string]$Name, [scriptblock]$Body) {
  Write-Host "==> $Name"
  & $Body
  if ($LASTEXITCODE -ne 0) { throw "$Name 失败（exit code $LASTEXITCODE）" }
}

# 1) 依赖检查：node / npm 必须存在
foreach ($cmd in @("node", "npm")) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "[!!] 未找到 $cmd，请先安装 Node.js >= 18（https://nodejs.org）" -ForegroundColor Red
    exit 1
  }
}
Write-Host "[ok] node $(node -v) / npm $(npm -v)"

try {
  # 2) 前端构建
  Push-Location (Join-Path $Root "frontend")
  Invoke-Step "构建前端 frontend\（npm install + npm run build）" { npm install; npm run build }
  Pop-Location

  # 3) 桌面端构建（tauri 的 beforeBuildCommand 会再次打包前端 dist 进应用）
  Push-Location (Join-Path $Root "desktop")
  if ($Debug) {
    Invoke-Step "构建桌面端 desktop\（npm install + npx tauri build --debug）" { npm install; npx tauri build --debug --bundles msi,nsis }
  } else {
    Invoke-Step "构建桌面端 desktop\（npm install + npx tauri build）" { npm install; npx tauri build --bundles msi,nsis }
  }
  Pop-Location

  # 4) 汇总产物到 dist\release\
  $Profile = if ($Debug) { "debug" } else { "release" }
  $Bundle = Join-Path $Root "desktop\src-tauri\target\$Profile\bundle"
  New-Item -ItemType Directory -Force -Path $Dist | Out-Null
  Write-Host "==> 汇总产物到 dist\release\"
  $Copied = 0
  if (Test-Path $Bundle) {
    Get-ChildItem -Path $Bundle -Recurse -File -Include *.msi,*.exe | ForEach-Object {
      Copy-Item $_.FullName (Join-Path $Dist $_.Name) -Force
      $Copied++
    }
  }
  if ($Copied -eq 0) {
    Write-Host "[!!] 未找到任何构建产物（$Bundle），请检查上方 tauri build 输出" -ForegroundColor Red
    exit 1
  }
  Write-Host "构建产物清单（dist\release\）："
  Get-ChildItem $Dist -File | ForEach-Object { "{0,10:N1} KB  {1}" -f ($_.Length / 1KB), $_.Name }
  Write-Host "------------------------------------------------------------"
  Write-Host " 平台说明：Windows → .msi / NSIS .exe 安装包"
} catch {
  Write-Host "[!!] 构建失败：$_" -ForegroundColor Red
  Write-Host "     若因网络超时失败，请设置代理后重试："
  Write-Host "     `$env:https_proxy='http://127.0.0.1:7890'; `$env:http_proxy='http://127.0.0.1:7890'"
  exit 1
} finally {
  Pop-Location -ErrorAction SilentlyContinue
}
