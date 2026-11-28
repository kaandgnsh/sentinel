<#
.SYNOPSIS
  Remove sentinel installed by install.ps1. Settings and evidence in
  %ProgramData%\sentinel are kept unless -Purge is given (cannot be undone).
#>
param([switch]$Purge)
$ErrorActionPreference = "Continue"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($Purge) { $a += "-Purge" }
    exit (Start-Process powershell -Verb RunAs -ArgumentList $a -Wait -PassThru).ExitCode
}
$root = Join-Path $env:ProgramFiles "sentinel"
$exe = Join-Path $root "venv\Scripts\sentinel.exe"
if (Test-Path $exe) { & $exe guard --uninstall | Out-Null }
Get-Process -Name "sentinel-gui" -ErrorAction SilentlyContinue | Stop-Process -Force
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $root
Remove-Item -Force -ErrorAction SilentlyContinue `
    (Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\sentinel.lnk"),
    (Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\StartUp\sentinel tray.lnk")
$bin = Join-Path $root "bin"
$p = [Environment]::GetEnvironmentVariable("Path", "Machine")
[Environment]::SetEnvironmentVariable("Path", (($p -split ";") | Where-Object { $_ -ne $bin }) -join ";", "Machine")
if ($Purge) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $env:ProgramData "sentinel")
    Write-Host "Removed sentinel, its settings and all evidence."
} else {
    Write-Host "Removed sentinel. Settings and evidence remain in $env:ProgramData\sentinel."
}
