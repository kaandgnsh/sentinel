<#
.SYNOPSIS
  sentinel installer for Windows.
.DESCRIPTION
  Installs sentinel into an Administrators-only virtualenv under
  %ProgramFiles%\sentinel (sentinel runs elevated, so ordinary users must not
  be able to change its code), adds a `sentinel` command to the system PATH,
  a Start-menu entry for the window, a tray icon at logon, and the guard
  task (automatic arming).
.PARAMETER WithCapture
  Also install webcam support (opencv).
.PARAMETER NoGuard
  Skip the guard task.
.PARAMETER NoTray
  Do not start the tray icon at logon.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithCapture
#>
param([switch]$WithCapture, [switch]$NoGuard, [switch]$NoTray)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host ">> Administrator rights are needed; asking for them."
    $argsList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($WithCapture) { $argsList += "-WithCapture" }
    if ($NoGuard) { $argsList += "-NoGuard" }
    if ($NoTray) { $argsList += "-NoTray" }
    $p = Start-Process powershell -Verb RunAs -ArgumentList $argsList -Wait -PassThru
    exit $p.ExitCode
}

$py = (Get-Command py -ErrorAction SilentlyContinue)
if ($py) { $python = @("py", "-3") } else { $python = @("python") }

$root = Join-Path $env:ProgramFiles "sentinel"
$venv = Join-Path $root "venv"
$bin  = Join-Path $root "bin"

Write-Host ">> Creating virtualenv at $venv"
& $python[0] $python[1..9] -m venv --clear $venv
& "$venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
$extras = "gui"
if ($WithCapture) { $extras = "gui,capture" }
Write-Host ">> Installing sentinel[$extras]"
& "$venv\Scripts\python.exe" -m pip install --quiet "$repo[$extras]"

# Only Administrators and SYSTEM may change the install (Users: read + run).
icacls $root /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" `
    "*S-1-5-32-545:(OI)(CI)RX" | Out-Null

New-Item -ItemType Directory -Force -Path $bin | Out-Null
"@echo off`r`n`"$venv\Scripts\sentinel.exe`" %*" | Set-Content -Encoding ASCII (Join-Path $bin "sentinel.cmd")

$machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
if ($machinePath -notlike "*$bin*") {
    [Environment]::SetEnvironmentVariable("Path", "$machinePath;$bin", "Machine")
    Write-Host ">> Added $bin to the system PATH (open a new terminal)"
}

$gui = Join-Path $venv "Scripts\sentinel-gui.exe"
$shell = New-Object -ComObject WScript.Shell
$startMenu = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\sentinel.lnk"
$lnk = $shell.CreateShortcut($startMenu)
$lnk.TargetPath = $gui
$lnk.Description = "Guard mode for your own computer"
$lnk.Save()

$startup = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\StartUp\sentinel tray.lnk"
if ($NoTray) {
    Remove-Item -Force -ErrorAction SilentlyContinue $startup
} else {
    $t = $shell.CreateShortcut($startup)
    $t.TargetPath = $gui
    $t.Arguments = "--tray"
    $t.Save()
    Write-Host ">> Tray icon will start at logon"
}

if (-not $NoGuard) {
    Write-Host ">> Guard task (automatic arming)"
    & "$venv\Scripts\sentinel.exe" guard --install
}

Write-Host ""
Write-Host "Installed. Commands (from a new terminal):"
Write-Host "  sentinel          arm (asks for Administrator via UAC)"
Write-Host "  sentinel --off    disarm"
Write-Host "  sentinel gui      window + tray icon"
