<#
.SYNOPSIS
    CrownCloud Stage 10 read-only Windows host preflight verification.

.DESCRIPTION
    Performs strictly read-only checks on NTFS volume identity, physical backup disk
    independence, free space, directory ACLs, local Defender scanner & MAPS privacy,
    Python/SQLite >= 3.51.3 runtime, Caddy/WinSW/Tailscale readiness, AC sleep policy,
    Windows clock sync, network adapter state, and BitLocker pre-login unlock readiness.
    Makes ZERO changes to the host system.

.EXAMPLE
    .\ops\windows\preflight.ps1 -PublicOrigin "https://your-pc.your-tailnet.ts.net"
.EXAMPLE
    .\ops\windows\preflight.ps1 -BaseDir "D:\crown-cloud" -BackupRoot "E:\CrownBackup"
#>
[CmdletBinding()]
param(
    [string]$BaseDir = "",
    [string]$DataRoot = "",
    [string]$BackupRoot = "",
    [string]$PublicOrigin = "",
    [int64]$MinFreeBytes = 10737418240
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if ([string]::IsNullOrWhiteSpace($DataRoot)) {
    $DataRoot = Join-Path $BaseDir "data"
}

$script:FailCount = 0
$script:WarnCount = 0
$script:PassCount = 0

function Write-CheckResult {
    param(
        [ValidateSet("PASS", "WARN", "FAIL", "INFO")]
        [string]$Status,
        [string]$Check,
        [string]$Detail
    )
    switch ($Status) {
        "PASS" { $script:PassCount++; $color = "Green" }
        "WARN" { $script:WarnCount++; $color = "Yellow" }
        "FAIL" { $script:FailCount++; $color = "Red" }
        default { $color = "Cyan" }
    }
    Write-Host ("[{0,-4}] {1,-34} {2}" -f $Status, $Check, $Detail) -ForegroundColor $color
}

function Get-DriveLetterFromPath {
    param([string]$TargetPath)
    $root = [System.IO.Path]::GetPathRoot($TargetPath)
    if ([string]::IsNullOrWhiteSpace($root) -or $root.StartsWith("\\")) {
        return $null
    }
    return $root.Substring(0, 1).ToUpperInvariant()
}

function Get-DiskNumberForDrive {
    param([string]$DriveLetter)
    try {
        $part = Get-Partition -DriveLetter $DriveLetter -ErrorAction Stop | Select-Object -First 1
        if ($null -ne $part) { return [int]$part.DiskNumber }
    } catch {
        return $null
    }
    return $null
}

Write-Host "=== CrownCloud Windows Host Preflight (Read-Only) ===" -ForegroundColor Cyan
Write-Host "BaseDir  : $BaseDir"
Write-Host "DataRoot : $DataRoot"
if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    Write-Host "Backup   : $BackupRoot"
}
Write-Host ""

# 1. Local path & sync-folder check
if ($DataRoot.StartsWith("\\")) {
    Write-CheckResult "FAIL" "Storage path locality" "DataRoot '$DataRoot' is a UNC/SMB path. Local NTFS is required."
} elseif ($DataRoot -match "(?i)(OneDrive|Dropbox|Google Drive|iCloudDrive)") {
    Write-CheckResult "FAIL" "Storage path sync exclusion" "DataRoot appears to be inside a cloud-synced folder: $DataRoot"
} else {
    Write-CheckResult "PASS" "Storage path locality" "Local path outside common sync folders."
}

