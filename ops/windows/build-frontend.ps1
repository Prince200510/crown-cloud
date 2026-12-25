<#
.SYNOPSIS
    Build the CrownCloud React frontend SPA for single-origin Caddy + Tailscale hosting.

.DESCRIPTION
    Builds frontend\dist with VITE_API_BASE_URL=/api/v1 (same-origin relative API path)
    so __Host-cc cookies (SameSite=Lax; Secure; HttpOnly) work cleanly behind Caddy and
    Tailscale Serve/Funnel without cross-site cookie issues. Also inspects the output
    bundle for accidental secret leaks or hardcoded preview domains.

.EXAMPLE
    .\ops\windows\build-frontend.ps1
.EXAMPLE
    .\ops\windows\build-frontend.ps1 -BaseDir "D:\crown-cloud" -ApiBaseUrl "/api/v1"
#>
[CmdletBinding()]
param(
    [string]$BaseDir = "",
    [string]$ApiBaseUrl = "/api/v1",
    [switch]$SkipInstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}

$frontendDir = Join-Path $BaseDir "frontend"
if (-not (Test-Path -LiteralPath (Join-Path $frontendDir "package.json"))) {
    throw "Frontend package.json not found under $frontendDir"
}

$npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($null -eq $npmCmd) {
    $npmCmd = Get-Command npm -ErrorAction Stop
}

Push-Location $frontendDir
$prevApiBase = $env:VITE_API_BASE_URL
try {
    if (-not $SkipInstall) {
        if (Test-Path -LiteralPath (Join-Path $frontendDir "package-lock.json")) {
            Write-Host "Installing locked frontend dependencies (npm ci)..." -ForegroundColor Cyan
            & $npmCmd.Source ci
        } else {
            Write-Host "Installing frontend dependencies (npm install)..." -ForegroundColor Cyan
            & $npmCmd.Source install
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Frontend dependency install failed with exit code $LASTEXITCODE"
        }
    }

    $env:VITE_API_BASE_URL = $ApiBaseUrl
    Write-Host "Building frontend SPA with VITE_API_BASE_URL=$ApiBaseUrl ..." -ForegroundColor Cyan
    & $npmCmd.Source run build
    if ($LASTEXITCODE -ne 0) {
        throw "Frontend build failed with exit code $LASTEXITCODE"
    }

    $distIndex = Join-Path $frontendDir "dist\index.html"
    if (-not (Test-Path -LiteralPath $distIndex)) {
        throw "Expected bundle output missing: $distIndex"
    }

    # Quick defensive bundle hygiene check (no private keys, vercel.app, or hardcoded secrets)
    $distFiles = Get-ChildItem -Path (Join-Path $frontendDir "dist") -Recurse -File
    $suspicious = $distFiles | Select-String -Pattern "aead_key_b64|csrf_key_b64|BEGIN PRIVATE KEY|vercel\.app" -ErrorAction SilentlyContinue
    if ($null -ne $suspicious) {
        throw "Bundle hygiene check failed: suspicious pattern found in built dist/!"
    }

    Write-Host "Frontend built and verified cleanly: $(Join-Path $frontendDir 'dist')" -ForegroundColor Green
} finally {
    if ($null -eq $prevApiBase) {
        Remove-Item Env:VITE_API_BASE_URL -ErrorAction SilentlyContinue
    } else {
        $env:VITE_API_BASE_URL = $prevApiBase
    }
    Pop-Location
}
