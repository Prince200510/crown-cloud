"""FastAPI application factory, strict security headers, exact CORS, and startup reconciliation lifespan."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.dependencies import AppRuntime
from app.api.errors import get_request_id, problem_response, register_exception_handlers
from app.api.routes import activity, auth, downloads, grants, monitoring, nodes, shares, trash, uploads, users
from app.config import KeyRing, Settings, get_settings
from app.db.engine import create_db_engine, make_session_factory, verify_db_startup
from app.services.audit import close_rotating_logger, configure_rotating_logger
from app.services.metrics import AppTransferCounters
from app.storage.reconciliation import reconcile_on_startup
from app.storage.transfers import UploadLockManager
from app.storage.volume import check_volume_health

ALLOWED_CORS_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ALLOWED_CORS_HEADERS = [
    "Content-Type",
    "X-CSRF-Token",
    "If-Match",
    "Idempotency-Key",
    "X-Part-SHA256",
    "Range",
]
EXPOSED_CORS_HEADERS = [
    "X-Request-Id",
    "ETag",
    "Content-Disposition",
    "Content-Range",
    "Accept-Ranges",
    "Retry-After",
    "Location",
]


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger = configure_rotating_logger(cfg.cc_log_dir)
        keyring = KeyRing.load(cfg.cc_key_file)
        engine = create_db_engine(cfg.db_path)
        try:
            startup_info = verify_db_startup(engine)
            store_uuid = str(startup_info["store_uuid"])
            health = check_volume_health(cfg, store_uuid)
            if not health.state_ok:
                raise RuntimeError(f"State volume check failed on startup: {health.reason}")
            sf = make_session_factory(engine)
            reconcile_on_startup(sf, cfg, logger=logger)
            app.state.runtime = AppRuntime(
                settings=cfg,
                keyring=keyring,
                engine=engine,
                session_factory=sf,
                store_uuid=store_uuid,
                logger=logger,
                upload_locks=UploadLockManager(),
                transfer_counters=AppTransferCounters(),
            )
            yield
        finally:
            engine.dispose()
            close_rotating_logger(logger)
    app = FastAPI(
        title="CrownCloud API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    register_exception_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cfg.cc_ui_origin],
        allow_credentials=True,
        allow_methods=ALLOWED_CORS_METHODS,
        allow_headers=ALLOWED_CORS_HEADERS,
        expose_headers=EXPOSED_CORS_HEADERS,
        max_age=600,
    )

    @app.middleware("http")
    async def security_headers_and_host_middleware(request: Request, call_next):
        rid = str(uuid.uuid4())
        request.state.request_id = rid

        if cfg.cc_env == "production":
            req_host = (request.headers.get("host") or "").strip().lower()
            expected_host = cfg.cc_api_host.strip().lower()
            if req_host != expected_host and req_host.split(":", 1)[0] != expected_host.split(":", 1)[0]:
                return problem_response(request, status=403, code="invalid_host", detail="Host header not allowed.")

        if request.method == "POST" and request.url.path == "/api/v1/auth/login":
            ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return problem_response(
                    request, status=415, code="unsupported_media_type", detail="Login accepts application/json only."
                )

        response = await call_next(request)
        if request.url.path.endswith("/thumb") and response.status_code == 200:
            response.headers["Cache-Control"] = "private, max-age=3600"
        else:
            response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Request-Id"] = get_request_id(request)
        # Ensure Vary includes Origin for exact-origin CORS responses
        vary = response.headers.get("Vary")
        if not vary:
            response.headers["Vary"] = "Origin"
        elif "origin" not in vary.lower():
            response.headers["Vary"] = f"{vary}, Origin"
        return response

    api_v1 = APIRouter(prefix="/api/v1")
    api_v1.include_router(auth.router)
    api_v1.include_router(users.router)
    api_v1.include_router(grants.router)
    api_v1.include_router(nodes.router)
    api_v1.include_router(uploads.router)
    api_v1.include_router(downloads.router)
    api_v1.include_router(trash.router)
    api_v1.include_router(monitoring.router)
    api_v1.include_router(activity.router)
    api_v1.include_router(shares.router)
    app.include_router(api_v1)

    return app


def get_asgi_app() -> FastAPI:
    return create_app()
