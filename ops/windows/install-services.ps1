<#
.SYNOPSIS
    Idempotent Windows boot-autostart installer for CrownCloud (API + Caddy UI + Tailscale).

.DESCRIPTION
    Configures CrownCloud to run automatically on Windows boot BEFORE any user logs in,
    storing all runtime config, data, logs, and tools cleanly under -BaseDir (defaults to
    the repository root, e.g. D:\crown-cloud):
      - <BaseDir>\config\   : crowncloud.env, keyring.json, Caddyfile (Read-Only for services)
      - <BaseDir>\data\     : state\, staging\, objects\ (Read/Write ONLY for CrownCloud API)
      - <BaseDir>\logs\     : backend\, caddy\, caddy-state\, services\, backend-tmp\
      - <BaseDir>\tools\    : WinSW service wrappers (CrownCloud.exe, CrownCloudCaddy.exe)

    Installs TWO separate least-privilege Windows services via WinSW:
      1. CrownCloud      (NT SERVICE\CrownCloud)      -> FastAPI/Uvicorn on 127.0.0.1:8765
      2. CrownCloudCaddy (NT SERVICE\CrownCloudCaddy) -> Caddy on 127.0.0.1:8080 serving
         frontend\dist at / and proxying /api/* to 127.0.0.1:8765 (ZERO access to data\)

    Keeps public/remote Tailscale routing unchanged unless -ExposureMode serve or funnel
    is explicitly passed.

.EXAMPLE
    # Private tailnet HTTPS (devices signed into your Tailscale account):
    .\ops\windows\install-services.ps1 -PublicOrigin "https://your-pc.your-tailnet.ts.net" -ExposureMode serve

.EXAMPLE
    # Public HTTPS via Tailscale Funnel (reachable from any browser without Tailscale client):
    .\ops\windows\install-services.ps1 -PublicOrigin "https://your-pc.your-tailnet.ts.net" -ExposureMode funnel
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PublicOrigin,

    [string]$BaseDir = "",

    [ValidateSet("none", "serve", "funnel")]
    [string]$ExposureMode = "none",

    [ValidateSet("production", "development")]
    [string]$EnvMode = "production",

    [int]$UiPort = 8080,
    [int]$ApiPort = 8765,
    [int]$ReadinessPort = 20241,

    [string]$WinSWPath = "",
    [string]$CaddyPath = "",
    [string]$ScannerPath = "C:\Program Files\Windows Defender\MpCmdRun.exe",
    [string]$BackupRoot = "",
    [int64]$MinFreeBytes = 10737418240,

    [switch]$ForceEnv,
    [switch]$SkipFrontendBuild,
    [switch]$SkipAclLockdown,
    [switch]$SkipPowerPolicy,
    [switch]$SkipScheduledBackup
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# --- 1. Require Administrator privileges ---
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "This script must be run in an Elevated (Administrator) PowerShell window."
}

# --- 2. Resolve paths and validate PublicOrigin ---
if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
$BaseDir = $BaseDir.TrimEnd("\")

$PublicOrigin = $PublicOrigin.Trim().TrimEnd("/")
if ($PublicOrigin -notmatch "^https://[^/\*\s]+$") {
    throw "PublicOrigin must be an exact https:// origin with no trailing slash or wildcards (e.g., https://my-pc.my-tailnet.ts.net)."
}
$originUri = [System.Uri]$PublicOrigin
$apiHost = if ($originUri.IsDefaultPort) { $originUri.Host } else { "$($originUri.Host):$($originUri.Port)" }

if ($EnvMode -eq "production") {
    if ($originUri.Host -match "(?i)(example\.com|vercel\.app|^localhost$|^127\.0\.0\.1$)") {
        throw "Production PublicOrigin rejects placeholder, localhost, and *.vercel.app domains."
    }
}

$backendDir    = Join-Path $BaseDir "backend"
$frontendDir   = Join-Path $BaseDir "frontend"
$frontendDist  = Join-Path $frontendDir "dist"
$configDir     = Join-Path $BaseDir "config"
$dataDir       = Join-Path $BaseDir "data"
$logsDir       = Join-Path $BaseDir "logs"
$backendLogDir = Join-Path $logsDir "backend"
$backendTmpDir = Join-Path $logsDir "backend-tmp"
$svcLogDir     = Join-Path $logsDir "services"
$caddyLogDir   = Join-Path $logsDir "caddy"
$caddyStateDir = Join-Path $logsDir "caddy-state"
$toolsDir      = Join-Path $BaseDir "tools"

$envFile       = Join-Path $configDir "crowncloud.env"
$keyFile       = Join-Path $configDir "keyring.json"
$caddyFile     = Join-Path $configDir "Caddyfile"
$venvPython    = Join-Path $backendDir ".venv\Scripts\python.exe"
$venvCli       = Join-Path $backendDir ".venv\Scripts\crowncloud-cli.exe"

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Backend Python venv not found at $venvPython. Run 'uv sync' inside $backendDir first."
}

# --- 3. Locate WinSW and Caddy binaries ---
if ([string]::IsNullOrWhiteSpace($WinSWPath)) {
    $candidates = @(
        (Join-Path $toolsDir "WinSW-x64.exe"),
        (Join-Path $toolsDir "winsw.exe")
    )
    $WinSWPath = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ([string]::IsNullOrWhiteSpace($WinSWPath)) {
        $cmd = Get-Command winsw -ErrorAction SilentlyContinue
        if ($null -ne $cmd) { $WinSWPath = $cmd.Source }
    }
}
if ([string]::IsNullOrWhiteSpace($WinSWPath) -or -not (Test-Path -LiteralPath $WinSWPath)) {
    throw @"
WinSW binary not found!
Download the official signed WinSW-x64.exe from https://github.com/winsw/winsw/releases
verify its SHA-256 checksum, and save it to:
  $toolsDir\WinSW-x64.exe
Then re-run this script.
"@
}

if ([string]::IsNullOrWhiteSpace($CaddyPath)) {
    $cCandidates = @(
        (Join-Path $toolsDir "caddy.exe"),
        "C:\Program Files\Caddy\caddy.exe"
    )
    $CaddyPath = $cCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ([string]::IsNullOrWhiteSpace($CaddyPath)) {
        $cCmd = Get-Command caddy -ErrorAction SilentlyContinue
        if ($null -ne $cCmd) { $CaddyPath = $cCmd.Source }
    }
}
if ([string]::IsNullOrWhiteSpace($CaddyPath) -or -not (Test-Path -LiteralPath $CaddyPath)) {
    throw @"
Caddy binary not found!
Install Caddy via:
  winget install CaddyServer.Caddy
or place caddy.exe in:
  $toolsDir\caddy.exe
Then re-run this script.
"@
}

# --- 4. Verify local NTFS volume & compute Volume GUID ---
$driveLetter = [System.IO.Path]::GetPathRoot($dataDir).Substring(0, 1).ToUpperInvariant()
try {
    $vol = Get-Volume -DriveLetter $driveLetter -ErrorAction Stop
    $volFs = [string]$vol.FileSystem
    $volumeGuid = [string]$vol.UniqueId
    $volFree = [int64]$vol.SizeRemaining
} catch {
    $di = New-Object System.IO.DriveInfo($driveLetter)
    $volFs = [string]$di.DriveFormat
    $volumeGuid = (& mountvol.exe "${driveLetter}:" /L 2>$null | Out-String).Trim()
    $volFree = [int64]$di.AvailableFreeSpace
}
if ($volFs -ne "NTFS") {
    throw "Storage drive ${driveLetter}: uses $volFs. Local NTFS is required."
}
if ([string]::IsNullOrWhiteSpace($volumeGuid)) {
    throw "Could not determine NTFS Volume GUID for drive ${driveLetter}:."
}

# Adjust MinFreeBytes sensibly if user's test volume is small (never below 1 GiB in prod)
$effectiveMinFree = $MinFreeBytes
if ($volFree -lt ($MinFreeBytes * 2) -and $volFree -gt 3GB) {
    $effectiveMinFree = 2147483648 # 2 GiB
    Write-Warning "Free space on ${driveLetter}: is $([math]::Round($volFree / 1GB, 2)) GiB; setting CC_MIN_FREE_BYTES to 2 GiB."
}
if ($EnvMode -eq "production" -and $effectiveMinFree -lt 1073741824) {
    $effectiveMinFree = 1073741824
}

# Verify optional backup disk independence
$backupVolumeGuid = ""
if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    $bakDrive = [System.IO.Path]::GetPathRoot($BackupRoot).Substring(0, 1).ToUpperInvariant()
    $dataDisk = (Get-Partition -DriveLetter $driveLetter -ErrorAction Stop | Select-Object -First 1).DiskNumber
    $bakDisk  = (Get-Partition -DriveLetter $bakDrive -ErrorAction Stop | Select-Object -First 1).DiskNumber
    if ($dataDisk -eq $bakDisk) {
        throw "BackupRoot ($BackupRoot) is on the SAME physical disk (Disk $dataDisk) as DataRoot ($dataDir). Use a separate physical drive."
    }
    $backupVolumeGuid = (Get-Volume -DriveLetter $bakDrive -ErrorAction Stop).UniqueId
}

# --- 5. Create separated directories under BaseDir ---
Write-Host "[1/8] Creating separated directories under $BaseDir ..." -ForegroundColor Cyan
foreach ($d in @($configDir, $dataDir, $logsDir, $backendLogDir, $backendTmpDir, $svcLogDir, $caddyLogDir, $caddyStateDir, $toolsDir)) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}

# --- 6. Build frontend SPA into frontend\dist (same-origin /api/v1) ---
if (-not $SkipFrontendBuild) {
    Write-Host "[2/8] Building frontend SPA (VITE_API_BASE_URL=/api/v1) ..." -ForegroundColor Cyan
    & (Join-Path $PSScriptRoot "build-frontend.ps1") -BaseDir $BaseDir -ApiBaseUrl "/api/v1"
} elseif (-not (Test-Path -LiteralPath (Join-Path $frontendDist "index.html"))) {
    throw "Frontend build skipped, but $frontendDist\index.html does not exist!"
} else {
    Write-Host "[2/8] Using existing frontend bundle at $frontendDist" -ForegroundColor Cyan
}

# --- 7. Generate or preserve config\crowncloud.env (never silently overwrite!) ---
Write-Host "[3/8] Preparing $envFile ..." -ForegroundColor Cyan

# If user previously initialized store using backend\.env, preserve existing keyring.json!
$legacyEnv = Join-Path $backendDir ".env"
if (-not (Test-Path -LiteralPath $keyFile) -and (Test-Path -LiteralPath $legacyEnv)) {
    $legacyKeyMatch = Select-String -Path $legacyEnv -Pattern "^\s*CC_KEY_FILE\s*=\s*(.+)$" | Select-Object -First 1
    if ($null -ne $legacyKeyMatch) {
        $legacyKeyPath = $legacyKeyMatch.Matches[0].Groups[1].Value.Trim().Trim('"')
        if ((Test-Path -LiteralPath $legacyKeyPath) -and ($legacyKeyPath -ne $keyFile)) {
            Copy-Item -LiteralPath $legacyKeyPath -Destination $keyFile
            Write-Host "  Copied existing key ring from $legacyKeyPath -> $keyFile (preserving existing store keys)." -ForegroundColor Yellow
        }
    }
}

$scannerKind = "disabled_for_dev"
$effectiveScannerPath = ""
if ($EnvMode -eq "production") {
    if (-not (Test-Path -LiteralPath $ScannerPath)) {
        throw "Production mode requires a local malware scanner binary. Not found: $ScannerPath"
    }
    $effectiveScannerPath = $ScannerPath
    $scannerKind = if ($ScannerPath -match "(?i)mpcmdrun") { "defender" } elseif ($ScannerPath -match "(?i)clam") { "clamav" } else { "command" }
} elseif (Test-Path -LiteralPath $ScannerPath) {
    $effectiveScannerPath = $ScannerPath
    $scannerKind = if ($ScannerPath -match "(?i)mpcmdrun") { "defender" } else { "auto" }
}

if (-not (Test-Path -LiteralPath $envFile) -or $ForceEnv) {
    $envLines = @(
        "# Generated by ops\windows\install-services.ps1 — DO NOT COMMIT TO GIT",
        "CC_ENV=$EnvMode",
        "CC_UI_ORIGIN=$PublicOrigin",
        "CC_API_HOST=$apiHost",
        "CC_BIND_HOST=127.0.0.1",
        "CC_PORT=$ApiPort",
        "CC_VOLUME_GUID=$volumeGuid",
        "CC_STORAGE_ROOT=$dataDir",
        "CC_DB_PATH=$(Join-Path $dataDir 'state\crowncloud.db')",
        "CC_KEY_FILE=$keyFile",
        "CC_LOG_DIR=$backendLogDir",
        "CC_CHUNK_BYTES=8388608",
        "CC_MAX_FILE_BYTES=10737418240",
        "CC_MIN_FREE_BYTES=$effectiveMinFree",
        "CC_MAX_CONCURRENT_UPLOADS_PER_USER=4",
        "CC_UPLOAD_TTL_SECONDS=86400",
        "CC_SESSION_IDLE_SECONDS=1800",
        "CC_SESSION_MAX_SECONDS=43200",
        "CC_REAUTH_WINDOW_SECONDS=300",
        "CC_TRUSTED_PROXY_IPS=127.0.0.1,::1",
        "CC_SCANNER_KIND=$scannerKind",
        "CC_SCANNER_PATH=$effectiveScannerPath",
        "CC_SCAN_TIMEOUT_SECONDS=120",
        "CC_TUNNEL_METRICS_URL=http://127.0.0.1:$ReadinessPort/ready",
        "CC_BACKUP_ROOT=$BackupRoot",
        "CC_BACKUP_VOLUME_GUID=$backupVolumeGuid"
    )
    [System.IO.File]::WriteAllLines($envFile, $envLines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  Wrote $envFile" -ForegroundColor Green
} else {
    Write-Host "  Preserving existing $envFile (pass -ForceEnv to regenerate)." -ForegroundColor Yellow
}

# --- 8. Initialize store ONLY if empty; otherwise verify existing store ---
Write-Host "[4/8] Checking CrownCloud data store under $dataDir ..." -ForegroundColor Cyan
$prevEnvFile = $env:CC_ENV_FILE
$env:CC_ENV_FILE = $envFile
try {
    $dbPath = Join-Path $dataDir "state\crowncloud.db"
    $sentinelPath = Join-Path $dataDir "state\sentinel.json"
    if (-not (Test-Path -LiteralPath $dbPath) -and -not (Test-Path -LiteralPath $sentinelPath)) {
        Write-Host "  Store not initialized yet — running 'crowncloud-cli init-store'..." -ForegroundColor Cyan
        if (Test-Path -LiteralPath $venvCli) {
            & $venvCli init-store
        } else {
            & $venvPython -m app.cli init-store
        }
        if ($LASTEXITCODE -ne 0) { throw "crowncloud-cli init-store failed with exit code $LASTEXITCODE" }
        Write-Host "  NOTE: Run 'crowncloud-cli bootstrap-admin' interactively to create your first admin account." -ForegroundColor Yellow
    } else {
        Write-Host "  Existing store detected — running 'crowncloud-cli check-store'..." -ForegroundColor Cyan
        if (Test-Path -LiteralPath $venvCli) {
            & $venvCli check-store
        } else {
            & $venvPython -m app.cli check-store
        }
        if ($LASTEXITCODE -ne 0) {
            throw "crowncloud-cli check-store failed! Check $envFile matches your existing store volume/keys."
        }
    }
} finally {
    if ($null -eq $prevEnvFile) {
        Remove-Item Env:CC_ENV_FILE -ErrorAction SilentlyContinue
    } else {
        $env:CC_ENV_FILE = $prevEnvFile
    }
}

# --- 9. Render and validate Caddyfile ---
Write-Host "[5/8] Rendering and validating $caddyFile ..." -ForegroundColor Cyan
$caddyTemplate = Get-Content -LiteralPath (Join-Path $PSScriptRoot "Caddyfile.example") -Raw -Encoding UTF8
$caddyDistEscaped = $frontendDist.Replace("\", "/")
$caddyRendered = $caddyTemplate.
    Replace("{{UI_PORT}}", "$UiPort").
    Replace("{{API_PORT}}", "$ApiPort").
    Replace("{{READINESS_PORT}}", "$ReadinessPort").
    Replace("{{API_HOST}}", $apiHost).
    Replace("{{FRONTEND_DIST}}", $caddyDistEscaped)
[System.IO.File]::WriteAllText($caddyFile, $caddyRendered, (New-Object System.Text.UTF8Encoding($false)))

& $CaddyPath validate --config $caddyFile --adapter caddyfile
if ($LASTEXITCODE -ne 0) {
    throw "Caddyfile validation failed!"
}

# --- 10. Install / refresh WinSW Windows Services (CrownCloud + CrownCloudCaddy) ---
Write-Host "[6/8] Installing boot-autostart Windows services (CrownCloud & CrownCloudCaddy) ..." -ForegroundColor Cyan

function Stop-And-Remove-WinSWService {
    param([string]$ServiceName, [string]$WrapperExe)
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($null -ne $svc) {
        if ($svc.Status -ne "Stopped") {
            Write-Host "  Stopping existing service $ServiceName ..."
            Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
            $svc.WaitForStatus("Stopped", [TimeSpan]::FromSeconds(25))
        }
        if (Test-Path -LiteralPath $WrapperExe) {
            & $WrapperExe uninstall | Out-Null
        } else {
            & sc.exe delete $ServiceName | Out-Null
        }
        Start-Sleep -Seconds 2
    }
}

$apiWrapperExe   = Join-Path $toolsDir "CrownCloud.exe"
$apiWrapperXml   = Join-Path $toolsDir "CrownCloud.xml"
$caddyWrapperExe = Join-Path $toolsDir "CrownCloudCaddy.exe"
$caddyWrapperXml = Join-Path $toolsDir "CrownCloudCaddy.xml"

# Stop reverse proxy first, then API
Stop-And-Remove-WinSWService -ServiceName "CrownCloudCaddy" -WrapperExe $caddyWrapperExe
Stop-And-Remove-WinSWService -ServiceName "CrownCloud" -WrapperExe $apiWrapperExe

Copy-Item -LiteralPath $WinSWPath -Destination $apiWrapperExe -Force
Copy-Item -LiteralPath $WinSWPath -Destination $caddyWrapperExe -Force

# Render CrownCloud.xml
$apiXmlTemplate = Get-Content -LiteralPath (Join-Path $PSScriptRoot "CrownCloud.xml.example") -Raw -Encoding UTF8
$apiXml = $apiXmlTemplate.
    Replace("{{PYTHON_EXE}}", $venvPython).
    Replace("{{API_PORT}}", "$ApiPort").
    Replace("{{BACKEND_DIR}}", $backendDir).
    Replace("{{ENV_FILE}}", $envFile).
    Replace("{{SERVICE_TEMP_DIR}}", $backendTmpDir).
    Replace("{{SERVICE_LOG_DIR}}", $svcLogDir)
[System.IO.File]::WriteAllText($apiWrapperXml, $apiXml, (New-Object System.Text.UTF8Encoding($false)))

# Render CrownCloudCaddy.xml
$caddyXmlTemplate = Get-Content -LiteralPath (Join-Path $PSScriptRoot "CrownCloudCaddy.xml.example") -Raw -Encoding UTF8
$caddyXml = $caddyXmlTemplate.
    Replace("{{CADDY_EXE}}", $CaddyPath).
    Replace("{{CADDYFILE}}", $caddyFile).
    Replace("{{CONFIG_DIR}}", $configDir).
    Replace("{{CADDY_STATE_DIR}}", $caddyStateDir).
    Replace("{{CADDY_LOG_DIR}}", $caddyLogDir)
[System.IO.File]::WriteAllText($caddyWrapperXml, $caddyXml, (New-Object System.Text.UTF8Encoding($false)))

# Install services and enforce least-privilege virtual service accounts + unrestricted service SIDs
& $apiWrapperExe install
if ($LASTEXITCODE -ne 0) { throw "Failed to install CrownCloud Windows service." }
& sc.exe config CrownCloud obj= "NT SERVICE\CrownCloud" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Failed to assign NT SERVICE\CrownCloud identity." }
& sc.exe sidtype CrownCloud unrestricted | Out-Null

& $caddyWrapperExe install
if ($LASTEXITCODE -ne 0) { throw "Failed to install CrownCloudCaddy Windows service." }
& sc.exe config CrownCloudCaddy obj= "NT SERVICE\CrownCloudCaddy" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Failed to assign NT SERVICE\CrownCloudCaddy identity." }
& sc.exe sidtype CrownCloudCaddy unrestricted | Out-Null

# --- 11. Apply least-privilege NTFS ACLs ---
if (-not $SkipAclLockdown) {
    Write-Host "[7/8] Applying least-privilege NTFS ACLs for service accounts ..." -ForegroundColor Cyan

    # Resolve base Python directory from pyvenv.cfg so NT SERVICE\CrownCloud can load python313.dll
    $pyvenvCfg = Join-Path $backendDir ".venv\pyvenv.cfg"
    if (Test-Path -LiteralPath $pyvenvCfg) {
        $homeMatch = Select-String -Path $pyvenvCfg -Pattern "^\s*home\s*=\s*(.+)$" | Select-Object -First 1
        if ($null -ne $homeMatch) {
            $pyHome = $homeMatch.Matches[0].Groups[1].Value.Trim()
            if (Test-Path -LiteralPath $pyHome) {
                & icacls $pyHome /grant "NT SERVICE\CrownCloud:(OI)(CI)RX" /T /Q | Out-Null
            }
        }
    }

    # CrownCloud API service rights:
    # - RX on backend\ and tools\
    # - Read-Only on config\crowncloud.env & config\keyring.json (NO write on config\!)
    # - Modify on data\, logs\backend\, logs\backend-tmp\, logs\services\
    & icacls $backendDir    /grant "NT SERVICE\CrownCloud:(OI)(CI)RX" /Q | Out-Null
    & icacls $toolsDir      /grant "NT SERVICE\CrownCloud:(OI)(CI)RX" /Q | Out-Null
    & icacls $configDir     /grant "NT SERVICE\CrownCloud:(NP)RX" /Q | Out-Null
    & icacls $envFile       /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" "NT SERVICE\CrownCloud:R" /Q | Out-Null
    if (Test-Path -LiteralPath $keyFile) {
        & icacls $keyFile   /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" "NT SERVICE\CrownCloud:R" /Q | Out-Null
    }
    & icacls $dataDir       /inheritance:r /grant:r "Administrators:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "NT SERVICE\CrownCloud:(OI)(CI)M" /Q | Out-Null
    & icacls $backendLogDir /grant "NT SERVICE\CrownCloud:(OI)(CI)M" /Q | Out-Null
    & icacls $backendTmpDir /grant "NT SERVICE\CrownCloud:(OI)(CI)M" /Q | Out-Null
    & icacls $svcLogDir     /grant "NT SERVICE\CrownCloud:(OI)(CI)M" /Q | Out-Null

    # CrownCloudCaddy service rights (ZERO access to data\, keyring.json, or crowncloud.env!):
    & icacls $toolsDir      /grant "NT SERVICE\CrownCloudCaddy:(OI)(CI)RX" /Q | Out-Null
    & icacls $configDir     /grant "NT SERVICE\CrownCloudCaddy:(NP)RX" /Q | Out-Null
    & icacls $caddyFile     /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" "NT SERVICE\CrownCloudCaddy:R" /Q | Out-Null
    & icacls $frontendDist  /grant "NT SERVICE\CrownCloudCaddy:(OI)(CI)RX" /Q | Out-Null
    & icacls $caddyLogDir   /grant "NT SERVICE\CrownCloudCaddy:(OI)(CI)M" /Q | Out-Null
    & icacls $caddyStateDir /grant "NT SERVICE\CrownCloudCaddy:(OI)(CI)M" /Q | Out-Null

    # Also allow Caddy service to execute caddy.exe if it lives outside tools\
    $caddyParent = Split-Path -Parent $CaddyPath
    if (-not [string]::IsNullOrWhiteSpace($caddyParent) -and (Test-Path -LiteralPath $caddyParent)) {
        & icacls $caddyParent /grant "NT SERVICE\CrownCloudCaddy:(OI)(CI)RX" /Q | Out-Null
    }
} else {
    Write-Warning "[7/8] Skipping ACL lockdown (-SkipAclLockdown specified)."
}

# --- 12. AC Power Policy (prevent idle sleep) ---
if (-not $SkipPowerPolicy) {
    & powercfg.exe /change standby-timeout-ac 0 | Out-Null
    & powercfg.exe /change hibernate-timeout-ac 0 | Out-Null
}

# --- 13. Start both Windows services ---
Write-Host "[8/8] Starting Windows services and configuring optional routing/backups ..." -ForegroundColor Cyan
Start-Service -Name "CrownCloud"
Start-Sleep -Seconds 3
Start-Service -Name "CrownCloudCaddy"
Start-Sleep -Seconds 2

# --- 14. Optional Tailscale boot-persistent Serve / Funnel configuration ---
if ($ExposureMode -ne "none") {
    $tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($null -eq $tsCmd) {
        throw "ExposureMode=$ExposureMode requested, but tailscale.exe was not found in PATH."
    }
    Write-Host "  Enabling Tailscale unattended server mode (starts before Windows login)..." -ForegroundColor Cyan
    & $tsCmd.Source set --unattended=true
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "tailscale set --unattended=true returned $LASTEXITCODE; enable 'Preferences -> Run unattended' in Tailscale tray."
    }

    # Clear previous direct-to-8765 routes so traffic cleanly goes to Caddy on 127.0.0.1:$UiPort
    & $tsCmd.Source serve reset 2>$null | Out-Null
    & $tsCmd.Source funnel reset 2>$null | Out-Null

    if ($ExposureMode -eq "serve") {
        Write-Host "  Configuring persistent Tailscale Serve (tailnet-only HTTPS) -> http://127.0.0.1:$UiPort ..." -ForegroundColor Cyan
        & $tsCmd.Source serve --bg "http://127.0.0.1:$UiPort"
    } elseif ($ExposureMode -eq "funnel") {
        Write-Host "  Configuring persistent Tailscale Funnel (public HTTPS) -> http://127.0.0.1:$UiPort ..." -ForegroundColor Cyan
        & $tsCmd.Source funnel --bg "http://127.0.0.1:$UiPort"
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to configure tailscale $ExposureMode --bg http://127.0.0.1:$UiPort"
    }
} else {
    Write-Host "  Tailscale routing left unchanged (-ExposureMode none). Pass -ExposureMode serve (or funnel) when ready." -ForegroundColor Yellow
}

# --- 15. Optional nightly backup Scheduled Task (only when independent BackupRoot configured) ---
if (-not $SkipScheduledBackup -and -not [string]::IsNullOrWhiteSpace($BackupRoot)) {
    $backupScript = Join-Path $PSScriptRoot "backup.ps1"
    $taskAction = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$backupScript`" -BaseDir `"$BaseDir`" -Tier daily"
    $taskTrigger = New-ScheduledTaskTrigger -Daily -At 3:00AM
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    $taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)
    Register-ScheduledTask -TaskName "CrownCloudNightlyBackup" -Action $taskAction -Trigger $taskTrigger -Principal $taskPrincipal -Settings $taskSettings -Force | Out-Null
    Write-Host "  Registered scheduled task 'CrownCloudNightlyBackup' (03:00 daily -> $BackupRoot)." -ForegroundColor Green
}

Write-Host ""
Write-Host "Installation complete! Running local service verification..." -ForegroundColor Green
& (Join-Path $PSScriptRoot "verify-services.ps1") -BaseDir $BaseDir -UiPort $UiPort -ApiPort $ApiPort -ReadinessPort $ReadinessPort
