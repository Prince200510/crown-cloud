<#
.SYNOPSIS
    Isolated CrownCloud backup restore drill & manifest verification (never touches live data).

.DESCRIPTION
    Restores a verified snapshot from -BackupRoot into a clean, isolated -RestoreDir,
    validates SQLite PRAGMA integrity_check & foreign_key_check, recomputes SHA-256 and
    byte size for every committed object against manifest.json, revokes active sessions
    and challenges on the restored DB copy, marks in-flight uploads expired, and reports
    elapsed restore time.

.EXAMPLE
    .\ops\windows\restore-drill.ps1 -BackupRoot "E:\CrownBackup" -RestoreDir "D:\crown-cloud-restore-drill"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupRoot,

    [Parameter(Mandatory = $true)]
    [string]$RestoreDir,

    [string]$BaseDir = "",
    [string]$SnapshotPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
$venvPy = Join-Path $BaseDir "backend\.venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPy)) {
    throw "Backend Python venv not found at $venvPy"
}

# Never allow restoring directly over live data\
$liveData = [System.IO.Path]::GetFullPath((Join-Path $BaseDir "data")).TrimEnd("\")
$restoreFull = [System.IO.Path]::GetFullPath($RestoreDir).TrimEnd("\")
if ($restoreFull.Equals($liveData, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to run restore drill directly over live data directory ($liveData). Choose a clean isolated -RestoreDir."
}

if ([string]::IsNullOrWhiteSpace($SnapshotPath)) {
    $allSnaps = @(Get-ChildItem -LiteralPath $BackupRoot -Recurse -File -Filter "manifest.json" | Sort-Object LastWriteTimeUtc -Descending)
    if ($allSnaps.Count -eq 0) {
        throw "No snapshots with manifest.json found under $BackupRoot"
    }
    $SnapshotPath = $allSnaps[0].DirectoryName
}

$manifestFile = Join-Path $SnapshotPath "manifest.json"
$srcDb = Join-Path $SnapshotPath "crowncloud.db"
$srcObjects = Join-Path $SnapshotPath "objects"
if (-not (Test-Path -LiteralPath $manifestFile) -or -not (Test-Path -LiteralPath $srcDb)) {
    throw "Snapshot at $SnapshotPath is incomplete (missing manifest.json or crowncloud.db)."
}

if (Test-Path -LiteralPath $restoreFull) {
    $existingItems = @(Get-ChildItem -LiteralPath $restoreFull -Force)
    if ($existingItems.Count -gt 0) {
        throw "RestoreDir '$restoreFull' must be empty or non-existent for a clean restore drill."
    }
}

$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Host "=== CrownCloud Isolated Restore Drill ===" -ForegroundColor Cyan
Write-Host "Snapshot   : $SnapshotPath"
Write-Host "RestoreDir : $restoreFull"

$stateDir   = Join-Path $restoreFull "state"
$stagingDir = Join-Path $restoreFull "staging"
$objectsDir = Join-Path $restoreFull "objects"
New-Item -ItemType Directory -Force -Path $stateDir, $stagingDir, $objectsDir | Out-Null

$restoredDb = Join-Path $stateDir "crowncloud.db"
Copy-Item -LiteralPath $srcDb -Destination $restoredDb
if (Test-Path -LiteralPath $srcObjects) {
    Copy-Item -Path (Join-Path $srcObjects "*") -Destination $objectsDir -Recurse -Force -ErrorAction SilentlyContinue
}

# Verify SQLite integrity, FKs, WAL mode, manifest object hashes, and sanitize restored copy
$pyScript = @'
import hashlib, json, sqlite3, sys
from pathlib import Path

manifest_path = Path(sys.argv[1])
db_path = Path(sys.argv[2])
objects_dir = Path(sys.argv[3])

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
expected_objs = manifest.get("objects", [])

conn = sqlite3.connect(str(db_path))
try:
    assert sqlite3.sqlite_version_info >= (3, 51, 3), f"SQLite {sqlite3.sqlite_version} < 3.51.3"
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    ic = conn.execute("PRAGMA integrity_check;").fetchone()[0]
    assert str(ic).lower() == "ok", f"integrity_check failed: {ic}"
    fks = conn.execute("PRAGMA foreign_key_check;").fetchall()
    assert len(fks) == 0, f"foreign_key_check failed: {fks[:5]}"

    # Revoke restored sessions & challenges and invalidate incomplete uploads per Section 8 restore checklist
    conn.execute("UPDATE sessions SET revoked_at = COALESCE(revoked_at, strftime('%Y-%m-%dT%H:%M:%SZ','now')) WHERE revoked_at IS NULL")
    conn.execute("UPDATE challenges SET consumed_at = COALESCE(consumed_at, strftime('%Y-%m-%dT%H:%M:%SZ','now')) WHERE consumed_at IS NULL")
    conn.execute("UPDATE uploads SET status = 'expired', failure_code = 'restored_from_snapshot' WHERE status IN ('initiated','uploading','completing','scanning')")
    conn.execute("UPDATE store_metadata SET purge_blocked_by_backup_run_id = NULL WHERE id = 1")
    conn.commit()

    meta_row = conn.execute("SELECT store_uuid, volume_guid FROM store_metadata WHERE id = 1").fetchone()
    db_ready = conn.execute("SELECT id, byte_count, sha256 FROM objects WHERE state = 'ready' ORDER BY id ASC").fetchall()
finally:
    conn.close()

if meta_row:
    sentinel = json.dumps({"store_uuid": meta_row[0], "volume_guid": meta_row[1], "schema_version": 1}, indent=2)
    (db_path.parent / "sentinel.json").write_text(sentinel, encoding="utf-8")
    (objects_dir / ".crowncloud-objects-sentinel").write_text(sentinel, encoding="utf-8")

assert len(db_ready) == len(expected_objs), f"Object count mismatch: DB={len(db_ready)} manifest={len(expected_objs)}"
verified = 0
total_bytes = 0
for entry in expected_objs:
    oid = entry["id"]
    cleaned = oid.replace("-", "").lower()
    p = objects_dir / cleaned[0:2] / cleaned[2:4] / oid
    assert p.is_file(), f"Missing restored object: {oid}"
    h = hashlib.sha256()
    sz = 0
    with p.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            sz += len(chunk)
    assert sz == entry["byte_count"], f"Size mismatch for {oid}: {sz} != {entry['byte_count']}"
    assert h.hexdigest() == entry["sha256"], f"SHA-256 mismatch for {oid}"
    verified += 1
    total_bytes += sz

print(f"RESTORE_DRILL_OK sqlite={sqlite3.sqlite_version} objects={verified} bytes={total_bytes} key_versions={manifest.get('key_versions')}")
'@

$tmpPy = Join-Path ([System.IO.Path]::GetTempPath()) ("cc-restore-drill-" + [Guid]::NewGuid().ToString("N") + ".py")
try {
    [System.IO.File]::WriteAllText($tmpPy, $pyScript, (New-Object System.Text.UTF8Encoding($false)))
    $out = & $venvPy $tmpPy $manifestFile $restoredDb $objectsDir
    if ($LASTEXITCODE -ne 0) {
        throw "Restore drill verification FAILED!"
    }
} finally {
    Remove-Item -LiteralPath $tmpPy -Force -ErrorAction SilentlyContinue
}
$sw.Stop()

Write-Host $out -ForegroundColor Green
Write-Host ("Elapsed restore drill time: {0:N2} seconds" -f $sw.Elapsed.TotalSeconds) -ForegroundColor Cyan
Write-Host "Reminder: Keep offline backup of config\keyring.json matching key_versions above." -ForegroundColor Yellow
