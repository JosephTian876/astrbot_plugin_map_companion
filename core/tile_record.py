"""One file per tile. The checksum binds the key, metadata and payload."""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import BinaryIO

MAX_SINGLE_ENTRY_BYTES = 4 * 1024 * 1024
_MAX_HEADER_BYTES = 2048
_CHECKSUM_BYTES = 16


def _checksum(digest: str, header: bytes, payload: bytes) -> bytes:
    checksum = hashlib.blake2b(bytes.fromhex(digest), digest_size=_CHECKSUM_BYTES)
    checksum.update(header)
    checksum.update(payload)
    return checksum.digest()


def write_record(out: BinaryIO, digest: str, payload: bytes, ctype: str, expires_at: float) -> int:
    meta = {
        "content_type": ctype,
        "size_bytes": len(payload),
        "expires_at": expires_at,
        "stored_at": time.time(),
    }
    header = json.dumps(meta, separators=(",", ":"), allow_nan=False).encode() + b"\n"
    if len(header) > _MAX_HEADER_BYTES:
        raise ValueError("Oversized tile metadata")
    out.write(header)
    out.write(payload)
    out.write(_checksum(digest, header, payload))
    return out.tell()


def read_record(path: Path, digest: str) -> tuple[bytes, str, float]:
    with path.open("rb") as stream:
        header = stream.readline(_MAX_HEADER_BYTES)
        if not header.endswith(b"\n"):
            raise ValueError("Incomplete tile metadata")
        meta = json.loads(header)
        if not isinstance(meta, dict):
            raise ValueError("Invalid tile metadata")
        size = meta.get("size_bytes")
        expires_at = meta.get("expires_at")
        ctype = meta.get("content_type")
        if (type(size) is not int or not 0 < size <= MAX_SINGLE_ENTRY_BYTES
                or type(expires_at) not in (int, float) or not math.isfinite(expires_at)
                or expires_at < 0 or (expires_at and expires_at <= time.time())
                or not isinstance(ctype, str) or not ctype):
            raise ValueError("Invalid or expired tile metadata")
        payload = stream.read(size)
        checksum = stream.read(_CHECKSUM_BYTES + 1)
        if len(payload) != size or checksum != _checksum(digest, header, payload):
            raise ValueError("Damaged tile record")
        return payload, ctype, expires_at