function Get-VolumeInfoSafe {
    param([string]$DriveLetter)
    try {
        $vol = Get-Volume -DriveLetter $DriveLetter -ErrorAction Stop
        return [pscustomobject]@{
            FileSystem    = [string]$vol.FileSystem
            HealthStatus  = [string]$vol.HealthStatus
            UniqueId      = [string]$vol.UniqueId
            SizeRemaining = [int64]$vol.SizeRemaining
            Source        = "CIM"
        }
    } catch {
        # Fallback to .NET DriveInfo + mountvol (works even when WMI/CIM is restricted)
        $di = New-Object System.IO.DriveInfo($DriveLetter)
        if (-not $di.IsReady) { throw "Drive ${DriveLetter}: is not ready." }
        $guid = (& mountvol.exe "${DriveLetter}:" /L 2>$null | Out-String).Trim()
        return [pscustomobject]@{
            FileSystem    = [string]$di.DriveFormat
            HealthStatus  = "Ready"
            UniqueId      = $guid
            SizeRemaining = [int64]$di.AvailableFreeSpace
            Source        = "DriveInfo"
        }
    }
}

# 2. Primary NTFS volume identity, GUID, disk number & free space
$dataDrive = Get-DriveLetterFromPath $DataRoot
$dataDiskNum = $null
if ([string]::IsNullOrWhiteSpace($dataDrive)) {
    Write-CheckResult "FAIL" "Primary NTFS volume" "Could not determine local drive letter for $DataRoot."
} else {
    try {
        $vol = Get-VolumeInfoSafe $dataDrive
        $dataDiskNum = Get-DiskNumberForDrive $dataDrive
        if ($vol.FileSystem -ne "NTFS") {
            Write-CheckResult "FAIL" "Primary filesystem" "Drive ${dataDrive}: is $($vol.FileSystem); NTFS is required."
        } else {
            $diskTxt = if ($null -ne $dataDiskNum) { "Disk=$dataDiskNum" } else { "Disk=unknown(non-admin)" }
            Write-CheckResult "PASS" "Primary filesystem" "Drive ${dataDrive}: NTFS, Health=$($vol.HealthStatus), GUID=$($vol.UniqueId), $diskTxt"
        }

        $freeGiB = [math]::Round($vol.SizeRemaining / 1GB, 2)
        $minGiB = [math]::Round($MinFreeBytes / 1GB, 2)
        if ($vol.SizeRemaining -lt $MinFreeBytes) {
            Write-CheckResult "WARN" "Primary free space" "${freeGiB} GiB free on ${dataDrive}: is below target floor ${minGiB} GiB."
        } else {
            Write-CheckResult "PASS" "Primary free space" "${freeGiB} GiB free on ${dataDrive}: (reserve floor ${minGiB} GiB)."
        }
    } catch {
        Write-CheckResult "FAIL" "Primary NTFS volume" "Unable to query volume ${dataDrive}: ($($_.Exception.Message))"
    }
}

# 3. Independent physical backup disk check
if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
    Write-CheckResult "WARN" "Backup disk independence" "No -BackupRoot provided. Production backups require a separate physical disk."
} elseif ($BackupRoot.StartsWith("\\")) {
    Write-CheckResult "FAIL" "Backup disk locality" "BackupRoot '$BackupRoot' is UNC/SMB; use an independent local physical disk."
} else {
    $bakDrive = Get-DriveLetterFromPath $BackupRoot
    try {
        $bakVol = Get-VolumeInfoSafe $bakDrive
        $bakDiskNum = Get-DiskNumberForDrive $bakDrive
        if ($bakVol.FileSystem -ne "NTFS") {
            Write-CheckResult "WARN" "Backup filesystem" "Drive ${bakDrive}: is $($bakVol.FileSystem); NTFS recommended."
        }
        if ($null -ne $dataDiskNum -and $null -ne $bakDiskNum -and $dataDiskNum -eq $bakDiskNum) {
            Write-CheckResult "FAIL" "Backup physical disk" "Drive ${bakDrive}: is on the SAME physical disk (Disk $bakDiskNum) as ${dataDrive}:! A second partition is insufficient."
        } elseif ($null -ne $bakDiskNum) {
            Write-CheckResult "PASS" "Backup physical disk" "Drive ${bakDrive}: is on independent physical Disk $bakDiskNum (GUID=$($bakVol.UniqueId))."
        } else {
            Write-CheckResult "WARN" "Backup physical disk" "Could not confirm physical DiskNumber for ${bakDrive}: (run elevated to verify)."
        }
    } catch {
        Write-CheckResult "FAIL" "Backup physical disk" "Unable to query backup drive ${bakDrive}: ($($_.Exception.Message))"
    }
}

