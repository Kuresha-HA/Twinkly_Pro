"""Pure-Python security and input validators for Twinkly Pro (no HA imports)."""

from __future__ import annotations

import ipaddress
from pathlib import Path
import re

_RFC1123_HOSTNAME_RE = re.compile(
    r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$"
)
_FORBIDDEN_HOST_CHARS = frozenset("@/\\?#:")


def is_valid_device_host(host: str) -> bool:
    """Validate that `host` is a bare IPv4/IPv6 address or RFC-1123 hostname (prevents URL/SSRF injection)."""
    if not isinstance(host, str):
        return False
    clean = host.strip()
    if not clean or len(clean) > 253:
        return False
    if any(ch.isspace() for ch in clean):
        return False

    # Allow bare IPv4 or IPv6 literals before rejecting ':' (IPv6 uses colons).
    try:
        ipaddress.ip_address(clean)
        return True
    except ValueError:
        pass

    if any(ch in _FORBIDDEN_HOST_CHARS for ch in clean):
        return False
    return bool(_RFC1123_HOSTNAME_RE.match(clean))


def resolve_safe_media_path(media_root: Path, subpath: str) -> Path | None:
    """Resolve `subpath` strictly inside `media_root` (blocks traversal, symlinks outside root, nulls)."""
    if not isinstance(subpath, str) or not subpath:
        return None
    if "\x00" in subpath or "\\" in subpath or subpath.startswith("/"):
        return None
    parts = subpath.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None

    try:
        root = media_root.resolve()
        target = (root / subpath).resolve()
    except OSError:
        return None

    if not target.is_relative_to(root):
        return None
    try:
        return target if target.is_file() else None
    except OSError:
        return None
