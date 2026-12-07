"""Service name, taglines and icon that admins set from the admin pages.

Values live in the site_setting table; the icon file lives in DATA_DIR/branding with
a content hash in its name, so it can be cached for long and replaced safely.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import struct
import time
from pathlib import Path

from flask import current_app, g

from .db import get_db, transaction, utcnow

KEYS = ("name", "tagline_ja", "tagline_zh", "icon", "design", "intro_video", "guide_video")
# learner-page designs: "classic" is the first design, kept so the site can switch back
DESIGNS = ("classic", "wide")
DEFAULT_DESIGN = "classic"
DESIGN_COOKIE = "design"
NAME_MAX = 30
TAGLINE_MAX = 30
ICON_MAX = 1024 * 1024
# raster images only: an SVG could carry scripts
ICON_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
ICON_MIN_PX = 16
ICON_MAX_PX = 4096
# an icon replaced less than this long ago may still be about to be saved by another worker
ICON_GC_GRACE = 3600
ICON_RE = re.compile(r"^icon-[0-9a-f]{16}\.(png|jpg|webp)$")


class SiteError(Exception):
    pass


def branding_dir() -> Path:
    return current_app.config["SETTINGS"].data_dir / "branding"


def load(conn: sqlite3.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM site_setting")}


def current() -> dict:
    """The settings for this request (read once per request)."""
    if "site" not in g:
        g.site = load(get_db())
    return g.site


def name() -> str:
    return current().get("name") or current_app.config["SETTINGS"].site_name


def intro_video_id() -> str:
    """The video shown on the welcome page and in the first-steps list ("" when none is chosen)."""
    return current().get("intro_video") or ""


def guide_video_id() -> str:
    """The how-to video linked from the welcome page ("" when none is chosen)."""
    return current().get("guide_video") or ""


def tagline(lang: str) -> str:
    return current().get("tagline_zh" if lang == "zh-CN" else "tagline_ja", "")


def site_design() -> str:
    value = current().get("design", "")
    return value if value in DESIGNS else DEFAULT_DESIGN


def design() -> str:
    """The design for this request: a preview chosen with ?design=… (kept in a cookie), else the site setting."""
    if "design" not in g:
        from flask import request
        chosen = request.args.get("design") or request.cookies.get(DESIGN_COOKIE)
        if request.args.get("design") == "default":
            chosen = None
        g.design = chosen if chosen in DESIGNS else site_design()
    return g.design


def icon_file() -> str:
    value = current().get("icon", "")
    return value if ICON_RE.match(value) else ""


def clean_line(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return "".join(ch for ch in text if ch >= " ")[:limit]


def sniff(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _png_size(data: bytes):
    """Walk every chunk: IHDR first, IEND last, nothing cut off."""
    pos, size, seen = 8, None, []
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if pos + 12 + length > len(data):
            return None
        if not seen and kind == b"IHDR" and length == 13:
            size = struct.unpack(">II", data[pos + 8:pos + 16])
        seen.append(kind)
        pos += 12 + length
        if kind == b"IEND":
            break
    if not seen or seen[0] != b"IHDR" or seen[-1] != b"IEND" or b"IDAT" not in seen or pos != len(data):
        return None
    return size


def _jpg_size(data: bytes):
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if length < 2 or pos + 2 + length > len(data):
            return None
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
            return w, h
        if marker == 0xDA:
            return None
        pos += 2 + length
    return None


def _webp_size(data: bytes):
    if struct.unpack("<I", data[4:8])[0] + 8 != len(data) or len(data) < 30:
        return None
    kind = data[12:16]
    if kind == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if kind == b"VP8L" and data[20] == 0x2F:
        b = int.from_bytes(data[21:25], "little")
        return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    return None


def image_size(data: bytes, ext: str):
    """Width and height when the file is structurally whole, else None. No decoder needed:
    the browser decodes it, and only admins can upload."""
    try:
        return {"png": _png_size, "jpg": _jpg_size, "webp": _webp_size}[ext](data)
    except (struct.error, IndexError):
        return None


def store_icon(data: bytes) -> str:
    if not data:
        raise SiteError("icon_empty")
    if len(data) > ICON_MAX:
        raise SiteError("icon_too_large")
    ext = sniff(data)
    if ext is None:
        raise SiteError("icon_type")
    size = image_size(data, ext)
    if size is None:
        raise SiteError("icon_broken")
    if not all(ICON_MIN_PX <= n <= ICON_MAX_PX for n in size):
        raise SiteError("icon_dimensions")
    filename = f"icon-{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    folder = branding_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / filename
    tmp = folder / f".{filename}.{secrets.token_hex(8)}.tmp"
    tmp.write_bytes(data)
    tmp.replace(target)  # same name means same bytes, so replacing is harmless
    return filename


def save(conn: sqlite3.Connection, values: dict, editor: str) -> None:
    now = utcnow()
    with transaction(conn):
        for key, value in values.items():
            if key not in KEYS:
                continue
            if value:
                conn.execute(
                    "INSERT INTO site_setting (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,"
                    " updated_at = excluded.updated_at", (key, value, editor, now))
            else:
                conn.execute("DELETE FROM site_setting WHERE key = ?", (key,))
    g.pop("site", None)


def remove_unused_icons(conn: sqlite3.Connection, *, grace: float = ICON_GC_GRACE) -> None:
    """Delete icons nobody uses. A file written recently is kept: another worker may have
    stored it and not yet saved its name."""
    folder = branding_dir()
    if not folder.is_dir():
        return
    keep = load(conn).get("icon", "")
    cutoff = time.time() - grace
    for p in folder.iterdir():
        try:
            old = p.stat().st_mtime < cutoff
        except FileNotFoundError:
            continue
        if p.is_file() and old and p.name != keep and (ICON_RE.match(p.name) or p.name.endswith(".tmp")):
            p.unlink(missing_ok=True)
