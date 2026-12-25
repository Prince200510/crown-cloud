<#
.SYNOPSIS
    Run a verified online CrownCloud SQLite + immutable objects backup with retention pruning.

.DESCRIPTION
    Invokes `crowncloud-cli run-backup` using <BaseDir>\config\crowncloud.env and prunes
    older generations beyond KeepDaily (default 7) / KeepWeekly (default 4) ONLY after the
    new backup completes with verified status.

.EXAMPLE
    .\ops\windows\backup.ps1 -Tier manual
.EXAMPLE
    .\ops\windows\backup.ps1 -BaseDir "D:\crown-cloud" -Tier daily
#>
[CmdletBinding()]
param(
    [string]$BaseDir = "",
    [ValidateSet("daily", "weekly", "pre_migration", "manual")]
    [string]$Tier = "daily",
    [int]$KeepDaily = 7,
    [int]$KeepWeekly = 4,
    [switch]$AllowSameVolumeForTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}

$envFile   = Join-Path $BaseDir "config\crowncloud.env"
$venvCli   = Join-Path $BaseDir "backend\.venv\Scripts\crowncloud-cli.exe"
$venvPy    = Join-Path $BaseDir "backend\.venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $envFile)) {
    throw "Environment file not found: $envFile"
}

$prevEnvFile = $env:CC_ENV_FILE
$env:CC_ENV_FILE = $envFile
try {
    $cliArgs = @("run-backup", "--tier", $Tier)
    if ($AllowSameVolumeForTest) {
        $cliArgs += "--allow-same-volume-for-test"
    }

    Write-Host "Running verified CrownCloud backup (tier=$Tier)..." -ForegroundColor Cyan
    if (Test-Path -LiteralPath $venvCli) {
        & $venvCli @cliArgs
    } else {
        & $venvPy -m app.cli @cliArgs
    }
    if ($LASTEXITCODE -ne 0) {
        throw "crowncloud-cli run-backup failed with exit code $LASTEXITCODE"
    }

    # Prune old snapshots only for daily/weekly tiers after verified success
    $bakRootMatch = Select-String -Path $envFile -Pattern "^\s*CC_BACKUP_ROOT\s*=\s*(.+)$" | Select-Object -First 1
    if ($null -ne $bakRootMatch) {
        $bakRoot = $bakRootMatch.Matches[0].Groups[1].Value.Trim().Trim('"')
        $keepCount = if ($Tier -eq "daily") { $KeepDaily } elseif ($Tier -eq "weekly") { $KeepWeekly } else { 0 }
        if ($keepCount -gt 0 -and -not [string]::IsNullOrWhiteSpace($bakRoot)) {
            $tierDir = Join-Path $bakRoot $Tier
            if (Test-Path -LiteralPath $tierDir) {
                $snaps = @(Get-ChildItem -LiteralPath $tierDir -Directory | Sort-Object Name -Descending)
                if ($snaps.Count -gt $keepCount) {
                    $toRemove = $snaps | Select-Object -Skip $keepCount
                    foreach ($old in $toRemove) {
                        Write-Host "Pruning old $Tier snapshot: $($old.Name)" -ForegroundColor Yellow
                        Remove-Item -LiteralPath $old.FullName -Recurse -Force
                    }
                }
            }
        }
    }

    Write-Host "CrownCloud backup ($Tier) completed and verified." -ForegroundColor Green
} finally {
    if ($null -eq $prevEnvFile) {
        Remove-Item Env:CC_ENV_FILE -ErrorAction SilentlyContinue
    } else {
        $env:CC_ENV_FILE = $prevEnvFile
    }
}
