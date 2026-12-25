"""Windows-safe filename validation, NFC+casefold normalization, blind suffixing, and Content-Disposition."""

from __future__ import annotations

import secrets
import unicodedata
from urllib.parse import quote

WINDOWS_FORBIDDEN_CHARS = frozenset('<>:"/\\|?*')
WINDOWS_RESERVED_STEMS = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        "COM¹",
        "COM²",
        "COM³",
        "LPT¹",
        "LPT²",
        "LPT³",
    }
)
BIDI_CONTROL_POINTS = frozenset(
    {
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0x200E,
        0x200F,
    }
)


class InvalidNameError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_and_normalize_name(raw: str, *, max_length: int = 255) -> tuple[str, str]:
    """Normalize to NFC, reject all Windows/NTFS unsafe names, and return (display_name, casefold_key)."""
    if not isinstance(raw, str):
        raise InvalidNameError("invalid_name", "Name must be a string.")
    name = unicodedata.normalize("NFC", raw)
    if not name:
        raise InvalidNameError("empty_name", "Name cannot be empty.")
    if len(name) > max_length:
        raise InvalidNameError("name_too_long", f"Name exceeds maximum length of {max_length} characters.")
    if name in {".", ".."}:
        raise InvalidNameError("invalid_windows_name", "Name cannot be '.' or '..'.")
    if name.endswith(" ") or name.endswith("."):
        raise InvalidNameError("invalid_windows_name", "Name cannot end with a space or dot.")
    if name.startswith("/") or name.startswith("\\"):
        raise InvalidNameError("invalid_windows_name", "Absolute paths are not permitted.")

    for ch in name:
        cp = ord(ch)
        if cp < 0x20 or cp == 0x7F:
            raise InvalidNameError("control_character", "Name cannot contain control or NUL characters.")
        if cp in BIDI_CONTROL_POINTS:
            raise InvalidNameError("bidi_override", "Name cannot contain bidirectional override characters.")
        if ch in WINDOWS_FORBIDDEN_CHARS:
            raise InvalidNameError(
                "invalid_windows_name",
                "Name cannot contain path separators, colons (ADS), or Windows-forbidden characters.",
            )

    stem = name.split(".", 1)[0].upper()
    if stem in WINDOWS_RESERVED_STEMS:
        raise InvalidNameError("invalid_windows_name", "Name uses a reserved Windows device name.")

    return name, name.casefold()


def apply_blind_suffix(validated_name: str, *, is_file: bool) -> tuple[str, str]:
    """Inject CSPRNG `-{8 hex}` suffix before reserving name on W-only blind submissions."""
    suffix = f"-{secrets.token_hex(4)}"
    if is_file and "." in validated_name and not validated_name.startswith("."):
        stem, ext = validated_name.rsplit(".", 1)
        ext_part = f".{ext}"
        max_stem = 255 - len(suffix) - len(ext_part)
        if max_stem < 1:
            candidate = f"upload{suffix}"[:255]
        else:
            candidate = f"{stem[:max_stem]}{suffix}{ext_part}"
    else:
        max_base = 255 - len(suffix)
        candidate = f"{validated_name[:max_base]}{suffix}"
    return validate_and_normalize_name(candidate)


def safe_content_disposition(filename: str, *, inline: bool) -> str:
    """Build RFC 5987 safe Content-Disposition header immune to CR/LF/quote injection."""
    disposition = "inline" if inline else "attachment"
    ascii_fallback = "".join(
        ch if 0x20 <= ord(ch) <= 0x7E and ch not in {'"', "\\", ";"} else "_"
        for ch in filename
    ).strip() or "download"
    utf8_encoded = quote(filename, safe="")
    return f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}'
