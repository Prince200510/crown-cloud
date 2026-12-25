<#
.SYNOPSIS
    Clean rollback / uninstall for CrownCloud Windows services (strictly preserves all data & keys).

.DESCRIPTION
    Stops and removes CrownCloudCaddy and CrownCloud Windows services and the optional
    CrownCloudNightlyBackup scheduled task. Optionally resets Tailscale serve/funnel routes.
    NEVER deletes <BaseDir>\data\, <BaseDir>\config\, <BaseDir>\logs\, or backup snapshots.

.EXAMPLE
    .\ops\windows\uninstall-services.ps1
.EXAMPLE
    .\ops\windows\uninstall-services.ps1 -ResetTailscale
#>
[CmdletBinding()]
param(
    [string]$BaseDir = "",
    [switch]$ResetTailscale
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "This script must be run in an Elevated (Administrator) PowerShell window."
}

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
$toolsDir = Join-Path $BaseDir "tools"

if ($ResetTailscale) {
    $tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($null -ne $tsCmd) {
        Write-Host "Resetting Tailscale serve/funnel routes..." -ForegroundColor Cyan
        & $tsCmd.Source serve reset 2>$null | Out-Null
        & $tsCmd.Source funnel reset 2>$null | Out-Null
    }
}

foreach ($entry in @(
    @{ Name = "CrownCloudCaddy"; Exe = (Join-Path $toolsDir "CrownCloudCaddy.exe") },
    @{ Name = "CrownCloud";      Exe = (Join-Path $toolsDir "CrownCloud.exe") }
)) {
    $svc = Get-Service -Name $entry.Name -ErrorAction SilentlyContinue
    if ($null -eq $svc) {
        Write-Host "Service $($entry.Name) is not installed (already removed)." -ForegroundColor Yellow
        continue
    }
    if ($svc.Status -ne "Stopped") {
        Write-Host "Stopping $($entry.Name)..." -ForegroundColor Cyan
        Stop-Service -Name $entry.Name -Force -ErrorAction SilentlyContinue
        $svc.WaitForStatus("Stopped", [TimeSpan]::FromSeconds(25))
    }
    Write-Host "Uninstalling $($entry.Name)..." -ForegroundColor Cyan
    if (Test-Path -LiteralPath $entry.Exe) {
        & $entry.Exe uninstall | Out-Null
    } else {
        & sc.exe delete $entry.Name | Out-Null
    }
    Write-Host "Removed service $($entry.Name)." -ForegroundColor Green
}

$task = Get-ScheduledTask -TaskName "CrownCloudNightlyBackup" -ErrorAction SilentlyContinue
if ($null -ne $task) {
    Unregister-ScheduledTask -TaskName "CrownCloudNightlyBackup" -Confirm:$false
    Write-Host "Removed scheduled task CrownCloudNightlyBackup." -ForegroundColor Green
}

Write-Host ""
Write-Host "Uninstall complete. Preserved untouched:" -ForegroundColor Green
Write-Host "  Data   : $(Join-Path $BaseDir 'data')"
Write-Host "  Config : $(Join-Path $BaseDir 'config')"
Write-Host "  Logs   : $(Join-Path $BaseDir 'logs')"
