"""Fail-closed local offline malware scanner interface (cloud sample submission disabled)."""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.config import Settings


@dataclass(frozen=True, slots=True)
class ScanResult:
    verdict: Literal["clean", "infected", "timeout", "error"]
    code: str
    detail: str


def _infer_kind(settings: Settings) -> str:
    if settings.cc_scanner_kind != "auto":
        return settings.cc_scanner_kind
    if settings.cc_scanner_path is None:
        return "unconfigured"
    exe = settings.cc_scanner_path.name.lower()
    if "mpcmdrun" in exe:
        return "defender"
    if "clam" in exe:
        return "clamav"
    return "command"


def scan_file_sync(settings: Settings, target_path: Path) -> ScanResult:
    """Execute configured local malware scanner synchronously with strict timeout and fail-closed semantics."""
    kind = _infer_kind(settings)

    if kind == "disabled_for_dev":
        if settings.cc_env == "production":
            return ScanResult("error", "scanner_disabled_in_prod", "Scanner cannot be disabled in production.")
        return ScanResult("clean", "dev_scanner_bypass", "Development scanner bypass active.")

    if settings.cc_scanner_path is None or not settings.cc_scanner_path.is_file():
        return ScanResult("error", "scanner_unavailable", "Configured local malware scanner binary not found.")

    if not target_path.is_file():
        return ScanResult("error", "staging_missing", "Staging file missing prior to scan.")

    scanner_exe = str(settings.cc_scanner_path)
    file_arg = str(target_path)

    if kind == "defender":
        # Windows Defender offline file scan; -DisableRemediation prevents Defender from mutating staging directly
        cmd = [scanner_exe, "-Scan", "-ScanType", "3", "-File", file_arg, "-DisableRemediation"]
        infected_codes = {2}
    elif kind == "clamav":
        cmd = [scanner_exe, "--no-summary", "--infected", file_arg]
        infected_codes = {1}
    else:
        cmd = [scanner_exe, file_arg]
        infected_codes = {1, 2}

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=settings.cc_scan_timeout_seconds,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ScanResult("timeout", "scanner_timeout", "Malware scan exceeded configured timeout.")
    except OSError:
        return ScanResult("error", "scanner_exec_failed", "Failed to execute local malware scanner.")

    if proc.returncode == 0:
        return ScanResult("clean", "scan_clean", "Local malware scan passed.")
    if proc.returncode in infected_codes:
        return ScanResult("infected", "malware_detected", "File rejected by local malware scanner.")
    return ScanResult("error", "scanner_error", f"Local malware scanner exited with status {proc.returncode}.")


async def scan_file(settings: Settings, target_path: Path) -> ScanResult:
    """Run local malware scan off the asyncio event loop."""
    return await asyncio.to_thread(scan_file_sync, settings, target_path)
