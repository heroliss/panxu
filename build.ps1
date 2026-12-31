<#
  Build the portable Windows folder and zip. Pass -MakeNSIS to also build the per-user installer.

  Usage (PowerShell, in the project folder):
      python -m pip install -r requirements.txt pyinstaller
      .\build.ps1                 # or: .\build.ps1 -Python "C:\Python314\python.exe"
      .\build.ps1 -VerifyRelease -MakeNSIS "C:\Program Files (x86)\NSIS\makensis.exe"

  An existing dist\PanXu is moved aside (never deleted), because older builds
  kept user data next to the exe.
#>
[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$MakeNSIS = '',
    [string]$UpgradeFrom = '',
    [switch]$VerifyRelease,
    [string]$SigningThumbprint,
    [string]$TimestampUrl,
    [string]$SignTool,
    [switch]$SkipTests
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = [IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $root

$signer = $null
if ($PSBoundParameters.ContainsKey('SigningThumbprint') -or $PSBoundParameters.ContainsKey('TimestampUrl') -or
    $PSBoundParameters.ContainsKey('SignTool')) {
    . (Join-Path $root 'tools\windows_signing.ps1')
    $signer = New-PanXuSigner -Tool $SignTool -Thumbprint $SigningThumbprint -TimestampUrl $TimestampUrl
    $VerifyRelease = $true
}

function Assert-LocalBuildPath([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    if (-not $full.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Build path outside this checkout.'
    }
    for ($cursor = $full; $cursor; $cursor = Split-Path -LiteralPath $cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing a linked path: $cursor" }
        }
        if ([IO.Path]::GetPathRoot($cursor) -eq $cursor) { break }
    }
}

# Python and PyInstaller log to stderr. Windows PowerShell turns that into errors when output is
# redirected, which 'Stop' would end the build on; native commands are judged by their exit code.
function Invoke-Python {
    $ErrorActionPreference = 'Continue'
    & $Python @args
}

$version = (& $Python -c "import panxu; print(panxu.__version__)").Trim()
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$') { throw 'Invalid version.' }
if ($MakeNSIS) {
    $MakeNSIS = (Get-Item -LiteralPath $MakeNSIS -ErrorAction Stop).FullName
    if ([IO.Path]::GetFileName($MakeNSIS) -ne 'makensis.exe') { throw 'Pass the full path to NSIS makensis.exe.' }
}
Invoke-Python -c "import webview, psutil, PyInstaller, jwt, cryptography; assert 'RS256' in jwt.algorithms.get_default_algorithms()" 2>$null
if ($LASTEXITCODE -ne 0) { throw 'Missing build dependencies. Run: python -m pip install -r requirements.txt pyinstaller' }
Write-Host "Building PanXu $version"

if (-not $SkipTests) {
    Invoke-Python -W error::ResourceWarning -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Unit tests failed; package not built.' }
}

$stamp = [DateTime]::Now.ToString('yyyyMMdd-HHmmss')
$build = Join-Path $root "build\$stamp"
$dist = Join-Path $root 'dist'
$package = Join-Path $dist 'PanXu'
Assert-LocalBuildPath $build
Assert-LocalBuildPath $package
if (Test-Path -LiteralPath $build) { throw 'Concurrent build detected; use another checkout.' }
$bundle = Join-Path $build 'frozen'

# Stage the UI without development-only files (web\dev holds the browser mock).
$webStage = Join-Path $build 'web'
New-Item -ItemType Directory -Path $webStage -Force | Out-Null
Get-ChildItem -LiteralPath (Join-Path $root 'web') -File | Where-Object { $_.Extension -in '.html', '.css', '.js' -or $_.Name -eq 'mark.svg' } |
    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $webStage }

$parts = @(($version -split '[^0-9]+' | Where-Object { $_ }) + @('0', '0', '0', '0'))
$tuple = ($parts[0..3] -join ', ')
$versionFile = Join-Path $build 'version.txt'
$versionText = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($tuple), prodvers=($tuple), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404B0', [
    StringStruct('CompanyName', 'Liss'),
    StringStruct('FileDescription', 'PanXu disk cleanup assistant'),
    StringStruct('FileVersion', '$version'),
    StringStruct('InternalName', 'PanXu'),
    StringStruct('OriginalFilename', 'PanXu.exe'),
    StringStruct('ProductName', 'PanXu'),
    StringStruct('LegalCopyright', 'Copyright (c) 2026 Liss'),
    StringStruct('ProductVersion', '$version')])]),
  VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
"@
[IO.File]::WriteAllText($versionFile, $versionText, [Text.UTF8Encoding]::new($false))  # no BOM: PyInstaller evals this file

$arguments = @(
    '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--windowed', '--noupx',
    '--name', 'PanXu', '--contents-directory', '_internal',
    '--distpath', $bundle, '--workpath', (Join-Path $build 'work'), '--specpath', $build,
    '--version-file', $versionFile,
    '--icon', (Join-Path $root 'assets\panxu.ico'),
    '--add-data', ($webStage + ';web'),
    '--hidden-import', 'webview.platforms.winforms',
    '--hidden-import', 'webview.platforms.edgechromium',
    '--copy-metadata', 'pywebview',
    '--copy-metadata', 'psutil'
)
# cryptography's optional SSH key loader may import bcrypt from the build host.
# PanXu uses signed ID tokens, never SSH private keys.
foreach ($module in @('tests', 'tools', 'pytest', 'tkinter', 'bcrypt', 'webview.platforms.qt', 'webview.platforms.gtk', 'webview.platforms.cocoa',
                      'webview.platforms.android', 'webview.platforms.cef', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'cefpython3')) {
    $arguments += @('--exclude-module', $module)
}
$arguments += (Join-Path $root 'run.py')
Invoke-Python @arguments
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