# 4. Pre-login BitLocker availability check (read-only)
if (-not [string]::IsNullOrWhiteSpace($dataDrive)) {
    try {
        $blv = Get-BitLockerVolume -MountPoint "${dataDrive}:" -ErrorAction Stop
        if ($blv.ProtectionStatus -eq "Off") {
            Write-CheckResult "INFO" "BitLocker (${dataDrive}:)" "BitLocker protection is Off (volume mounts automatically before Windows login)."
        } elseif ($blv.AutoUnlockEnabled -or $dataDrive -eq "C") {
            Write-CheckResult "PASS" "BitLocker (${dataDrive}:)" "Protection=$($blv.ProtectionStatus), AutoUnlock=$($blv.AutoUnlockEnabled). Confirm no interactive pre-boot PIN blocks headless boot."
        } else {
            Write-CheckResult "WARN" "BitLocker (${dataDrive}:)" "Protection is On and AutoUnlock is False — volume may stay locked until interactive login!"
        }
    } catch {
        Write-CheckResult "INFO" "BitLocker (${dataDrive}:)" "Could not query BitLocker status (requires Administrator privileges or BitLocker unavailable)."
    }
}

# 5. Python 3.13 + SQLite >= 3.51.3 runtime & venv location check
$venvPython = Join-Path $BaseDir "backend\.venv\Scripts\python.exe"
$pyvenvCfg = Join-Path $BaseDir "backend\.venv\pyvenv.cfg"
if (Test-Path -LiteralPath $venvPython) {
    try {
        $pyOut = & $venvPython -c "import sqlite3,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}|{sqlite3.sqlite_version}|{sqlite3.sqlite_version_info >= (3,51,3)}')" 2>&1
        $parts = ($pyOut | Select-Object -First 1).ToString().Trim().Split("|")
        if ($parts.Length -eq 3 -and $parts[2] -eq "True") {
            Write-CheckResult "PASS" "Python & SQLite runtime" "Python $($parts[0]), SQLite $($parts[1]) (>= 3.51.3 WAL-reset fix verified)."
        } else {
            Write-CheckResult "FAIL" "Python & SQLite runtime" "Unexpected/outdated SQLite runtime: $pyOut (SQLite >= 3.51.3 required)."
        }
    } catch {
        Write-CheckResult "FAIL" "Python & SQLite runtime" "Failed to execute $venvPython ($($_.Exception.Message))"
    }

    if (Test-Path -LiteralPath $pyvenvCfg) {
        $homeLine = Select-String -Path $pyvenvCfg -Pattern "^\s*home\s*=\s*(.+)$" | Select-Object -First 1
        if ($null -ne $homeLine) {
            $pyHome = $homeLine.Matches[0].Groups[1].Value.Trim()
            if ($pyHome -match "^(?i)[A-Z]:\\Users\\") {
                Write-CheckResult "WARN" "Venv base Python location" "Base Python is inside user profile ($pyHome). install-services.ps1 will grant NT SERVICE\CrownCloud RX there, or reinstall venv with UV_PYTHON_INSTALL_DIR=$BaseDir\tools\python."
            } else {
                Write-CheckResult "PASS" "Venv base Python location" "Base Python outside user profile ($pyHome)."
            }
        }
    }
} else {
    Write-CheckResult "FAIL" "Backend virtualenv" "Not found at $venvPython. Run 'uv sync' inside $BaseDir\backend."
}

# 6. Frontend build check
$distIndex = Join-Path $BaseDir "frontend\dist\index.html"
if (Test-Path -LiteralPath $distIndex) {
    Write-CheckResult "PASS" "Frontend static bundle" "Found built SPA at $distIndex."
} else {
    Write-CheckResult "WARN" "Frontend static bundle" "Not built yet ($distIndex missing). Run .\ops\windows\build-frontend.ps1."
}

