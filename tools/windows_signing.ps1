# Optional Windows signing using an explicitly selected certificate in CurrentUser\My.
# This file has no top-level actions and never imports or exports any certificate or key.
function New-PanXuSigner([string]$Tool, [string]$Thumbprint, [string]$TimestampUrl) {
    if ($Thumbprint -notmatch '\A[0-9a-f]{40}\z') {
        throw 'Pass the exact 40-digit code signing certificate thumbprint.'
    }
    # NSIS expands these values into a command line. Restrict them before invoking any tool.
    if ($TimestampUrl -notmatch '\Ahttps://[a-z0-9.-]+(?::[0-9]{1,5})?(?:/[a-z0-9._-]+)*/?\z' -or
        -not [Uri]::IsWellFormedUriString($TimestampUrl, [UriKind]::Absolute)) {
        throw 'Pass a plain HTTPS RFC 3161 timestamp endpoint without credentials, query or fragment.'
    }
    if ($Tool -notmatch '\A[A-Z]:\\[a-z0-9\\ ._()-]+\\signtool\.exe\z') {
        throw 'Pass the absolute path of the Windows SDK signtool.exe.'
    }
    $file = Get-Item -LiteralPath $Tool
    $trusted = Get-AuthenticodeSignature -LiteralPath $file.FullName
    if ($file.VersionInfo.OriginalFilename -ne 'signtool.exe' -or $trusted.Status -ne 'Valid' -or
        $trusted.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Microsoft Corporation') {
        throw 'This SignTool is not verified as signed by Microsoft.'
    }
    $found = @(Get-ChildItem -Path 'Cert:\CurrentUser\My' -CodeSigningCert |
        Where-Object { $_.Thumbprint -eq $Thumbprint })
    $now = Get-Date
    if ($found.Count -ne 1 -or -not $found[0].HasPrivateKey -or $found[0].NotBefore -gt $now -or
        $found[0].NotAfter -lt $now -or $found[0].Subject -eq $found[0].Issuer -or -not $found[0].Verify()) {
        throw 'A current, trusted code signing certificate with a private key is required in CurrentUser\My.'
    }
    return @{ Tool = $file.FullName; Thumbprint = $Thumbprint; TimestampUrl = $TimestampUrl }
}

function Invoke-PanXuSign([hashtable]$Signer, [string]$Path) {
    # /sha1 is the certificate selector. Content and timestamp digests both use SHA-256.
    & $Signer.Tool sign /s My /sha1 $Signer.Thumbprint /fd SHA256 /tr $Signer.TimestampUrl /td SHA256 $Path
    if ($LASTEXITCODE -ne 0) { throw 'Windows signing or timestamping failed.' }
    & $Signer.Tool verify /pa /all /tw $Path
    if ($LASTEXITCODE -ne 0) { throw 'Windows signature verification failed.' }
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    if ($sig.Status -ne 'Valid' -or $sig.SignatureType -ne 'Authenticode' -or -not $sig.TimeStamperCertificate -or
        $sig.SignerCertificate.Thumbprint -ne $Signer.Thumbprint) {
        throw 'Expected an embedded, timestamped signature from the selected certificate.'
    }
}
