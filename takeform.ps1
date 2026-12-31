# Full workspace entry. Run in a PowerShell process with -NoProfile.
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'portable.ps1') studio @args
exit $LASTEXITCODE
