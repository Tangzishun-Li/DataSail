# Build the Windows client from locked dependencies. Run from any directory.
param([switch]$Debug)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$desktop = Join-Path $root "desktop"
$destination = Join-Path $root "dist\release"
$mode = if ($Debug) { "debug" } else { "release" }

function Invoke-DataSailNpm {
    & npm.cmd @args
    if ($LASTEXITCODE -ne 0) { throw "npm $args failed ($LASTEXITCODE)" }
}

foreach ($program in @("node", "npm.cmd", "cargo", "rustc")) {
    if (-not (Get-Command $program -ErrorAction SilentlyContinue)) { throw "Missing $program" }
}

Push-Location -LiteralPath $desktop
try {
    Invoke-DataSailNpm ci --prefix (Join-Path $root "frontend")
    Invoke-DataSailNpm ci
    # Tauri's beforeBuildCommand compiles the Web app once.
    $flags = @()
    if ($Debug) { $flags += "--debug" }
    $cli = Join-Path $desktop "node_modules\@tauri-apps\cli\tauri.js"
    & node.exe $cli build --no-bundle @flags "--" --locked
    if ($LASTEXITCODE -ne 0) { throw "Tauri compilation failed ($LASTEXITCODE)" }

    $target = Join-Path $desktop "src-tauri\target"
    $output = Join-Path $target $mode
    $bundles = @{ useLocalToolsDir = $true }
    # MinGW links WebView2Loader dynamically. Include it in the NSIS package too.
    if (Test-Path -LiteralPath (Join-Path $output "WebView2Loader.dll")) {
        $bundles.resources = @{ "target/$mode/WebView2Loader.dll" = "WebView2Loader.dll" }
    }
    $config = Join-Path $target "windows-bundle.json"
    @{ bundle = $bundles } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $config -Encoding ASCII
    $started = [DateTime]::UtcNow.AddSeconds(-2)
    & node.exe $cli bundle @flags --bundles "msi,nsis" --config $config
    if ($LASTEXITCODE -ne 0) { throw "Tauri bundling failed ($LASTEXITCODE)" }

    $version = (Get-Content -LiteralPath "src-tauri\tauri.conf.json" -Raw -Encoding UTF8 | ConvertFrom-Json).version
    New-Item -Path $destination -ItemType Directory -Force | Out-Null
    foreach ($format in @("msi", "nsis")) {
        $pattern = if ($format -eq "msi") { "*.msi" } else { "*-setup.exe" }
        $files = @(Get-ChildItem -LiteralPath (Join-Path $output "bundle\$format") -File -Filter $pattern |
            Where-Object { $_.Name.Contains("_" + $version + "_") -and $_.LastWriteTimeUtc -ge $started })
        if (-not $files) { throw "Missing $format bundle for $version" }
        foreach ($file in $files) {
            Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
            Write-Host (Join-Path $destination $file.Name)
        }
    }
} finally {
    Pop-Location
}
