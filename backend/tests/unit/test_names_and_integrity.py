"""Unit tests for Windows-safe names, blind suffixing, MIME sniffing, preview safety, ranges, and no-clobber."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.storage.integrity import (
    atomic_publish_no_clobber,
    classify_preview_policy,
    sniff_mime_type,
    stream_file_sha256_and_size,
)
from app.storage.names import (
    InvalidNameError,
    apply_blind_suffix,
    safe_content_disposition,
    validate_and_normalize_name,
)
from app.storage.transfers import TransferError, parse_single_byte_range


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        ".",
        "..",
        "CON",
        "con.txt",
        "PRN",
        "AUX.pdf",
        "NUL",
        "COM1",
        "com9.log",
        "LPT1",
        "COM¹.txt",
        "folder/sub",
        r"folder\sub",
        "../secret.txt",
        r"C:\Windows\win.ini",
        "file.txt:hiddenstream",
        "trailing-dot.",
        "trailing-space ",
        "has\x00nul.txt",
        "has\x1fctrl.txt",
        "bidi\u202eevil.exe",
        "bad<char>.txt",
        "bad|pipe.txt",
        "bad?query.txt",
        "bad*star.txt",
        "a" * 256,
    ],
)
def test_invalid_windows_names_rejected(bad_name: str) -> None:
    with pytest.raises(InvalidNameError):
        validate_and_normalize_name(bad_name)


def test_nfc_and_casefold_normalization() -> None:
    nfc_name, nfc_key = validate_and_normalize_name("Caf\u00e9.PDF")
    nfd_name, nfd_key = validate_and_normalize_name("Cafe\u0301.pdf")
    assert nfc_name == "Caf\u00e9.PDF"
    assert nfd_name == "Caf\u00e9.pdf"
    assert nfc_key == nfd_key == "caf\u00e9.pdf"


def test_blind_suffix_preserves_extension_and_length_cap() -> None:
    n1, k1 = apply_blind_suffix("report.pdf", is_file=True)
    n2, k2 = apply_blind_suffix("report.pdf", is_file=True)
    assert n1.endswith(".pdf") and n1.startswith("report-")
    assert k1 != k2

    long_name = ("x" * 250) + ".docx"
    sn, _ = apply_blind_suffix(long_name, is_file=True)
    assert len(sn) <= 255 and sn.endswith(".docx")


def test_safe_content_disposition_prevents_header_injection() -> None:
    hdr = safe_content_disposition('evil"; filename="pwn.exe', inline=False)
    assert hdr.startswith("attachment; ")
    assert "\r" not in hdr and "\n" not in hdr
    assert 'filename="evil__ filename=_pwn.exe"' in hdr


def test_magic_byte_sniffing_and_preview_safety(tmp_path: Path) -> None:
    # Genuine PNG -> inline allowed
    png = tmp_path / "photo.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    mime = sniff_mime_type(png, "photo.png")
    assert mime == "image/png"
    pol = classify_preview_policy(mime, "photo.png", png.stat().st_size)
    assert pol.inline is True and pol.content_type == "image/png"

    # HTML disguised as .png -> MUST force attachment
    fake_png = tmp_path / "evil.png"
    fake_png.write_bytes(b"<!DOCTYPE html><script>alert(1)</script>")
    mime_evil = sniff_mime_type(fake_png, "evil.png")
    assert mime_evil == "text/html"
    pol_evil = classify_preview_policy(mime_evil, "evil.png", fake_png.stat().st_size)
    assert pol_evil.inline is False

    # SVG -> MUST force attachment even with .svg extension
    svg = tmp_path / "vector.svg"
    svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>')
    mime_svg = sniff_mime_type(svg, "vector.svg")
    assert mime_svg == "image/svg+xml"
    assert classify_preview_policy(mime_svg, "vector.svg", svg.stat().st_size).inline is False

    # PDF -> inline allowed with strict sandbox CSP
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n%test\n")
    mime_pdf = sniff_mime_type(pdf, "doc.pdf")
    assert mime_pdf == "application/pdf"
    pol_pdf = classify_preview_policy(mime_pdf, "doc.pdf", pdf.stat().st_size)
    assert pol_pdf.inline is True and "sandbox" in pol_pdf.csp

    # PDF disguised as .png (extension mismatch) -> MUST force attachment
    pol_mismatch = classify_preview_policy("application/pdf", "disguised.png", 100)
    assert pol_mismatch.inline is False


def test_single_byte_range_parser() -> None:
    assert parse_single_byte_range("bytes=0-9", 100) == (0, 9)
    assert parse_single_byte_range("bytes=90-", 100) == (90, 99)
    assert parse_single_byte_range("bytes=-10", 100) == (90, 99)
    assert parse_single_byte_range("bytes=0-500", 100) == (0, 99)

    for bad in ("bytes=0-1,2-3", "bytes=100-105", "bytes=20-10", "bytes=-0", "items=0-5"):
        with pytest.raises(TransferError) as exc:
            parse_single_byte_range(bad, 100)
        assert exc.value.status_code == 416

    with pytest.raises(TransferError) as exc0:
        parse_single_byte_range("bytes=0-0", 0)
    assert exc0.value.status_code == 416


def test_atomic_publish_no_clobber(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    objects = tmp_path / "objects" / "aa" / "bb"
    staging.mkdir(parents=True)
    src = staging / "1.part"
    dst = objects / "1"
    src.write_bytes(b"immutable-bytes")

    atomic_publish_no_clobber(src, dst, storage_root=tmp_path)
    assert dst.read_bytes() == b"immutable-bytes"
    assert not src.exists()

    # Second publish targeting same object ID MUST fail with FileExistsError (never overwrite!)
    src2 = staging / "2.part"
    src2.write_bytes(b"overwrite-attempt")
    with pytest.raises(FileExistsError):
        atomic_publish_no_clobber(src2, dst, storage_root=tmp_path)
    assert dst.read_bytes() == b"immutable-bytes"

    sha, sz = stream_file_sha256_and_size(dst)
    assert sz == len(b"immutable-bytes") and len(sha) == 64
