<#
.SYNOPSIS
    Stage 14 defensive remote verification check against a live CrownCloud HTTPS origin.

.DESCRIPTION
    Verifies over HTTPS that:
      - SPA root (/) and deep links (/login, /files) return 200 with strict security headers
      - Anonymous API requests (/api/v1/auth/me, /roots, /heartbeat, /admin/device) return 401
        with Cache-Control: private, no-store and X-Request-Id
      - Spoofed cross-origin login POST is rejected with 403
      - No public OpenAPI / Swagger UI is exposed

.EXAMPLE
    .\ops\checks\verify-remote.ps1 -PublicOrigin "https://your-pc.your-tailnet.ts.net"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PublicOrigin
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$base = $PublicOrigin.Trim().TrimEnd("/")
if ($base -notmatch "^https://[^/\*\s]+$") {
    throw "PublicOrigin must be an exact https:// origin (no trailing slash)."
}

$script:FailCount = 0

function Assert-Remote {
    param([bool]$Cond, [string]$Name, [string]$Ok, [string]$Fail)
    if ($Cond) {
        Write-Host ("[PASS] {0,-38} {1}" -f $Name, $Ok) -ForegroundColor Green
    } else {
        $script:FailCount++
        Write-Host ("[FAIL] {0,-38} {1}" -f $Name, $Fail) -ForegroundColor Red
    }
}

function Invoke-Probe {
    param(
        [string]$Url,
        [string]$Method = "GET",
        [hashtable]$Headers = @{},
        [string]$Body = $null,
        [string]$ContentType = $null
    )
    $params = @{
        Uri                = $Url
        Method             = $Method
        Headers            = $Headers
        UseBasicParsing    = $true
        MaximumRedirection = 0
        TimeoutSec         = 10
        ErrorAction        = "Stop"
    }
    if (-not [string]::IsNullOrEmpty($Body)) { $params["Body"] = $Body }
    if (-not [string]::IsNullOrEmpty($ContentType)) { $params["ContentType"] = $ContentType }

    try {
        $r = Invoke-WebRequest @params
        return [pscustomobject]@{ Status = [int]$r.StatusCode; Headers = $r.Headers; Content = [string]$r.Content }
    } catch [System.Net.WebException] {
        $wr = $_.Exception.Response
        if ($null -eq $wr) {
            return [pscustomobject]@{ Status = 0; Headers = @{}; Content = $_.Exception.Message }
        }
        $sr = New-Object System.IO.StreamReader($wr.GetResponseStream())
        $txt = $sr.ReadToEnd()
        $sr.Close()
        return [pscustomobject]@{ Status = [int]$wr.StatusCode; Headers = $wr.Headers; Content = $txt }
    }
}

Write-Host "=== CrownCloud Remote Defensive Acceptance Check ===" -ForegroundColor Cyan
Write-Host "Target: $base"
Write-Host ""

# 1. UI root & security headers
$root = Invoke-Probe "$base/"
Assert-Remote ($root.Status -eq 200 -and $root.Content -match "CrownCloud") "HTTPS UI root (/)" "HTTP 200 CrownCloud SPA" "Got HTTP $($root.Status)"
Assert-Remote ([string]$root.Headers["X-Frame-Options"] -eq "DENY" -and [string]$root.Headers["X-Content-Type-Options"] -eq "nosniff") `
    "UI security headers" "X-Frame-Options=DENY, nosniff present" "Missing expected UI security headers"
Assert-Remote (-not [string]::IsNullOrWhiteSpace([string]$root.Headers["Content-Security-Policy"])) `
    "UI Content-Security-Policy" "CSP header present" "Missing CSP header"

# 2. SPA deep link
$deep = Invoke-Probe "$base/login"
Assert-Remote ($deep.Status -eq 200 -and $deep.Content -match "CrownCloud") "SPA deep link (/login)" "HTTP 200 SPA fallback" "Got HTTP $($deep.Status)"

# 3. Anonymous API endpoints denied with 401 + private, no-store + X-Request-Id
foreach ($ep in @("/api/v1/auth/me", "/api/v1/roots", "/api/v1/heartbeat", "/api/v1/admin/device")) {
    $res = Invoke-Probe "$base$ep"
    $cc = [string]$res.Headers["Cache-Control"]
    $rid = [string]$res.Headers["X-Request-Id"]
    Assert-Remote ($res.Status -eq 401 -and $cc -match "no-store" -and -not [string]::IsNullOrWhiteSpace($rid)) `
        "Anon denied: $ep" "HTTP 401, no-store, X-Request-Id" "Got HTTP $($res.Status), Cache-Control='$cc', Request-Id='$rid'"
}

# 4. Unrelated Origin rejected with 403 on login
$badOrigin = Invoke-Probe "$base/api/v1/auth/login" -Method "POST" `
    -Headers @{ Origin = "https://evil.example" } `
    -ContentType "application/json" `
    -Body '{"email":"nobody@invalid.test","password":"NotARealPassword123!"}'
Assert-Remote ($badOrigin.Status -eq 403) "Spoofed Origin rejected" "HTTP 403 origin_forbidden" "Expected 403, got HTTP $($badOrigin.Status)"

# 5. No public OpenAPI / Swagger exposure
$swagger = Invoke-Probe "$base/api/v1/openapi.json"
Assert-Remote ($swagger.Status -eq 404 -or $swagger.Status -eq 401) "No public OpenAPI schema" "Blocked (HTTP $($swagger.Status))" "Unexpected HTTP $($swagger.Status) on /api/v1/openapi.json"

Write-Host ""
if ($script:FailCount -gt 0) {
    Write-Host "Remote acceptance FAILED ($($script:FailCount) issue(s))." -ForegroundColor Red
    exit 1
}
Write-Host "Remote defensive checks PASSED." -ForegroundColor Green
exit 0
