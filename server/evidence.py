"""Repair evidence: photo validation, privacy scrubbing and GPS proximity.

Photos are checked by their magic bytes (not the client-supplied type), size-limited,
and JPEG metadata segments (EXIF: camera serial, exact GPS, timestamps) are removed
before anything is stored. No image library needed.
"""
from __future__ import annotations

import math

MAX_BYTES = 5 * 1024 * 1024


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def sniff_image(data: bytes) -> str | None:
    """Return 'jpg' | 'png' | 'webp' from magic bytes, or None if not an allowed image."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Drop APP1..APP15 and COM segments (EXIF/XMP/GPS/comments) from a JPEG, keep the image.

    Walks marker segments up to Start-Of-Scan; everything after SOS is entropy-coded image
    data and copied untouched. Malformed files are returned unchanged (still size-checked).
    """
    if data[:2] != b"\xff\xd8":
        return data
    out, i, n = bytearray(b"\xff\xd8"), 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return data
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0xDA:  # SOS: rest is image data
            out += data[i:]
            return bytes(out)
        if 0xD0 <= marker <= 0xD9 or marker == 0x01:  # standalone markers
            out += data[i:i + 2]
            i += 2
            continue
        seg_len = int.from_bytes(data[i + 2:i + 4], "big")
        if seg_len < 2 or i + 2 + seg_len > n:
            return data
        if not (0xE1 <= marker <= 0xEF or marker == 0xFE):
            out += data[i:i + 2 + seg_len]
        i += 2 + seg_len
    return data
