# CrownCloud | Staged coding prompt

Give this prompt and CrownCloud-Architecture.md to the coding agent. The rest is addressed to the implementer.

## Assignment

Act as lead engineer for CrownCloud. Read the companion design and inspect the existing repository, local instructions and git status first. Preserve unrelated changes. Treat the design as the baseline. Record deviations and their security or operational impact. No production fixtures, default credentials, fake telemetry, hardcoded drive letters, cloud storage, serverless file relay or public file URLs.

Stages 1 and 2 have design drafts. Validate them against the repository. **Your first implementation assignment is Stage 3 only.** Produce the database design, security model, API contract and test matrix, then stop for review. Do not generate the entire codebase in one response. For each subsequent requested stage, implement only that stage and run its checks before advancing. Do not publish, change Windows services, open remote access or touch real user files during design or local tests.

## Proposed repository

```text
crowncloud/
  README.md
  .gitignore
  docs/
    architecture.md
    schema.md
    threat-model.md
    openapi.yaml
    authorization-matrix.md
    test-plan.md
    operations.md
    restore.md
  backend/
    pyproject.toml
    uv.lock
    .env.example
    alembic.ini
    migrations/
      env.py
      versions/
    app/
      main.py
      cli.py
      config.py
      db/
        engine.py
        models.py
        repositories.py
      security/
        passwords.py
        sessions.py
        csrf.py
        mfa.py
        policy.py
        rate_limits.py
      api/
        dependencies.py
        errors.py
        schemas/
        routes/
          auth.py
          users.py
          grants.py
          nodes.py
          uploads.py
          downloads.py
          trash.py
          monitoring.py
          activity.py
      storage/
        volume.py
        names.py
        transfers.py
        scanner.py
        reconciliation.py
        integrity.py
      services/
        audit.py
        metrics.py
        backups.py
        jobs.py
    tests/
      unit/
      integration/
      recovery/
  frontend/
    package.json
    package-lock.json
    .env.example
    vite.config.ts
    vercel.json
    src/
      main.tsx
      styles.css
      app/
      components/
      api/
      features/
        auth/
        dashboard/
        files/
        transfers/
        shared/
        recent/
        trash/
        users/
        settings/
        monitoring/
    tests/
    e2e/
  ops/
    windows/
      preflight.ps1
      install-services.ps1
      verify-services.ps1
      uninstall-services.ps1
      CrownCloud.xml.example
      cloudflared.yml.example
      backup.ps1
      restore-drill.ps1
    checks/
      verify-remote.ps1
```

Adapt paths to an existing repository. Keep data, database sidecars, backups, keys, tokens, logs and real configuration outside source control and frontend build context.

## Technical contract

Use React, Vite, strict TypeScript, Tailwind CSS, React Router and a typed client generated from the verified contract. Use accessible components, TanStack Query for scoped data and clear all private caches on logout or identity change. Use XHR progress and cancellation for chunks. Stream downloads with native fallback. No tokens in localStorage. Preserve the seven navigation entries in order — Dashboard, My Files, Shared Folders, Recent Files, Trash, User Management (admin only), Settings. Put device details in Settings. Use white, grey, blue and charcoal, persistent dark mode, keyboard navigation and responsive layouts. Avoid gradients, glow, decorative dividers and repeated widget grids.

Use Python, FastAPI, Pydantic Settings, SQLAlchemy 2, Alembic and SQLite on local NTFS. Use uv and npm lockfiles. Select maintained compatible releases and report exact versions. Separate API validation, centralized authorization, transactional metadata and physical I/O. Keep hashing, scanning and other blocking work off the event loop. Bound concurrency and memory. Use persistent jobs with idempotent recovery. Never accept a raw filesystem path. Never authorize solely from the UI or stale session claims.

## Configuration contract

Document every value, unit, default, validation and restart requirement. These are proposed names, not active settings.

| Variable | Meaning |
|---|---|
| VITE_API_BASE_URL | Only public frontend setting, production https://api.example.com/api/v1 |
| CC_ENV, CC_UI_ORIGIN, CC_API_HOST | Environment, one exact UI origin and expected API hostname |
| CC_BIND_HOST, CC_PORT | 127.0.0.1 and 8765. Reject non-loopback production binds |
| CC_VOLUME_GUID, CC_STORAGE_ROOT, CC_DB_PATH | Expected local volume, absolute storage base and local database file |
| CC_KEY_FILE, CC_LOG_DIR | Protected key ring location and rotating log directory |
| CC_CHUNK_BYTES, CC_MAX_FILE_BYTES, CC_MIN_FREE_BYTES | Default chunk 8388608, explicit max file and reserve based on actual capacity |
| CC_SESSION_IDLE_SECONDS, CC_SESSION_MAX_SECONDS | Proposed 1800 and 43200 |
| CC_SCANNER_PATH, CC_SCAN_TIMEOUT_SECONDS | Trusted local scanner and bounded timeout. Fail closed |
| CC_TUNNEL_METRICS_URL | Loopback-only readiness endpoint or unavailable |
| CC_BACKUP_ROOT, CC_BACKUP_VOLUME_GUID | Independent backup destination and distinct physical disk identity |

