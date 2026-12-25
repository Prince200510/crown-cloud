# CrownCloud Backup & Restore Runbook

Target RPO: **<= 24 hours** via verified nightly online SQLite + immutable object snapshots on a **separate physical disk** (a second partition on the same physical disk is rejected in production).

---

## 1. Running Backups

### Manual / Pre-Migration Verified Backup
```powershell
.\ops\windows\backup.ps1 -Tier pre_migration
```

### Automated Nightly Backup
When `install-services.ps1` is run with `-BackupRoot "<separate-physical-disk>\CrownBackup"`, it registers the Windows Scheduled Task **`CrownCloudNightlyBackup`** (03:00 daily, non-interactive) which:
1. Blocks permanent purges (`store_metadata.purge_blocked_by_backup_run_id`).
2. Performs an online SQLite backup (`crowncloud.db`) while reads and new uploads continue.
3. Reads the committed object manifest (`objects.state = 'ready'`, including trashed items; excluding in-flight `staging\` files).
4. Copies immutable sharded objects and verifies SQLite `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, and every object's byte size & SHA-256.
5. Releases the purge pin and marks the run `verified` only after all checks pass.
6. Prunes older snapshots beyond 7 daily / 4 weekly generations **only after** the new snapshot is verified.

### Offline Key Backup (Critical)
`config\keyring.json` encrypts TOTP secrets and derives CSRF/IP-bucket HMACs. Keep a separate **offline encrypted copy** of `config\keyring.json` (e.g., encrypted USB stored off-site). Never store `keyring.json` inside Git or cloud storage.

---

## 2. Quarterly Isolated Restore Drill (Zero Impact on Live Store)

Run regularly and before major upgrades:

```powershell
.\ops\windows\restore-drill.ps1 `
  -BackupRoot "E:\CrownBackup" `
  -RestoreDir "D:\crown-cloud-restore-drill"
```

The drill script:
- Refuses to overwrite live `data\`.
- Restores the latest snapshot into the clean `-RestoreDir`.
- Verifies SQLite `>= 3.51.3`, WAL mode, `PRAGMA integrity_check`, and `PRAGMA foreign_key_check`.
- Recomputes byte count and SHA-256 of every object against `manifest.json`.
- Revokes all active sessions & challenges and expires in-flight uploads on the restored copy.
- Prints elapsed restore time and required `key_versions`.

Delete the temporary `-RestoreDir` after confirming `RESTORE_DRILL_OK`.

---

## 3. Production Disaster Recovery Procedure

1. **Stop remote exposure and writers:**
   ```powershell
   tailscale serve reset
   tailscale funnel reset
   Stop-Service CrownCloudCaddy, CrownCloud
   ```
2. **Preserve the damaged store** (never overwrite in place):
   ```powershell
   Rename-Item -LiteralPath "D:\crown-cloud\data" -NewName "data-damaged-$(Get-Date -Format yyyyMMdd-HHmmss)"
   ```
3. **Run `restore-drill.ps1`** into a clean directory (`D:\crown-cloud\data-restored`) and verify `RESTORE_DRILL_OK`.
4. **Recover `config\keyring.json`** from your offline backup if the original config disk was lost; verify its versions include the snapshot's `key_versions`.
5. **Re-write sentinels for the target NTFS volume & move restored store into place:**
   - Ensure `config\crowncloud.env` has the current volume's `CC_VOLUME_GUID`.
   - Rename `D:\crown-cloud\data-restored` -> `D:\crown-cloud\data`, ensure `state\sentinel.json` and `objects\.crowncloud-objects-sentinel` match the restored DB `store_uuid` and volume GUID.
6. **Re-apply ACLs & start services locally (no remote exposure yet):**
   ```powershell
   .\ops\windows\install-services.ps1 -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net" -ExposureMode none -SkipFrontendBuild
   ```
7. **Verify locally before reopening remote access:**
   - Run `.\ops\windows\verify-services.ps1`.
   - Sign in as admin, review user/grant changes since the snapshot timestamp, verify sample file downloads and trash restoration.
8. **Re-enable Tailscale Serve/Funnel** only after all checks pass:
   ```powershell
   tailscale serve --bg http://127.0.0.1:8080
   ```
