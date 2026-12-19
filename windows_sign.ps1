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
if (!$payload -or !$pass) { throw 'Incomplete Windows signing credentials' }
$tools = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" | Sort-Object FullName -Descending
$sign = ($tools | Select-Object -First 1).FullName
if (!$sign) { throw 'Windows SDK SignTool missing' }
$files = if ($Target -eq 'app') {
    @('dist\KickYT\KickYT.exe', 'dist\KickYT\_internal\KickYT-Recovery.exe')
} else {
    @('dist\KickYT-Setup-x64.exe')
}
$pfx = Join-Path $env:RUNNER_TEMP ("sign-" + [guid]::NewGuid().ToString() + ".pfx")
$certs = @()
try {
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($payload))
    $secure = ConvertTo-SecureString -String $pass -AsPlainText -Force
    $certs = @(Import-PfxCertificate -FilePath $pfx -CertStoreLocation Cert:\CurrentUser\My -Password $secure | Where-Object HasPrivateKey)
    if ($certs.Count -ne 1) { throw 'A single signing certificate is required' }
    $thumb = $certs[0].Thumbprint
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
    "signed=true" >> $env:GITHUB_OUTPUT
} finally {
    Remove-Item -LiteralPath $pfx -Force -ErrorAction SilentlyContinue
    foreach ($cert in $certs) {
        Remove-Item -LiteralPath ("Cert:\CurrentUser\My\" + $cert.Thumbprint) -DeleteKey -Force
    }
}
