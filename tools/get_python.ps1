# Download the official Python installer and install it per-user into -Target (no PATH change).
param([string]$Target)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ver = "3.12.8"
$urls = @("https://www.python.org/ftp/python/$ver/python-$ver-amd64.exe",
          "https://mirrors.huaweicloud.com/python/$ver/python-$ver-amd64.exe")
$inst = Join-Path $env:TEMP "h3panel-python-$ver.exe"
$ok = $false
foreach ($u in $urls) {
    try {
        Write-Host "  download: $u"
        Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $inst -TimeoutSec 600
        if ((Get-Item $inst).Length -gt 20MB) { $ok = $true; break }
    } catch { Write-Host "  failed, trying next source" }
}
if (-not $ok) { exit 1 }
Write-Host "  installing (about 1 minute) ..."
$iargs = @("/quiet", "InstallAllUsers=0", "TargetDir=$Target", "PrependPath=0", "Include_tcltk=1", "Include_pip=1",
          "Include_launcher=0", "Include_test=0", "Include_doc=0", "Shortcuts=0", "AssociateFiles=0")
Start-Process -FilePath $inst -ArgumentList $iargs -Wait
Remove-Item $inst -ErrorAction SilentlyContinue
if (Test-Path (Join-Path $Target "python.exe")) { exit 0 } else { exit 1 }