if (Test-Path -LiteralPath $package) {
    $aside = Join-Path $dist "PanXu-previous-$stamp"
    Assert-LocalBuildPath $package
    Assert-LocalBuildPath $aside
    if (Test-Path -LiteralPath $aside) { throw 'Backup directory already exists.' }
    Move-Item -LiteralPath $package -Destination $aside
    Write-Host "Moved the previous package to $aside"
}
Invoke-Python tools\release_files.py stage (Join-Path $bundle 'PanXu') $package
if ($LASTEXITCODE -ne 0) { throw 'Cannot stage the application.' }

foreach ($name in @('LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md')) {
    Copy-Item -LiteralPath (Join-Path $root $name) -Destination $package
}
Copy-Item -LiteralPath (Join-Path $root 'docs\QuickStart.html') -Destination $package
if (Test-Path -LiteralPath (Join-Path $root 'licenses')) {
    Copy-Item -LiteralPath (Join-Path $root 'licenses') -Destination $package -Recurse
}

$exe = Join-Path $package 'PanXu.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'PanXu.exe was not produced.' }
# Files extracted from a downloaded zip carry the "from the internet" mark; without this file next to the exe
# .NET refuses to load the bundled DLLs and the window never opens (see assets\PanXu.exe.config).
Copy-Item -LiteralPath (Join-Path $root 'assets\PanXu.exe.config') -Destination (Join-Path $package 'PanXu.exe.config')
if ($VerifyRelease) {
    $audit = @('-m', 'tools.release_audit', $package)
    if ($MakeNSIS) { $audit += @('--compiler', $MakeNSIS) }
    Invoke-Python @audit
    if ($LASTEXITCODE -ne 0) { throw 'Third-party release audit failed. Review THIRD_PARTY_NOTICES.md.' }
}
if ($signer) { Invoke-PanXuSign -Signer $signer -Path $exe }
Invoke-Python tools\release_files.py manifest $package $version
if ($LASTEXITCODE -ne 0) { throw 'Cannot index the final application files.' }
$inventory = Join-Path $build 'payload.nsh'
$inventoryArgs = @('tools\release_files.py', 'inventory', $package, $inventory)
if ($UpgradeFrom) {
    $inventoryArgs += @('--upgrade-from', (Get-Item -LiteralPath $UpgradeFrom -ErrorAction Stop).FullName)
} elseif ($VerifyRelease) {
    Write-Warning 'Previous release layout not checked. Use -UpgradeFrom with a verified previous ZIP extraction before publishing automatic updates.'
}
Invoke-Python @inventoryArgs
if ($LASTEXITCODE -ne 0) { throw 'Cannot verify packaged files.' }
$zip = Join-Path $dist "PanXu-$version-win-x64.zip"
$setup = Join-Path $dist "PanXu-$version-setup-x64.exe"
$hashes = Join-Path $dist "PanXu-$version-SHA256SUMS.txt"
if ((Test-Path -LiteralPath $zip) -or (Test-Path -LiteralPath $hashes) -or ($MakeNSIS -and (Test-Path -LiteralPath $setup))) {
    $dist = Join-Path $dist "rebuild-$stamp"
    Assert-LocalBuildPath $dist
    New-Item -ItemType Directory -Path $dist | Out-Null
    $zip = Join-Path $dist (Split-Path -Leaf $zip)
    $setup = Join-Path $dist (Split-Path -Leaf $setup)
    $hashes = Join-Path $dist (Split-Path -Leaf $hashes)
}
Compress-Archive -LiteralPath $package -DestinationPath $zip
$artifacts = @($zip)
if ($MakeNSIS) {
    $icon = Join-Path $root 'assets\panxu.ico'
    $banner = Join-Path $build 'panxu.bmp'
    & (Join-Path $root 'tools\installer_banner.ps1') -Destination $banner
    $nsargs = @('/V2', '/INPUTCHARSET', 'UTF8', "/DPX_VERSION=$version", "/DPX_ICON=$icon", "/DPX_BANNER=$banner",
        "/DPX_PAYLOAD=$package", "/DPX_INVENTORY=$inventory", "/DPX_OUT=$setup")
    if ($signer) {
        $nsargs += @("/DPX_SIGN_TOOL=$($signer.Tool)", "/DPX_SIGN_CERT=$($signer.Thumbprint)", "/DPX_TSA=$($signer.TimestampUrl)")
    }
    $nsargs += (Join-Path $root 'installer\PanXu.nsi')
    & $MakeNSIS @nsargs
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $setup)) { throw 'NSIS packaging failed.' }
    if ($signer) { Invoke-PanXuSign -Signer $signer -Path $setup }
    $artifacts += $setup
    Write-Host "Installer: $setup"
}
if ($VerifyRelease) {
    $check = @{ PortableZip = $zip; StagedExe = $exe }
    if ($MakeNSIS) { $check.Installer = $setup }
    if ($signer) { $check.ExpectedSigner = $signer.Thumbprint }
    & (Join-Path $root 'tools\verify_authenticode.ps1') @check
}
$lines = foreach ($file in $artifacts) {
    (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLowerInvariant() + '  ' + [IO.Path]::GetFileName($file)
}
[IO.File]::WriteAllLines($hashes, [string[]]$lines, [Text.Encoding]::ASCII)
Write-Host "SHA-256: $hashes"
Write-Host ''
Write-Host "Done: $exe"
Write-Host "Zip:  $zip"
Write-Host "Check it as a download: $Python tools\package_smoke.py `"$zip`""
Write-Host 'Build success is not acceptance: launch PanXu.exe and walk through docs/ACCEPTANCE.md.'
