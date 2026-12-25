# CrownCloud

Private self-hosted personal cloud drive running on a single Windows home server (FastAPI + SQLAlchemy 2 + Alembic + SQLite `>= 3.51.3` WAL on local NTFS) behind a named `cloudflared` tunnel, with a static React/Vite/TypeScript SPA hosted on Vercel.

## Documentation (Frozen Stage 3 Baseline)
- [docs/architecture.md](docs/architecture.md) — Validated architecture, flow traces, provider trust, proxy limits, configuration contract, and module layout.
- [docs/schema.md](docs/schema.md) — SQLite `>= 3.51.3` WAL/STRICT schema, triggers, state transitions, CTE queries, and rollback strategy.
- [docs/authorization-matrix.md](docs/authorization-matrix.md) — RBAC + nearest-ancestor folder ACL model, blind `W`-only dropbox rules, and endpoint matrix.
- [docs/threat-model.md](docs/threat-model.md) — Trust boundaries, STRIDE catalog, controls, and accepted residual risks.
- [docs/openapi.yaml](docs/openapi.yaml) — Authoritative OpenAPI 3.1.0 API specification.
- [docs/test-plan.md](docs/test-plan.md) — Verification matrix for Stages 3–14.

---

## Backend Setup & Testing on Your PC (Windows PowerShell)

### 1. Prerequisites
- Git and `uv` (`winget install --id=astral-sh.uv -e`)
- `uv` automatically installs the pinned **CPython 3.13.18** runtime (bundling **SQLite 3.53.1** with the mandatory WAL-reset fix).

### 2. Clone & Install Backend Dependencies
```powershell
git clone <your-repo-url>
Set-Location crown-cloud\backend
uv python install 3.13.18
uv sync --python 3.13.18
```

### 3. Run the Full Automated Backend Test Suite (No `.env` Required)
Tests run entirely against disposable temporary NTFS directories and real on-disk SQLite — they never touch your `.env` or real data:
```powershell
Set-Location crown-cloud\backend
.\.venv\Scripts\ruff.exe check app migrations tests
.\.venv\Scripts\pytest.exe -v
```

### 4. Configure Local `.env` for Running the Backend Locally
Copy `.env.example` to `.env` (`.env` is gitignored and will never be pushed to GitHub) and edit the paths to a local NTFS folder **outside** the repository and outside OneDrive/sync folders:
```powershell
Set-Location crown-cloud\backend
Copy-Item .env.example .env
notepad .env
```

Key variables to check/customize in `backend/.env`:
| Variable | Local Dev Value | What to Set for Production |
|---|---|---|
| `CC_ENV` | `development` | `production` |
| `CC_UI_ORIGIN` | `http://localhost:5173` | Exact `https://drive.yourdomain.com` (no wildcards or `*.vercel.app`) |
| `CC_API_HOST` | `127.0.0.1:8765` | `api.yourdomain.com` |
| `CC_VOLUME_GUID` | *(blank ok in dev)* | Output of `(Get-Volume -DriveLetter D).UniqueId` |
| `CC_STORAGE_ROOT` | `C:\CrownCloudDev\data` | Dedicated local NTFS folder, e.g. `D:\CrownCloud` |
| `CC_DB_PATH` | `C:\CrownCloudDev\data\state\crowncloud.db` | `D:\CrownCloud\state\crowncloud.db` |
| `CC_KEY_FILE` | `C:\CrownCloudDev\config\keyring.json` | Restricted ACL file, e.g. `C:\ProgramData\CrownCloud\keyring.json` |
| `CC_LOG_DIR` | `C:\CrownCloudDev\logs` | `C:\ProgramData\CrownCloud\logs` |
| `CC_SCANNER_KIND` / `CC_SCANNER_PATH` | `disabled_for_dev` / *(blank)* | `defender` (`C:\Program Files\Windows Defender\MpCmdRun.exe` with cloud MAPS off) or `clamav` (`clamscan.exe`) |
| `CC_BACKUP_ROOT` / `CC_BACKUP_VOLUME_GUID` | `C:\CrownCloudDev\backups` / *(blank)* | Separate physical backup drive path + its `(Get-Volume -DriveLetter E).UniqueId` |

### 5. Initialize Store, Create First Admin & Start Local Server
```powershell
Set-Location crown-cloud\backend
.\.venv\Scripts\crowncloud-cli.exe init-store
.\.venv\Scripts\crowncloud-cli.exe bootstrap-admin
.\.venv\Scripts\crowncloud-cli.exe check-store
.\.venv\Scripts\uvicorn.exe app.main:get_asgi_app --factory --host 127.0.0.1 --port 8765 --workers 1
```

> Never store keys, SQLite databases, logs, backups, or real `.env` files inside source control or `frontend/`.
