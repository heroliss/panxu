<#
  Compile the real installer logic against the staged release files, with a private
  TEMP application directory and a private HKCU key instead of installation locations.
  No admin, user shortcuts, profile, installed PanXu or system configuration required.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$MakeNSIS,
    [string]$Python = 'python',
    [string]$Package = (Join-Path $PSScriptRoot '..\dist\PanXu')
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not [Environment]::Is64BitOperatingSystem -or $env:OS -ne 'Windows_NT') { throw 'Windows x64 only.' }
$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$Package = (Get-Item -LiteralPath $Package).FullName
$MakeNSIS = (Get-Item -LiteralPath $MakeNSIS).FullName
$nonce = 'test' + [guid]::NewGuid().ToString('N').Substring(0, 14)
$temp = [IO.Path]::GetFullPath($env:TEMP)
$work = Join-Path $temp "PanXu-Compiler-QA-$nonce"
# NSIS starts the uninstaller from a copy named ~nsu1.tmp\Un.exe. Isolate
# that bootstrap step too, before our installation-specific mutex exists.
$trial = Join-Path $work "PanXu-Installer-QA-$nonce"
$reg = "HKCU:\Software\PanXu-Installer-QA-$nonce"
$payload = Join-Path $work 'payload.nsh'
$src = Join-Path $root 'installer\PanXu.nsi'
$icon = Join-Path $root 'assets\panxu.ico'
$setup = Join-Path $work 'PanXuTrial.exe'
$uninstall = Join-Path $trial 'app\Uninstall.exe'
if ((Test-Path -LiteralPath $work) -or (Test-Path -LiteralPath $trial) -or (Test-Path -LiteralPath $reg)) {
    throw 'Isolated test locations must be empty.'
}
for ($part = $temp; $part; $part = Split-Path -LiteralPath $part) {
    if ((Get-Item -LiteralPath $part -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'TEMP must not be redirected.'
    }
    if ([IO.Path]::GetPathRoot($part) -eq $part) { break }
}
New-Item -ItemType Directory -Path $work | Out-Null
$version = (Get-Item -LiteralPath (Join-Path $Package 'PanXu.exe')).VersionInfo.ProductVersion
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid application version.' }
$helper = Join-Path $PSScriptRoot 'release_files.py'
& $Python $helper inventory $Package $payload
if ($LASTEXITCODE) { throw 'Could not verify package.' }
# Fault injection in the private test payload only. Simulate a truncated file
# before the unchanged installer verifies the staging folder.
$inventory = [IO.File]::ReadAllText($payload)
if (-not $inventory.Contains('!macro PXCheckStage')) { throw 'Missing staging check.' }
$failure = @'
!macro PXCheckStage
  IfFileExists "$INSTDIR\simulate-short-file" 0 +3
  FileOpen $7 "$Stage\QuickStart.html" w
  FileClose $7
'@
[IO.File]::WriteAllText($payload, $inventory.Replace('!macro PXCheckStage', $failure), [Text.UTF8Encoding]::new($true))
$banner = Join-Path $work 'panxu.bmp'
& (Join-Path $PSScriptRoot 'installer_banner.ps1') -Destination $banner
$nsargs = @('/V2', '/INPUTCHARSET', 'UTF8', "/DPX_ICON=$icon", "/DPX_BANNER=$banner", "/DPX_PAYLOAD=$Package",
    "/DPX_INVENTORY=$payload", "/DPX_OUT=$setup", "/DPX_VERSION=$version", "/DPX_TEST=$nonce", $src)
& $MakeNSIS @nsargs
if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $setup)) { throw 'Installer compilation failed.' }
function Invoke-TestSetup([string]$Program, [int]$Expected, [string]$Arguments = '/S') {
    if ($Program -ne $setup -and $Program -ne $uninstall) { throw 'Unexpected test target.' }
    $callerLine = $MyInvocation.ScriptLineNumber
    if ($Program -eq $uninstall) { $uninstallerHash = (Get-FileHash -LiteralPath $Program).Hash }
    $oldTmp, $oldTemp = $env:TMP, $env:TEMP
    try {
        $env:TMP = $env:TEMP = $work
        $p = Start-Process -FilePath $Program -ArgumentList $Arguments -WorkingDirectory $work -WindowStyle Hidden -PassThru -Wait
    } finally {
        $env:TMP, $env:TEMP = $oldTmp, $oldTemp
    }
    if ($p.ExitCode -ne $Expected) {
        throw "$(Split-Path -Leaf $Program) at line $callerLine returned $($p.ExitCode), expected $Expected. Inspect $trial and $work."
    }
    if ($Program -eq $uninstall) {
        $stub = Join-Path $work '~nsu1.tmp'
        if (Test-Path -LiteralPath $stub) {
            if ((Get-Item -LiteralPath $stub -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Unexpected redirected NSIS directory.'
            }
            $copy = Join-Path $stub 'Un.exe'
            if (Test-Path -LiteralPath $copy) {
                Assert-TestFile $copy $stub
                if ((Get-FileHash -LiteralPath $copy).Hash -ne $uninstallerHash) { throw 'Unexpected uninstaller copy.' }
                Remove-Item -LiteralPath $copy
            }
            Remove-EmptyTestDirectory $stub
        }
    }
}
function Assert-TestFile([string]$Path, [string]$Base) {
    $item = Get-Item -LiteralPath $Path -Force
    if (-not $item.FullName.StartsWith($Base + '\', [StringComparison]::OrdinalIgnoreCase) -or
            $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing unexpected test contents.'
    }
}
function Remove-EmptyTestDirectory([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (($item.FullName -ne $trial -and $item.FullName -ne $work -and $item.Parent.FullName -ne $trial -and
            $item.FullName -ne (Join-Path $work '~nsu1.tmp')) -or
            ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            @(Get-ChildItem -LiteralPath $item.FullName -Force).Count) { throw "Not an empty test directory: $Path" }
    [IO.Directory]::Delete($item.FullName, $false)
}

foreach ($variant in @('SingleInstance', 'SandboxInstance')) {
    $guard = [Threading.Mutex]::new($false, "Local\PanXu-Installer-QA-$nonce-$variant")
    try { Invoke-TestSetup $setup 10 } finally { $guard.Dispose() }
}
if (Test-Path -LiteralPath $trial) { throw 'Installer modified files while the app was open.' }
New-Item -ItemType Directory -Path (Join-Path $trial 'app') -Force | Out-Null
Invoke-TestSetup $setup 13
Remove-EmptyTestDirectory (Join-Path $trial 'app')
$override = Join-Path $work 'unwanted'
Invoke-TestSetup $setup 0 "/S /D=$override"
if ((Test-Path -LiteralPath $override) -or -not (Test-Path -LiteralPath $reg)) { throw 'Wrong install target.' }
$app = Join-Path $trial 'app'
$meta = Get-ItemProperty -LiteralPath $reg
if ($meta.InstallLocation -ne $app -or $meta.DisplayVersion -ne $version -or
        $meta.UninstallString -ne ('"' + $uninstall + '"')) { throw 'Uninstall information does not match.' }
$link = Join-Path $trial 'menu.lnk'
$shell = New-Object -ComObject WScript.Shell
if ($shell.CreateShortcut($link).TargetPath -ne (Join-Path $app 'PanXu.exe') -or
        (Test-Path -LiteralPath (Join-Path $trial 'desktop.lnk'))) { throw 'Shortcut test failed.' }
$marker = Join-Path $app 'PanXu.install'
$fault = Join-Path $trial 'simulate-short-file'
[IO.File]::WriteAllText($fault, $nonce)
Invoke-TestSetup $setup 16
if ((Get-FileHash -LiteralPath (Join-Path $app 'QuickStart.html')).Hash -ne
        (Get-FileHash -LiteralPath (Join-Path $Package 'QuickStart.html')).Hash -or
        @(Get-ChildItem -LiteralPath $trial -Directory -Filter 'incoming-*').Count) {
    throw 'Failed staging changed the installed copy or left partial files.'
}
Assert-TestFile $fault $trial
Remove-Item -LiteralPath $fault
$original = [IO.File]::ReadAllBytes($marker)
try {
    [IO.File]::WriteAllText($marker, "[PanXu]`r`nProduct=heroliss.panxu.1`r`nVersion=99.9.9`r`n", [Text.Encoding]::ASCII)
    Invoke-TestSetup $setup 14
} finally {
    [IO.File]::WriteAllBytes($marker, $original)
}
$keep = "personal-$nonce.txt"
[IO.File]::WriteAllText((Join-Path $app $keep), $nonce)
Invoke-TestSetup $setup 0
$left = @(Get-ChildItem -LiteralPath $trial -Force -Directory -Filter 'previous-*')
if ($left.Count -ne 1) { throw 'Unknown file was not retained on upgrade.' }
$note = Join-Path $left[0].FullName $keep
if ([IO.File]::ReadAllText($note) -ne $nonce) { throw 'Unknown file was changed.' }
$count = 0
foreach ($item in Get-ChildItem -LiteralPath $Package -Recurse -File) {
    $target = Join-Path $app $item.FullName.Substring($Package.Length + 1)
    Assert-TestFile $target $app
    if ((Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $item.FullName).Hash) {
        throw "Installed bytes differ: $($item.Name)"
    }
    $count++
}
Invoke-TestSetup $uninstall 0
if ((Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $reg) -or (Test-Path -LiteralPath $link) -or
        [IO.File]::ReadAllText($note) -ne $nonce) { throw 'Uninstall test failed.' }
$alternate = Join-Path $trial 'menu-alt.lnk'
[IO.File]::WriteAllText($link, $nonce)
Invoke-TestSetup $setup 0
Invoke-TestSetup $setup 0
if ((Get-ItemProperty -LiteralPath $reg).MenuShortcut -ne 2 -or
        $shell.CreateShortcut($alternate).TargetPath -ne (Join-Path $app 'PanXu.exe')) {
    throw 'Missing fallback shortcut.'
}
Invoke-TestSetup $uninstall 0
if ((Test-Path -LiteralPath $alternate) -or [IO.File]::ReadAllText($link) -ne $nonce) {
    throw 'Uninstaller did not preserve the existing menu entry.'
}
[IO.File]::WriteAllText($alternate, $nonce)
Invoke-TestSetup $setup 0
Invoke-TestSetup $uninstall 0
if ([IO.File]::ReadAllText($link) -ne $nonce -or [IO.File]::ReadAllText($alternate) -ne $nonce -or
        (Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $reg)) {
    throw 'Install or uninstall touched a pre-existing link.'
}
foreach ($known in @($note, $link, $alternate, $setup, $payload, $banner)) {
    Assert-TestFile $known $(if ($known -in @($setup, $payload, $banner)) { $work } else { $trial })
    Remove-Item -LiteralPath $known
}
Remove-EmptyTestDirectory $left[0].FullName
Remove-EmptyTestDirectory $trial
Remove-EmptyTestDirectory $work
Write-Output "Installer OK: locks, existing data, /D guard, registry, shortcut conflicts, downgrade guard, truncated file, upgrade, $count SHA-256 matches, uninstall."
