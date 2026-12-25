<#
.SYNOPSIS
    Verify CrownCloud Windows services, loopback bindings, Caddy UI routing, and API security headers.

.EXAMPLE
    .\ops\windows\verify-services.ps1
.EXAMPLE
    .\ops\windows\verify-services.ps1 -BaseDir "D:\crown-cloud"
#>
[CmdletBinding()]
param(
    [string]$BaseDir = "",
    [int]$UiPort = 8080,
    [int]$ApiPort = 8765,
    [int]$ReadinessPort = 20241
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}

$script:Failures = 0

function Check-Assert {
    param([bool]$Condition, [string]$Label, [string]$OkMsg, [string]$FailMsg)
    if ($Condition) {
        Write-Host ("[PASS] {0,-34} {1}" -f $Label, $OkMsg) -ForegroundColor Green
    } else {
        $script:Failures++
        Write-Host ("[FAIL] {0,-34} {1}" -f $Label, $FailMsg) -ForegroundColor Red
    }
}

function Invoke-RawHttp {
    param([string]$Url)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -MaximumRedirection 0 -TimeoutSec 5 -ErrorAction Stop
        return [pscustomobject]@{
            StatusCode = [int]$resp.StatusCode
            Headers    = $resp.Headers
            Content    = [string]$resp.Content
        }
    } catch [System.Net.WebException] {
        $webResp = $_.Exception.Response
        if ($null -eq $webResp) {
            return [pscustomobject]@{ StatusCode = 0; Headers = @{}; Content = $_.Exception.Message }
        }
        $sr = New-Object System.IO.StreamReader($webResp.GetResponseStream())
        $body = $sr.ReadToEnd()
        $sr.Close()
        return [pscustomobject]@{
            StatusCode = [int]$webResp.StatusCode
            Headers    = $webResp.Headers
            Content    = $body
        }
    }
}

Write-Host "=== CrownCloud Windows Service Verification ===" -ForegroundColor Cyan

# 1. Windows Services Running & Automatic
foreach ($svcName in @("CrownCloud", "CrownCloudCaddy")) {
    $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
    if ($null -eq $svc) {
        Check-Assert $false "Service $svcName" "" "Service is not installed."
        continue
    }
    Check-Assert ($svc.Status -eq "Running") "Service $svcName status" "Running (StartType=$($svc.StartType))" "Status is $($svc.Status) (expected Running). Check logs under $BaseDir\logs\."
    try {
        $cim = Get-CimInstance -ClassName Win32_Service -Filter "Name='$svcName'" -ErrorAction Stop
        $isLeastPriv = ($cim.StartName -match "(?i)^NT SERVICE\\")
        Check-Assert $isLeastPriv "Service $svcName identity" "Running as $($cim.StartName)" "Unexpected StartName '$($cim.StartName)' (expected NT SERVICE\$svcName)."
    } catch {
        Write-Host ("[INFO] {0,-34} Could not query Win32_Service StartName." -f "Service $svcName identity") -ForegroundColor Cyan
    }
}

# 2. Loopback-only TCP listener verification (must NEVER bind 0.0.0.0)
try {
    $listeners = Get-NetTCPConnection -State Listen -ErrorAction Stop
    foreach ($p in @($ApiPort, $UiPort, $ReadinessPort)) {
        $portListeners = @($listeners | Where-Object { $_.LocalPort -eq $p })
        $hasLoopback = @($portListeners | Where-Object { $_.LocalAddress -in @("127.0.0.1", "::1") }).Count -gt 0
        $hasNonLoopback = @($portListeners | Where-Object { $_.LocalAddress -notin @("127.0.0.1", "::1") }).Count -gt 0
        Check-Assert ($hasLoopback -and -not $hasNonLoopback) "Port $p loopback bind" "Bound strictly to loopback." "Port $p missing loopback or bound to non-loopback address!"
    }
} catch {
    Write-Host "[INFO] TCP listener inspection skipped ($($_.Exception.Message))" -ForegroundColor Cyan
}

# 3. Caddy readiness probe (loopback only)
$ready = Invoke-RawHttp "http://127.0.0.1:$ReadinessPort/ready"
Check-Assert ($ready.StatusCode -eq 200) "Proxy readiness probe" "HTTP 200 on 127.0.0.1:$ReadinessPort/ready" "Got HTTP $($ready.StatusCode) on 127.0.0.1:$ReadinessPort/ready"

# 4. Frontend root & SPA deep-link rewrite
$rootResp = Invoke-RawHttp "http://127.0.0.1:$UiPort/"
Check-Assert ($rootResp.StatusCode -eq 200 -and $rootResp.Content -match "CrownCloud") "Frontend UI at /" "HTTP 200 serving CrownCloud SPA HTML" "Got HTTP $($rootResp.StatusCode) at /"
$xfo = [string]$rootResp.Headers["X-Frame-Options"]
$xcto = [string]$rootResp.Headers["X-Content-Type-Options"]
Check-Assert ($xfo -eq "DENY" -and $xcto -eq "nosniff") "Frontend security headers" "X-Frame-Options=DENY, X-Content-Type-Options=nosniff" "Missing headers (XFO='$xfo', XCTO='$xcto')"

$loginResp = Invoke-RawHttp "http://127.0.0.1:$UiPort/login"
Check-Assert ($loginResp.StatusCode -eq 200 -and $loginResp.Content -match "CrownCloud") "SPA deep-link /login" "HTTP 200 SPA fallback works" "Got HTTP $($loginResp.StatusCode) at /login"

# 5. API via Caddy proxy (must deny anonymous with 401 + Cache-Control: private, no-store + X-Request-Id)
$apiResp = Invoke-RawHttp "http://127.0.0.1:$UiPort/api/v1/auth/me"
$cc = [string]$apiResp.Headers["Cache-Control"]
$rid = [string]$apiResp.Headers["X-Request-Id"]
Check-Assert ($apiResp.StatusCode -eq 401) "API /api/v1/auth/me (anon)" "HTTP 401 (anonymous access denied via Caddy -> FastAPI)" "Expected HTTP 401, got HTTP $($apiResp.StatusCode): $($apiResp.Content)"
Check-Assert ($cc -match "no-store" -and -not [string]::IsNullOrWhiteSpace($rid)) "API no-store & Request-Id" "Cache-Control='$cc', X-Request-Id present" "Missing Cache-Control no-store ('$cc') or X-Request-Id ('$rid')"

# 6. Tailscale routing visibility (informational)
$tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
if ($null -ne $tsCmd) {
    Write-Host ""
    Write-Host "--- Tailscale Serve Status ---" -ForegroundColor Cyan
    & $tsCmd.Source serve status
}

Write-Host ""
if ($script:Failures -gt 0) {
    Write-Host "Verification FAILED ($($script:Failures) issue(s)). Check logs under $BaseDir\logs\" -ForegroundColor Red
    exit 1
}
Write-Host "All local CrownCloud service checks PASSED." -ForegroundColor Green
exit 0
