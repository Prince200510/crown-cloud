"""Streaming SHA-256 verification, magic-byte MIME sniffing, preview safety, and no-clobber publish."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from app.storage.volume import assert_no_reparse_ancestors, is_reparse_point

STREAM_BUFFER_BYTES = 262_144  # 256 KiB flat memory buffer
MAX_INLINE_IMAGE_BYTES = 25 * 1024 * 1024  # 25 MiB bounded inline preview

SAFE_INLINE_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
SAFE_INLINE_MEDIA_MIMES = frozenset({"video/mp4", "video/webm", "audio/mpeg", "audio/ogg", "audio/wav"})
SAFE_INLINE_PDF_MIMES = frozenset({"application/pdf"})

ACTIVE_OR_UNSAFE_MIMES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "application/xml",
        "text/xml",
        "text/javascript",
        "application/javascript",
        "application/x-msdownload",
        "application/octet-stream",
    }
)


def stream_file_sha256_and_size(path: Path) -> tuple[str, int]:
    """Compute (lowercase_hex_sha256, exact_byte_count) using flat O(1) memory."""
    hasher = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(STREAM_BUFFER_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
    return hasher.hexdigest(), total


def sniff_mime_type(path: Path, filename: str) -> str:
    """Detect file MIME type from leading magic bytes; never blindly trust client headers."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "application/octet-stream"

    if not head:
        guessed, _ = mimetypes.guess_type(filename)
        if guessed in {"text/plain"}:
            return "text/plain"
        return "application/octet-stream"

    # Magic-byte signatures
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/mp4"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if head.startswith(b"MZ"):
        return "application/x-msdownload"
    if head.startswith(b"PK\x03\x04"):
        return "application/zip"

    # Check active web content (HTML/SVG/XML/scripts) even if disguised with safe extension
    sample_lower = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if sample_lower.startswith((b"<!doctype html", b"<html", b"<script", b"<iframe")):
        return "text/html"
    if sample_lower.startswith(b"<svg") or b"<svg" in sample_lower[:512]:
        return "image/svg+xml"
    if sample_lower.startswith(b"<?xml"):
        if b"<svg" in sample_lower:
            return "image/svg+xml"
        if b"<html" in sample_lower or b"xhtml" in sample_lower:
            return "application/xhtml+xml"
        return "application/xml"

    # Plain UTF-8 text check (no NUL bytes)
    if b"\x00" not in head:
        try:
            head.decode("utf-8")
            ext = Path(filename).suffix.lower()
            if ext in {".html", ".htm"}:
                return "text/html"
            if ext in {".svg", ".svgz"}:
                return "image/svg+xml"
            if ext in {".js", ".mjs", ".cjs"}:
                return "application/javascript"
            if ext in {".txt", ".md", ".csv", ".json", ".log"}:
                return "text/plain"
        except UnicodeDecodeError:
            pass

    return "application/octet-stream"


@dataclass(frozen=True, slots=True)
class PreviewPolicy:
    inline: bool
    content_type: str
    csp: str


def classify_preview_policy(detected_mime: str | None, filename: str, byte_count: int) -> PreviewPolicy:
    """Determine whether `/preview` may render inline or must force attachment download."""
    mime = (detected_mime or "application/octet-stream").lower()
    ext = Path(filename).suffix.lower()
    guessed_ext, _ = mimetypes.guess_type(filename)

    # Never inline HTML, SVG, scripts, executables, or unknown binary
    if mime in ACTIVE_OR_UNSAFE_MIMES or ext in {".html", ".htm", ".xhtml", ".svg", ".svgz", ".xml", ".js", ".mjs", ".exe", ".dll", ".bat", ".ps1"}:
        return PreviewPolicy(
            inline=False,
            content_type="application/octet-stream",
            csp="default-src 'none'; sandbox",
        )

    # Reject extension vs magic-byte mismatches (e.g., PNG magic bytes with .html, or PDF disguised as .png)
    if guessed_ext and guessed_ext.lower() != mime:
        # Allow minor jpeg/jpg & mp4 aliases handled by mimetypes; otherwise force attachment
        compatible = {
            ("image/jpeg", "image/jpg"),
            ("audio/mpeg", "audio/mp3"),
            ("video/mp4", "audio/mp4"),
        }
        if (mime, guessed_ext.lower()) not in compatible and (guessed_ext.lower(), mime) not in compatible:
            return PreviewPolicy(
                inline=False,
                content_type="application/octet-stream",
                csp="default-src 'none'; sandbox",
            )

    if mime in SAFE_INLINE_IMAGE_MIMES and byte_count <= MAX_INLINE_IMAGE_BYTES:
        return PreviewPolicy(inline=True, content_type=mime, csp="default-src 'none'; sandbox")

    if mime in SAFE_INLINE_PDF_MIMES:
        return PreviewPolicy(inline=True, content_type=mime, csp="default-src 'none'; sandbox")

    if mime in SAFE_INLINE_MEDIA_MIMES:
        return PreviewPolicy(inline=True, content_type=mime, csp="default-src 'none'; sandbox")

    if mime == "text/plain" and byte_count <= 2 * 1024 * 1024:
        return PreviewPolicy(inline=True, content_type="text/plain; charset=utf-8", csp="default-src 'none'; sandbox")

    return PreviewPolicy(
        inline=False,
        content_type="application/octet-stream",
        csp="default-src 'none'; sandbox",
    )


def atomic_publish_no_clobber(src_part: Path, dst_object: Path, *, storage_root: Path) -> None:
    """Publish staged file to immutable object path on the same NTFS volume without ever overwriting an existing object."""
    assert_no_reparse_ancestors(src_part, storage_root)
    dst_object.parent.mkdir(parents=True, exist_ok=True)
    assert_no_reparse_ancestors(dst_object.parent, storage_root)
    if is_reparse_point(src_part):
        raise PermissionError("Staging file is a reparse point")
    if dst_object.exists():
        raise FileExistsError(f"Immutable object destination already exists: {dst_object.name}")
    if sys.platform == "win32":
        # On Windows, os.rename calls MoveFileExW(src, dst, 0): atomic same-volume move, strictly no-clobber
        # (raises FileExistsError if dst exists), and works under restricted low-privilege service accounts.
        os.rename(src_part, dst_object)
    else:
        os.link(src_part, dst_object)
        try:
            src_part.unlink()
        except OSError:
            # Destination already holds immutable bytes; reconciliation will clean residual staging file safely.
            pass
