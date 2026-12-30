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
$work = Join-Path $temp "PXQ-$nonce"
# NSIS starts the uninstaller from a copy named ~nsu1.tmp\Un.exe. Isolate
# that bootstrap step too, before our installation-specific mutex exists.
$trial = Join-Path $work "PanXu-Installer-QA-$nonce"
if ((Join-Path $trial 'Portable test').Length + '\PanXu-incoming-'.Length + 32 -gt 173) {
    throw 'The test TEMP path is too long for the portable upgrade. Select a shorter private TEMP folder for this test.'
}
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
    if ($Program -ne $setup -and $Program -ne $uninstall -and $Program -ne $upgrade) { throw 'Unexpected test target.' }
    $callerLine = $MyInvocation.ScriptLineNumber
    if ($Program -eq $uninstall) { $uninstallerHash = (Get-FileHash -LiteralPath $Program).Hash }
    $oldTmp, $oldTemp = $env:TMP, $env:TEMP
    try {
        $env:TMP = $env:TEMP = $work
        $p = Start-Process -FilePath $Program -ArgumentList $Arguments -WorkingDirectory $work -WindowStyle Hidden -PassThru -Wait
    } finally {
        $env:TMP, $env:TEMP = $oldTmp, $oldTemp
    }
    $script:previousTrialPid = $p.Id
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
# Compile a higher test release from the same immutable fixture. Its target, registry and mutexes
# remain bound to this one nonce. Neither copy is launched as a real application.
$upgrade = Join-Path $work 'PanXuRefreshTrial.exe'
$numbers = [Version]$version
$next = "$($numbers.Major).$($numbers.Minor).$($numbers.Build + 1)"
$refreshArgs = @($nsargs | ForEach-Object {
    if ($_ -eq "/DPX_OUT=$setup") { "/DPX_OUT=$upgrade" }
    elseif ($_ -eq "/DPX_VERSION=$version") { "/DPX_VERSION=$next" }
    else { $_ }
})
& $MakeNSIS @refreshArgs
if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $upgrade)) { throw 'Refresh fixture compilation failed.' }
$packageFiles = @(Get-ChildItem -LiteralPath $Package -Recurse -File -Force)
$refresh = "/S /PXUPDATE=$version /PXCOUNT=$($packageFiles.Count) /PXPID=$previousTrialPid /PXOPEN=0 /PXID=$([guid]::NewGuid().ToString('N'))"
$installedRefresh = "$refresh /PXKIND=setup"
$oldLink = (Get-FileHash -LiteralPath $link).Hash
Invoke-TestSetup $setup 18 $installedRefresh
Invoke-TestSetup $upgrade 18 "$refresh /PXKIND=portable"
Invoke-TestSetup $upgrade 18 ($installedRefresh.Replace('/PXCOUNT=', '/PXCOUNT=4'))
$unknown = Join-Path $app "_internal\unknown-$nonce.txt"
[IO.File]::WriteAllText($unknown, $nonce)
Invoke-TestSetup $upgrade 18 $installedRefresh
if ([IO.File]::ReadAllText($unknown) -ne $nonce) { throw 'An unexpected file moved or changed on refresh.' }
Assert-TestFile $unknown $app
Remove-Item -LiteralPath $unknown
$held = [IO.File]::Open((Join-Path $app 'NOTICE'), 'Open', 'Read', 'Read')
try { Invoke-TestSetup $upgrade 18 $installedRefresh } finally { $held.Dispose() }
[IO.File]::WriteAllText($fault, $nonce)
Invoke-TestSetup $upgrade 16 $installedRefresh
Assert-TestFile $fault $trial
Remove-Item -LiteralPath $fault
if ((Get-ItemProperty -LiteralPath $reg).DisplayVersion -ne $version -or
        [IO.File]::ReadAllText($marker) -notmatch [regex]::Escape("Version=$version")) { throw 'Old version was not retained.' }
