<#
  Check Windows' trust result for the exact portable EXE and (optionally) setup.
  No installation, execution of packages, or changes to the certificate store.
  -RequireSigned rejects unsigned packages. -ExpectedSigner also pins the certificate.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PortableZip,
    [string]$Installer,
    [string]$StagedExe,
    [switch]$RequireSigned,
    [ValidatePattern('^[a-fA-F0-9]{40}$')][string]$ExpectedSigner
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-ReleaseFile([string]$Path) {
    $file = Get-Item -LiteralPath $Path -Force
    if ($file -isnot [IO.FileInfo] -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Expected a regular local release file.'
    }
    if ($file.Length -le 0 -or $file.Length -gt 256MB) { throw 'Unexpected release size.' }
    return $file.FullName
}

function Test-ReleaseSignature([string]$Path, [string]$Label) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -eq 'NotSigned') {
        Write-Warning "$Label has no Windows Authenticode signature."
        return 'unsigned'
    }
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
        -not $signature.SignerCertificate -or -not $signature.TimeStamperCertificate) {
        throw "$Label needs a valid embedded Windows signature and timestamp. Status: $($signature.Status)"
    }
    $thumbprint = $signature.SignerCertificate.Thumbprint
    if ($ExpectedSigner -and $thumbprint -ne $ExpectedSigner) { throw "$Label has an unexpected signing certificate." }
    Write-Host "$Label verified by Windows on this computer. Signer: $($signature.SignerCertificate.Subject) [$thumbprint]"
    return $thumbprint
}

# Windows can report NotSigned for signed PE bytes passed to -Content. Use a private
# filename, never an archive-supplied path. Limit actual bytes as well as ZIP metadata.
$archive = [IO.Compression.ZipFile]::OpenRead((Get-ReleaseFile $PortableZip))
$temp = Join-Path ([IO.Path]::GetTempPath()) ('PanXu-check-' + [guid]::NewGuid().ToString('N') + '.exe')
$created = $false
try {
    $matchesExe = @($archive.Entries | Where-Object { $_.FullName.Replace('\', '/') -eq 'PanXu/PanXu.exe' })
    if ($matchesExe.Count -ne 1 -or $matchesExe[0].FullName -cne 'PanXu/PanXu.exe') {
        throw 'Expected exactly one PanXu/PanXu.exe in the portable ZIP.'
    }
    $entry = $matchesExe[0]
    if ($entry.Length -le 0 -or $entry.Length -gt 128MB) { throw 'Unexpected portable EXE size.' }
    $source = $entry.Open()
    try {
        $output = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        $created = $true
        try {
            $buffer = [byte[]]::new(65536)
            while (($count = $source.Read($buffer, 0, $buffer.Length)) -gt 0) {
                if ($output.Length + $count -gt $entry.Length) { throw 'EXE exceeds its declared size.' }
                $output.Write($buffer, 0, $count)
            }
            if ($output.Length -ne $entry.Length) { throw 'Incomplete portable EXE.' }
        } finally { $output.Dispose() }
    } finally { $source.Dispose() }
    if ($StagedExe) {
        $staged = Get-FileHash -Algorithm SHA256 -LiteralPath (Get-ReleaseFile $StagedExe)
        if ($staged.Hash -ne (Get-FileHash -Algorithm SHA256 -LiteralPath $temp).Hash) {
            throw 'Portable EXE is different from the staged application.'
        }
    }
    $appSigner = Test-ReleaseSignature $temp 'Portable PanXu.exe'
    if ($Installer) {
        $setupSigner = Test-ReleaseSignature (Get-ReleaseFile $Installer) 'Setup EXE'
        if ($appSigner -ne $setupSigner) { throw 'Portable and setup signing identities differ.' }
    }
    if ($appSigner -eq 'unsigned' -and ($RequireSigned -or $ExpectedSigner)) {
        throw 'Windows signing is required for this check. No signed release can be claimed.'
    }
} finally {
    $archive.Dispose()
    if ($created) { Remove-Item -LiteralPath $temp -ErrorAction Stop }
}
