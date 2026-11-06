<#
.SYNOPSIS
  sentinel installer for Windows.
.DESCRIPTION
  Creates an isolated virtualenv under %LOCALAPPDATA%\sentinel, installs
  sentinel into it, and writes a sentinel.cmd shim into a WindowsApps-style
  directory that is on PATH.
.PARAMETER WithCapture
  Also install webcam support (opencv).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithCapture
  Run elevated (Administrator) if you want `sentinel` available system-wide.
#>
param([switch]$WithCapture)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Join-Path $env:LOCALAPPDATA "sentinel"
$venv = Join-Path $root "venv"
$bin  = Join-Path $root "bin"

Write-Host ">> Creating virtualenv at $venv"
python -m venv $venv
& "$venv\Scripts\python.exe" -m pip install --quiet --upgrade pip

if ($WithCapture) {
    Write-Host ">> Installing sentinel + capture backends (downloads opencv + pynput)"
    & "$venv\Scripts\pip.exe" install "$repo[capture]"
} else {
    Write-Host ">> Installing sentinel"
    & "$venv\Scripts\pip.exe" install "$repo"
}

New-Item -ItemType Directory -Force -Path $bin | Out-Null
$shim = Join-Path $bin "sentinel.cmd"
"@echo off`r`n`"$venv\Scripts\sentinel.exe`" %*" | Set-Content -Encoding ASCII $shim

# Add the shim dir to the user PATH if it is not already there.
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath -notlike "*$bin*") {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$bin", "User")
    Write-Host ">> Added $bin to your PATH (open a new terminal to pick it up)"
}

Write-Host ""
Write-Host "Installed. Next steps:"
Write-Host "  1) sentinel setup                 # set passphrase + private domains"
Write-Host "  2) (Administrator) sentinel        # arm"
Write-Host "     (Administrator) sentinel --off  # disarm"