$swapFault = Join-Path $trial 'simulate-swap-failure'
[IO.File]::WriteAllText($swapFault, $nonce)
Invoke-TestSetup $upgrade 16 $installedRefresh
Assert-TestFile $swapFault $trial
Remove-Item -LiteralPath $swapFault
if ((Get-ItemProperty -LiteralPath $reg).DisplayVersion -ne $version -or
        [IO.File]::ReadAllText($marker) -notmatch [regex]::Escape("Version=$version") -or
        @(Get-ChildItem -LiteralPath $trial -Directory -Force | Where-Object Name -ne 'app').Count) {
    throw 'Switch failure did not restore the original installation cleanly.'
}
# Exercise a real short-lived caller as well as the already-exited PID case.
$caller = Start-Process -FilePath $Python -ArgumentList '-B','-c','"import time;time.sleep(1.5)"' -WindowStyle Hidden -PassThru
try {
    Invoke-TestSetup $upgrade 0 ($installedRefresh -replace '/PXPID=[0-9]+', "/PXPID=$($caller.Id)")
    if (-not $caller.HasExited) { throw 'Did not wait for the caller.' }
} finally { $caller.Dispose() }
if ((Get-ItemProperty -LiteralPath $reg).DisplayVersion -ne $next -or
        (Get-FileHash -LiteralPath $link).Hash -ne $oldLink -or
        (Test-Path -LiteralPath (Join-Path $trial 'desktop.lnk')) -or
        @(Get-ChildItem -LiteralPath $trial -Directory -Force | Where-Object Name -ne 'app').Count) {
    throw 'Refresh changed shortcuts, retained stale files or failed to update registration.'
}
Invoke-TestSetup $uninstall 0
if ((Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $reg)) { throw 'Could not uninstall refreshed package.' }
$portableParent = Join-Path $trial 'Portable test'
$portable = Join-Path $portableParent 'PanXu'
New-Item -ItemType Directory -Path $portable -Force | Out-Null
foreach ($file in $packageFiles) {
    $target = Join-Path $portable $file.FullName.Substring($Package.Length + 1)
    [IO.Directory]::CreateDirectory((Split-Path -LiteralPath $target)) | Out-Null
    Copy-Item -LiteralPath $file.FullName -Destination $target
}
$portableRefresh = $refresh + ' /PXKIND=portable /PXPORTABLE="' + $portable + '"'
Invoke-TestSetup $upgrade 0 $portableRefresh
if ((Test-Path -LiteralPath $reg) -or (Test-Path -LiteralPath $link) -or
        @(Get-ChildItem -LiteralPath $portableParent -Force).Count -ne 1 -or
        @(Get-ChildItem -LiteralPath $portable -Recurse -File -Force).Count -ne $packageFiles.Count) {
    throw 'Portable refresh left registration, shortcuts or extra files.'
}
# Remove only the exact copies that were just created, then only empty subdirectories under the test root.
foreach ($file in $packageFiles) {
    $target = Join-Path $portable $file.FullName.Substring($Package.Length + 1)
    Assert-TestFile $target $portable
    if ((Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
        throw "Unexpected content in portable test folder: $target"
    }
    Remove-Item -LiteralPath $target
}
foreach ($folder in (Get-ChildItem -LiteralPath $portable -Directory -Force -Recurse | Sort-Object { $_.FullName.Length } -Descending)) {
    if (-not $folder.FullName.StartsWith($portable + '\', [StringComparison]::OrdinalIgnoreCase) -or
            ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected test directory.' }
    [IO.Directory]::Delete($folder.FullName, $false)
}
[IO.Directory]::Delete($portable, $false)
Remove-EmptyTestDirectory $portableParent
Assert-TestFile $upgrade $work
Remove-Item -LiteralPath $upgrade
Invoke-TestSetup $setup 0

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
Write-Output "Installer OK: locks, existing data, /D guard, registry, shortcut conflicts, downgrade guard, truncated file, upgrade, unattended installed/portable refresh, caller wait, swap rollback, preserved shortcuts, clean transaction, $count SHA-256 matches, uninstall."