Generate secrets locally with OS randomness. Use restricted files or Windows credential protection. No secrets in public variables, examples, shell history or service command lines. Keep tunnel credentials separate. Production must reject placeholder settings.

## Stage deliverables and pass criteria

1. Validate architecture. Trace login, upload, download, outage and restore. Record provider trust, cookies, cache policy and current proxy limits. Confirm no private transfer traverses Vercel.
2. Validate layout. Map requirements to modules and tests. Record missing decisions. Preserve working code and use minimal diffs.
3. Write docs/schema.md, threat-model.md, authorization-matrix.md, openapi.yaml and test-plan.md. Include ER diagram, keys, constraints, state transitions, migration rollback, request/response examples and negative cases. Validate OpenAPI and exercise constraints in disposable SQLite. Resolve blind folder creation, nested denial, collisions, pending uploads, trash and deleted users. Stop for review.
4. Build backend in increments. First configuration, migrations and CLI, then auth and ACLs, then storage and recovery, finally monitoring and backups. Implement local initialization and first-admin creation with hidden prompts. Check empty install, upgrade, rollback on a disposable copy and restart.
5. Run backend tests with pytest, HTTPX, temporary directories and real on-disk SQLite. Verify WAL and foreign keys on separate connections, login, TOTP replay, recovery-code reuse, logout, expiry, CSRF, revocation, duplicate names, range streaming, trash and restore. Test simultaneous last-admin changes and writer contention.
6. Build frontend. Cover all pages, MFA setup, mobile navigation, accessible dialogs, drag-and-drop, progress, sorting, search, breadcrumbs and errors. Use Vitest and Testing Library. Check small phone, tablet and desktop in both themes.
7. Integrate against actual local backend over trusted development HTTPS. Generate API types, detect drift, verify CORS, preflight, refresh, interrupted requests, logout cleanup and real disk readings.
8. Run Playwright with separate admin, reader, blind uploader, editor and disabled accounts on disposable data. Check API denials and UI visibility for hidden descendants, shared roots, counts, stale tabs, downloads, previews, trash and activity.
9. Test 0 bytes, chunk boundary ±1 byte, maximum, over-limit and a multi-GiB transfer on sufficient test storage. Record peak memory, duration and SHA-256 equality. Interrupt uploads, repeat parts, restart during publication, simulate missing storage and low space safely, restore to a clean directory and compare manifests. Never fill the system drive.
10. Produce read-only Windows preflight for NTFS identity, backup independence, free space, ACLs, scanner privacy, network, sleep, clock and pre-login disk availability. Explain headless boot without removing login security.
11. Implement idempotent service installation, verification and rollback. Use a verified wrapper, least privilege, automatic starts, separate tunnel identity and scheduled backups. Keep public routing disabled until deployment. Test reboot before login, delayed networking and missing storage. Uninstall must preserve data.
12. Deploy only the frontend after authorization. Set Vercel root frontend, build npm run build, output dist, SPA routes and security headers. Verify deep links and inspect bundles for secrets. Exclude preview domains from production CORS.
13. Connect sibling hosts, named tunnel, cache bypass and HTTPS. Confirm cookie flags, no-store on 200/206/errors, authenticated monitoring, recovery and direct browser-to-API transfers.
14. On authorized systems, run defensive acceptance tests from a separate mobile network. Confirm anonymous access denied, permissions survive restart, unrelated origins fail, logs redact secrets, backups restore and remote hashes match. Report risks and rollback procedure. Never label local simulations as live deployment.

## Stage report requirements

Start with purpose, prerequisites and exact files to create or modify. Give complete PowerShell commands from a stated directory, install steps, configuration, expected results, actual test summary, common failures and remedies. Separate verified commands from future instructions. Fix failures and rerun before claiming completion. Never request secrets in chat.

For initial inventory only, run from the repository root in Windows PowerShell. These read-only checks require no project files.

```powershell
Get-Location
Get-ChildItem -Force
Get-Command git, py, uv, node, npm, cloudflared -ErrorAction SilentlyContinue
Get-Volume | Select-Object DriveLetter, FileSystem, HealthStatus, Size, SizeRemaining
Get-Disk | Select-Object Number, FriendlyName, HealthStatus, OperationalStatus, Size
Get-NetAdapter | Select-Object Name, Status, LinkSpeed
powercfg.exe /a
if (Get-Command py -ErrorAction SilentlyContinue) {
    py -3 -c "import sqlite3,sys; print(sys.version); print(sqlite3.sqlite_version)"
}
```

Missing tools can be installed in their owning stage. For 413 inspect chunk limits, for 401 check cookie scope and expiry, for 403 check origin, CSRF and grants, for 502 check local service and tunnel target, for 503 verify volume identity and logs, for 507 check reservations and reserve space. Never disable protections to make a check pass.
