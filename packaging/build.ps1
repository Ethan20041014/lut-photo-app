param(
    [string]$Python = "python",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$version = (Get-Content -LiteralPath (Join-Path $Root "VERSION") -Raw).Trim()
if (-not $version) { throw "VERSION is empty" }

Write-Host "==> Generating demo LUTs / sample"
& $Python tools\make_demo_luts.py
if ($LASTEXITCODE -ne 0) { throw "make_demo_luts.py failed" }

$demo = @(Get-ChildItem -LiteralPath (Join-Path $Root "luts") -Filter "demo-*.cube" -File)
if ($demo.Count -eq 0) { throw "No luts/demo-*.cube found" }

New-Item -ItemType Directory -Force -Path (Join-Path $Root "build"), (Join-Path $Root "dist") | Out-Null

$pyArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "LutPhotoApp",
    "--icon", (Join-Path $Root "assets\icon.ico"),
    "--distpath", (Join-Path $Root "dist"),
    "--workpath", (Join-Path $Root "build"),
    "--specpath", (Join-Path $Root "build")
)
$pyArgs += ("--add-data=" + (Join-Path $Root "index.html") + ":.")
$pyArgs += ("--add-data=" + (Join-Path $Root "assets\icon.ico") + ":assets")
foreach ($p in $demo) {
    $pyArgs += ("--add-data=" + $p.FullName + ":luts")
}
$pyArgs += (Join-Path $Root "launcher.py")

Write-Host "==> Building LutPhotoApp.exe"
& $Python @pyArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if (-not (Test-Path -LiteralPath (Join-Path $Root "dist\LutPhotoApp.exe"))) {
    throw "dist\LutPhotoApp.exe not found"
}

if ($SkipInstaller) { return }

$iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    $isccCandidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    )
    $iscc = $isccCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $iscc) {
    throw "ISCC.exe not found. Install Inno Setup 6 first: https://jrsoftware.org/isdl.php"
}

Write-Host "==> Building installer with Inno Setup"
& $iscc ("/DMyAppVersion=" + $version) (Join-Path $PSScriptRoot "lutphoto.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compile failed" }
if (-not (Test-Path -LiteralPath (Join-Path $Root "dist\LutPhotoApp-Setup-$version.exe"))) {
    throw "dist\LutPhotoApp-Setup-$version.exe not found"
}

Write-Host "Build complete:"
Write-Host ("  " + (Join-Path $Root "dist\LutPhotoApp.exe"))
Write-Host ("  " + (Join-Path $Root "dist\LutPhotoApp-Setup-$version.exe"))
