"""Real host telemetry (psutil), app transfer byte counters, WAL size, and loopback tunnel readiness."""

from __future__ import annotations

import platform
import socket
import sqlite3
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from app.config import Settings
from app.db.models import format_utc_iso, utc_now_iso

# Warm up psutil CPU counter once on import so readings reflect real intervals
psutil.cpu_percent(interval=None)


class AppTransferCounters:
    """Thread-safe application-level bytes sent/received counters (distinct from OS NIC counters)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bytes_sent = 0
        self._bytes_received = 0

    def add_sent(self, n: int) -> None:
        if n > 0:
            with self._lock:
                self._bytes_sent += n

    def add_received(self, n: int) -> None:
        if n > 0:
            with self._lock:
                self._bytes_received += n

    def snapshot(self) -> tuple[int, int]:
        with self._lock:
            return self._bytes_sent, self._bytes_received


def get_wal_size_bytes(db_path: Path) -> int:
    wal = Path(f"{db_path}-wal")
    try:
        return wal.stat().st_size if wal.is_file() else 0
    except OSError:
        return 0


def query_windows_service_status(service_name: str = "CrownCloud") -> str:
    """Read-only Windows service state query without elevation."""
    if sys.platform != "win32":
        return "unknown"
    try:
        proc = subprocess.run(
            ["sc.exe", "query", service_name],
            capture_output=True,
            text=True,
            timeout=3,
            shell=False,
            check=False,
        )
        out = proc.stdout.upper()
        if "RUNNING" in out:
            return "running"
        if "STOPPED" in out:
            return "stopped"
        return "unknown"
    except Exception:
        return "unknown"


async def probe_tunnel_ready(settings: Settings) -> bool | None:
    """Poll loopback-only cloudflared readiness URL if configured; return None if unconfigured/unreachable."""
    if not settings.cc_tunnel_metrics_url:
        return None
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(settings.cc_tunnel_metrics_url)
            return resp.status_code == 200
    except Exception:
        return False


def get_physical_volume_metrics(settings: Settings) -> dict[str, Any] | None:
    try:
        usage = psutil.disk_usage(str(settings.cc_storage_root))
        return {
            "total_bytes": int(usage.total),
            "used_bytes": int(usage.used),
            "free_bytes": int(usage.free),
            "used_percent": round(float(usage.percent), 2),
            "min_free_reserve_bytes": int(settings.cc_min_free_bytes),
        }
    except OSError:
        return None


async def collect_admin_device_metrics(
    settings: Settings,
    counters: AppTransferCounters,
) -> dict[str, Any]:
    mem = psutil.virtual_memory()
    net = psutil.net_io_counters()
    boot_dt = datetime.fromtimestamp(psutil.boot_time(), tz=UTC)
    app_sent, app_recv = counters.snapshot()
    tunnel_ready = await probe_tunnel_ready(settings)

    return {
        "sampled_at": utc_now_iso(),
        "hostname": socket.gethostname(),
        "os_version": f"{platform.system()} {platform.release()} ({platform.version()})",
        "cpu_percent": round(float(psutil.cpu_percent(interval=None)), 2),
        "memory_total_bytes": int(mem.total),
        "memory_used_bytes": int(mem.used),
        "boot_time": format_utc_iso(boot_dt),
        "machine_net_bytes_sent": int(net.bytes_sent) if net else 0,
        "machine_net_bytes_recv": int(net.bytes_recv) if net else 0,
        "app_bytes_sent": app_sent,
        "app_bytes_received": app_recv,
        "service_status": query_windows_service_status(),
        "tunnel_ready": tunnel_ready,
        # Never elevate to read SMART; null unless a trusted read-only non-elevated source is wired
        "smart_status": None,
        "sqlite_version": sqlite3.sqlite_version,
        "wal_size_bytes": get_wal_size_bytes(settings.db_path),
    }