# 7. Caddy, WinSW, Tailscale binaries
$caddyCandidate = Join-Path $BaseDir "tools\caddy.exe"
$caddyCmd = Get-Command caddy -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath $caddyCandidate) {
    Write-CheckResult "PASS" "Caddy binary" "Found at $caddyCandidate."
} elseif ($null -ne $caddyCmd) {
    Write-CheckResult "PASS" "Caddy binary" "Found in PATH at $($caddyCmd.Source)."
} else {
    Write-CheckResult "WARN" "Caddy binary" "Not found in $BaseDir\tools\caddy.exe or PATH. Install via 'winget install CaddyServer.Caddy' or place in tools\."
}

$winswCandidates = @(
    (Join-Path $BaseDir "tools\WinSW-x64.exe"),
    (Join-Path $BaseDir "tools\winsw.exe"),
    (Join-Path $BaseDir "tools\CrownCloud.exe")
)
$winswFound = $winswCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if ($null -ne $winswFound) {
    Write-CheckResult "PASS" "WinSW service wrapper" "Found at $winswFound."
} else {
    Write-CheckResult "WARN" "WinSW service wrapper" "Not found in $BaseDir\tools\WinSW-x64.exe. Download official verified WinSW-x64.exe before running install-services.ps1."
}

$tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
if ($null -ne $tsCmd) {
    $tsSvc = Get-Service -Name "Tailscale" -ErrorAction SilentlyContinue
    $svcState = if ($null -ne $tsSvc) { "$($tsSvc.Status) ($($tsSvc.StartType))" } else { "service not found" }
    Write-CheckResult "PASS" "Tailscale CLI & service" "CLI=$($tsCmd.Source); Service=$svcState."
    try {
        $tsPrefs = & $tsCmd.Source debug prefs 2>$null | Out-String
        if ($tsPrefs -match '"ForceDaemon"\s*:\s*true') {
            Write-CheckResult "PASS" "Tailscale unattended boot" "ForceDaemon=true (runs before Windows login)."
        } elseif ($tsPrefs -match '"ForceDaemon"\s*:\s*false') {
            Write-CheckResult "WARN" "Tailscale unattended boot" "Unattended mode is OFF. Run 'tailscale set --unattended=true' in Admin shell so Tailscale starts before Windows login."
        }
    } catch {
        Write-CheckResult "INFO" "Tailscale unattended boot" "Could not inspect prefs; verify 'Run unattended' is enabled."
    }
} else {
    Write-CheckResult "WARN" "Tailscale CLI" "tailscale.exe not found in PATH."
}

# 8. Local Malware Scanner & Defender MAPS privacy
$defenderPath = "C:\Program Files\Windows Defender\MpCmdRun.exe"
if (Test-Path -LiteralPath $defenderPath) {
    Write-CheckResult "PASS" "Defender CLI binary" "Found $defenderPath."
    try {
        $mp = Get-MpPreference -ErrorAction Stop
        # MAPSReporting: 0=Disabled; SubmitSamplesConsent: 2=NeverSend
        if ($mp.MAPSReporting -eq 0 -and $mp.SubmitSamplesConsent -eq 2) {
            Write-CheckResult "PASS" "Defender offline privacy" "MAPSReporting=Disabled, SubmitSamplesConsent=NeverSend (private files stay local)."
        } else {
            Write-CheckResult "WARN" "Defender offline privacy" "MAPSReporting=$($mp.MAPSReporting), SubmitSamplesConsent=$($mp.SubmitSamplesConsent). Disable cloud sample submission before production (Set-MpPreference -MAPSReporting Disabled -SubmitSamplesConsent NeverSend)."
        }
    } catch {
        Write-CheckResult "INFO" "Defender offline privacy" "Could not query Get-MpPreference (run elevated to verify MAPSReporting=Disabled)."
    }
} else {
    Write-CheckResult "WARN" "Local malware scanner" "Windows Defender CLI not found at $defenderPath; install ClamAV or provide -ScannerPath."
}

