# Called only in a dedicated Windows signing step. Never run package code here.
param([Parameter(Mandatory)][ValidateSet('app','installer')][string]$Target)
$ErrorActionPreference = 'Stop'
$payload = $env:WINDOWS_PFX_BASE64
$pass = $env:WINDOWS_PFX_PASSWORD
Remove-Item Env:WINDOWS_PFX_BASE64,Env:WINDOWS_PFX_PASSWORD -ErrorAction SilentlyContinue
if (!$payload -and !$pass) {
    Write-Output "::warning::No signing certificate configured. $Target is unsigned."
    "signed=false" >> $env:GITHUB_OUTPUT
    exit 0
}
if ([string]::IsNullOrWhiteSpace($payload) -or [string]::IsNullOrWhiteSpace($pass)) { throw 'Incomplete Windows signing credentials' }
$tools = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" | Sort-Object FullName -Descending
$sign = ($tools | Select-Object -First 1).FullName
if (!$sign) { throw 'Windows SDK SignTool missing' }
$files = if ($Target -eq 'app') {
    @('dist\KickYT\KickYT.exe', 'dist\KickYT\_internal\KickYT-Recovery.exe')
} else {
    @('dist\KickYT-Setup-x64.exe')
}
$pfx = Join-Path $env:RUNNER_TEMP ("sign-" + [guid]::NewGuid().ToString() + ".pfx")
$thumb = $null
$secure = $null
$bytes = $null
$bundle = [System.Security.Cryptography.X509Certificates.X509Certificate2Collection]::new()
try {
    # Inspect without persisting any private keys or changing the runner's trust store.
    $bytes = [Convert]::FromBase64String($payload)
    $secure = ConvertTo-SecureString -String $pass -AsPlainText -Force
    $bundle.Import($bytes, $pass, [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet)
    $payload = $pass = $null
    $keys = @($bundle | Where-Object HasPrivateKey)
    if ($keys.Count -ne 1) { throw 'A single signing certificate is required' }
    $leaf = $keys[0]
    $now = Get-Date
    if ($now -lt $leaf.NotBefore -or $now -ge $leaf.NotAfter) { throw 'Signing certificate is outside its validity period' }
    $eku = $leaf.Extensions['2.5.29.37']
    if (!$eku -or '1.3.6.1.5.5.7.3.3' -notin $eku.EnhancedKeyUsages.Value) { throw 'Certificate must allow code signing' }
    if (Test-Path -LiteralPath ("Cert:\CurrentUser\My\" + $leaf.Thumbprint)) { throw 'Use a clean signing runner' }
    $thumb = $leaf.Thumbprint
    [IO.File]::WriteAllBytes($pfx, $bytes)
    $certs = @(Import-PfxCertificate -FilePath $pfx -CertStoreLocation Cert:\CurrentUser\My -Password $secure | Where-Object HasPrivateKey)
    if ($certs.Count -ne 1 -or $certs[0].Thumbprint -ne $thumb) { throw 'Imported signing identity mismatch' }
    foreach ($file in $files) {
        & $sign sign /sha1 $thumb /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $file
        if ($LASTEXITCODE -ne 0) { throw 'Signing failed' }
        & $sign verify /pa /tw $file
        if ($LASTEXITCODE -ne 0) { throw 'Authenticode verification failed' }
        $result = Get-AuthenticodeSignature -FilePath $file
        if ($result.Status -ne 'Valid' -or $result.SignerCertificate.Thumbprint -ne $thumb -or !$result.TimeStamperCertificate) {
            throw 'Unexpected signer or missing timestamp'
        }
    }
    "signer=$thumb" >> $env:GITHUB_OUTPUT
    "signed=true" >> $env:GITHUB_OUTPUT
} finally {
    Remove-Item -LiteralPath $pfx -Force -ErrorAction SilentlyContinue
    if ($bytes) { [Array]::Clear($bytes, 0, $bytes.Length) }
    if ($secure) { $secure.Dispose() }
    foreach ($cert in $bundle) { $cert.Dispose() }
    if ($thumb -and (Test-Path -LiteralPath ("Cert:\CurrentUser\My\" + $thumb))) {
        Remove-Item -LiteralPath ("Cert:\CurrentUser\My\" + $thumb) -DeleteKey -Force
    }
}
