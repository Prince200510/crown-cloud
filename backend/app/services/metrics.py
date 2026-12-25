"""Real host telemetry (psutil), app transfer byte counters, WAL size, and loopback tunnel readiness."""

from __future__ import annotations

import os
import platform
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from app.config import Settings
from app.db.models import format_utc_iso, utc_now_iso

psutil.cpu_percent(interval=None)
psutil.cpu_percent(interval=None, percpu=True)
_PROCESS = psutil.Process(os.getpid())
_PROCESS.cpu_percent(interval=None)
_PROCESS_START_MONO = time.monotonic()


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
    """Poll loopback-only readiness URL if configured; return None if unconfigured/unreachable."""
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
        target = settings.cc_local_drive_root or settings.cc_storage_root
        usage = psutil.disk_usage(str(target))
        return {
            "total_bytes": int(usage.total),
            "used_bytes": int(usage.used),
            "free_bytes": int(usage.free),
            "used_percent": round(float(usage.percent), 2),
            "min_free_reserve_bytes": int(settings.cc_min_free_bytes),
        }
    except OSError:
        return None


def _collect_volumes() -> list[dict[str, Any]]:
    volumes: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        for part in psutil.disk_partitions(all=False):
            mp = part.mountpoint
            if not mp or mp in seen or "cdrom" in (part.opts or "").lower():
                continue
            seen.add(mp)
            try:
                u = psutil.disk_usage(mp)
                volumes.append(
                    {
                        "mountpoint": mp,
                        "fstype": part.fstype or "unknown",
                        "total_bytes": int(u.total),
                        "used_bytes": int(u.used),
                        "free_bytes": int(u.free),
                        "used_percent": round(float(u.percent), 1),
                    }
                )
            except OSError:
                continue
    except Exception:
        pass
    return volumes


def _collect_network_interfaces() -> list[dict[str, Any]]:
    interfaces: list[dict[str, Any]] = []
    try:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, st in stats.items():
            if not st.isup or name.lower().startswith("loopback"):
                continue
            ipv4 = None
            for a in addrs.get(name, []):
                if a.family == socket.AF_INET and not a.address.startswith("127."):
                    ipv4 = a.address
                    break
            if ipv4 is None:
                continue
            interfaces.append(
                {
                    "name": name,
                    "ipv4": ipv4,
                    "speed_mbps": int(st.speed) if st.speed else 0,
                    "is_up": bool(st.isup),
                }
            )
    except Exception:
        pass
    return interfaces


def _collect_services_health() -> list[dict[str, str]]:
    watched = [
        ("CrownCloud", "CrownCloud API"),
        ("CrownCloudCaddy", "Caddy Web Proxy"),
        ("Tailscale", "Tailscale Mesh"),
        ("W32Time", "Windows Time Sync"),
    ]
    return [{"name": svc, "label": label, "status": query_windows_service_status(svc)} for svc, label in watched]


async def collect_admin_device_metrics(
    settings: Settings,
    counters: AppTransferCounters,
) -> dict[str, Any]:
    mem = psutil.virtual_memory()

    swap_total = 0
    swap_used = 0
    swap_percent = 0.0
    try:
        swap = psutil.swap_memory()
        swap_total = int(swap.total)
        swap_used = int(swap.used)
        swap_percent = round(float(swap.percent), 1)
    except Exception:
        pass

    net_sent = 0
    net_recv = 0
    try:
        net = psutil.net_io_counters()
        if net is not None:
            net_sent = int(net.bytes_sent)
            net_recv = int(net.bytes_recv)
    except Exception:
        pass

    disk_read = 0
    disk_write = 0
    try:
        disk_io = psutil.disk_io_counters()
        if disk_io is not None:
            disk_read = int(disk_io.read_bytes)
            disk_write = int(disk_io.write_bytes)
    except Exception:
        pass

    boot_ts = psutil.boot_time()
    boot_dt = datetime.fromtimestamp(boot_ts, tz=UTC)
    uptime_seconds = max(0, int(time.time() - boot_ts))
    app_sent, app_recv = counters.snapshot()
    tunnel_ready = await probe_tunnel_ready(settings)

    per_core: list[float] = []
    try:
        per_core = [round(float(v), 1) for v in psutil.cpu_percent(interval=None, percpu=True)]
    except Exception:
        per_core = []
    try:
        cpu_overall = (
            round(sum(per_core) / len(per_core), 2)
            if per_core
            else round(float(psutil.cpu_percent(interval=None)), 2)
        )
    except Exception:
        cpu_overall = 0.0

    cpu_freq_mhz: float | None = None
    try:
        freq = psutil.cpu_freq()
        if freq and freq.current:
            cpu_freq_mhz = round(float(freq.current), 1)
    except Exception:
        cpu_freq_mhz = None

    battery_percent: float | None = None
    power_plugged: bool | None = None
    try:
        batt = psutil.sensors_battery()
        if batt is not None:
            battery_percent = round(float(batt.percent), 1)
            power_plugged = bool(batt.power_plugged)
    except Exception:
        pass

    active_conns = 0
    try:
        active_conns = sum(1 for c in psutil.net_connections(kind="tcp") if c.status == "ESTABLISHED")
    except Exception:
        active_conns = 0

    proc_rss = 0
    proc_cpu = 0.0
    proc_threads = 0
    try:
        proc_rss = int(_PROCESS.memory_info().rss)
        proc_cpu = round(float(_PROCESS.cpu_percent(interval=None)), 1)
        proc_threads = int(_PROCESS.num_threads())
    except Exception:
        pass

    services = _collect_services_health()
    api_status = next((s["status"] for s in services if s["name"] == "CrownCloud"), "unknown")

    return {
        "sampled_at": utc_now_iso(),
        "hostname": socket.gethostname(),
        "os_version": f"{platform.system()} {platform.release()} ({platform.version()})",
        "cpu_percent": cpu_overall,
        "cpu_per_core": per_core,
        "cpu_cores_logical": int(psutil.cpu_count(logical=True) or len(per_core) or 1),
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "cpu_freq_mhz": cpu_freq_mhz,
        "memory_total_bytes": int(mem.total),
        "memory_used_bytes": int(mem.used),
        "memory_available_bytes": int(mem.available),
        "memory_percent": round(float(mem.percent), 1),
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
        "swap_percent": swap_percent,
        "boot_time": format_utc_iso(boot_dt),
        "uptime_seconds": uptime_seconds,
        "machine_net_bytes_sent": net_sent,
        "machine_net_bytes_recv": net_recv,
        "disk_read_bytes": disk_read,
        "disk_write_bytes": disk_write,
        "app_bytes_sent": app_sent,
        "app_bytes_received": app_recv,
        "service_status": api_status,
        "services": services,
        "volumes": _collect_volumes(),
        "network_interfaces": _collect_network_interfaces(),
        "active_connections": active_conns,
        "process_rss_bytes": proc_rss,
        "process_cpu_percent": proc_cpu,
        "process_threads": proc_threads,
        "process_uptime_seconds": max(0, int(time.monotonic() - _PROCESS_START_MONO)),
        "battery_percent": battery_percent,
        "power_plugged": power_plugged,
        "tunnel_ready": tunnel_ready,
        "smart_status": None,
        "sqlite_version": sqlite3.sqlite_version,
        "wal_size_bytes": get_wal_size_bytes(settings.db_path),
    }