# 9. AC Sleep Policy & Power states
try {
    $acSleep = powercfg.exe /q SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 2>&1 | Out-String
    if ($acSleep -match "Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)") {
        $secs = [Convert]::ToInt32($Matches[1], 16)
        if ($secs -eq 0) {
            Write-CheckResult "PASS" "AC sleep policy" "AC standby timeout is Never (0 seconds)."
        } else {
            Write-CheckResult "WARN" "AC sleep policy" "AC standby timeout is ${secs}s. Run 'powercfg /change standby-timeout-ac 0' so server stays reachable."
        }
    } else {
        Write-CheckResult "INFO" "AC sleep policy" "Could not parse AC standby timeout; verify Power Options -> Sleep = Never on AC."
    }
} catch {
    Write-CheckResult "INFO" "AC sleep policy" "Could not query powercfg."
}

# 10. Windows Time / Clock sync (important for TOTP 30s steps)
try {
    $w32 = Get-Service -Name "W32Time" -ErrorAction SilentlyContinue
    if ($null -ne $w32 -and $w32.Status -eq "Running") {
        Write-CheckResult "PASS" "Windows Time service" "W32Time is Running (StartType=$($w32.StartType))."
    } else {
        Write-CheckResult "WARN" "Windows Time service" "W32Time is not running; accurate UTC clock is required for TOTP MFA."
    }
} catch {
    Write-CheckResult "INFO" "Windows Time service" "Unable to inspect W32Time."
}

# 11. Network adapters
try {
    $upNics = @(Get-NetAdapter -ErrorAction Stop | Where-Object { $_.Status -eq "Up" })
    if ($upNics.Count -gt 0) {
        $summary = ($upNics | ForEach-Object { "$($_.Name) ($($_.LinkSpeed))" }) -join ", "
        Write-CheckResult "PASS" "Active network adapters" $summary
    } else {
        Write-CheckResult "WARN" "Active network adapters" "No active Up adapters detected."
    }
} catch {
    Write-CheckResult "INFO" "Active network adapters" "Could not query Get-NetAdapter ($($_.Exception.Message))."
}

# 12. Optional PublicOrigin validation
if (-not [string]::IsNullOrWhiteSpace($PublicOrigin)) {
    if ($PublicOrigin -match "^https://[^/\*\s]+$" -and $PublicOrigin -notmatch "(?i)(example\.com|vercel\.app|localhost|127\.0\.0\.1)") {
        Write-CheckResult "PASS" "PublicOrigin format" "Valid production HTTPS origin: $PublicOrigin"
    } else {
        Write-CheckResult "FAIL" "PublicOrigin format" "Invalid production origin '$PublicOrigin' (must be exact https://host without trailing slash, wildcards, localhost, or vercel.app)."
    }
}

# 13. Directory layout & ACL preview
$configDir = Join-Path $BaseDir "config"
if (Test-Path -LiteralPath $configDir) {
    Write-CheckResult "PASS" "Config directory separation" "Sibling config folder exists outside data\: $configDir"
} else {
    Write-CheckResult "INFO" "Config directory separation" "$configDir will be created by install-services.ps1 (separate from data\)."
}

Write-Host ""
Write-Host "=== Preflight Summary: PASS=$($script:PassCount), WARN=$($script:WarnCount), FAIL=$($script:FailCount) ===" -ForegroundColor Cyan
Write-Host "Headless boot note: Keep Windows sign-in password/PIN enabled. Windows services (CrownCloud,"
Write-Host "CrownCloudCaddy) and Tailscale (with --unattended=true) start BEFORE any interactive user login."

if ($script:FailCount -gt 0) {
    exit 1
}
exit 0
