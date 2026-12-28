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
$trial = Join-Path $temp "PanXu-Installer-QA-$nonce"
$work = Join-Path $temp "PanXu-Compiler-QA-$nonce"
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
$nsargs = @('/V2', '/INPUTCHARSET', 'UTF8', "/DPX_ICON=$icon", "/DPX_PAYLOAD=$Package",
    "/DPX_INVENTORY=$payload", "/DPX_OUT=$setup", "/DPX_VERSION=$version", "/DPX_TEST=$nonce", $src)
& $MakeNSIS @nsargs
if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $setup)) { throw 'Installer compilation failed.' }
function Invoke-TestSetup([string]$Program, [int]$Expected, [string]$Arguments = '/S') {
    if ($Program -ne $setup -and $Program -ne $uninstall) { throw 'Unexpected test target.' }
    $p = Start-Process -FilePath $Program -ArgumentList $Arguments -WorkingDirectory $work -WindowStyle Hidden -PassThru -Wait
    if ($p.ExitCode -ne $Expected) {
        throw "Installer returned $($p.ExitCode), expected $Expected. Inspect $trial and $work."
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
    if (($item.FullName -ne $trial -and $item.FullName -ne $work -and $item.Parent.FullName -ne $trial) -or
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
foreach ($known in @($note, $setup, $payload)) {
    Assert-TestFile $known $(if ($known -eq $note) { $trial } else { $work })
    Remove-Item -LiteralPath $known
}
Remove-EmptyTestDirectory $left[0].FullName
Remove-EmptyTestDirectory $trial
Remove-EmptyTestDirectory $work
Write-Output "Installer OK: locks, existing data, /D guard, registry, shortcuts, downgrade guard, upgrade, $count SHA-256 matches, uninstall."
