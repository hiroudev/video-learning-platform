"""Tiny MP4 (ISO BMFF) inspector: duration, codecs, size and faststart.

Reads box headers only, so it needs no ffprobe on the server.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta"}


class MP4Error(ValueError):
    pass


@dataclass
class Track:
    handler: str = ""          # 'vide' / 'soun'
    codec: str = ""            # sample entry fourcc, e.g. 'avc1', 'mp4a'
    width: int = 0
    height: int = 0
    duration: float = 0.0


@dataclass
class MP4Info:
    duration: float
    faststart: bool
    brands: list = field(default_factory=list)
    tracks: list = field(default_factory=list)

    @property
    def video(self) -> Track | None:
        return next((t for t in self.tracks if t.handler == "vide"), None)

    @property
    def audio(self) -> Track | None:
        return next((t for t in self.tracks if t.handler == "soun"), None)


def _iter_boxes(f, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            break
        size, kind = struct.unpack(">I4s", header)
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            raise MP4Error(f"corrupt box {kind!r} at {pos}")
        yield kind, pos, hdr, size
        pos += size


def probe(path: Path) -> MP4Info:
    path = Path(path)
    end = path.stat().st_size
    with path.open("rb") as f:
        top = list(_iter_boxes(f, 0, end))
        kinds = [k for k, *_ in top]
        if b"ftyp" not in kinds or b"moov" not in kinds:
            raise MP4Error("not an MP4 file (ftyp/moov missing)")
        moov = next(b for b in top if b[0] == b"moov")
        mdat_positions = [pos for k, pos, *_ in top if k == b"mdat"]
        faststart = bool(mdat_positions) and moov[1] < min(mdat_positions)

        ftyp = next(b for b in top if b[0] == b"ftyp")
        f.seek(ftyp[1] + ftyp[2])
        data = f.read(ftyp[3] - ftyp[2])
        brands = [data[i:i + 4].decode("latin-1") for i in range(0, len(data), 4) if i != 4]

        info = MP4Info(duration=0.0, faststart=faststart, brands=brands)
        _, mpos, mhdr, msize = moov
        for kind, pos, hdr, size in _iter_boxes(f, mpos + mhdr, mpos + msize):
            if kind == b"mvhd":
                info.duration = _read_duration(f, pos + hdr)
            elif kind == b"trak":
                info.tracks.append(_read_trak(f, pos + hdr, pos + size))
    return info


def _read_duration(f, pos: int) -> float:
    f.seek(pos)
    version = f.read(1)[0]
    f.read(3)
    if version == 1:
        _, _, timescale, duration = struct.unpack(">QQIQ", f.read(28))
    else:
        _, _, timescale, duration = struct.unpack(">IIII", f.read(16))
    return duration / timescale if timescale else 0.0


def _read_trak(f, start: int, end: int) -> Track:
    track = Track()

    def walk(s: int, e: int):
        for kind, pos, hdr, size in _iter_boxes(f, s, e):
            body = pos + hdr
            if kind in CONTAINERS:
                walk(body, pos + size)
            elif kind == b"tkhd":
                f.seek(body)
                version = f.read(1)[0]
                f.seek(body + (88 if version == 1 else 76))
                w, h = struct.unpack(">II", f.read(8))
                track.width, track.height = w >> 16, h >> 16
            elif kind == b"mdhd":
                track.duration = _read_duration(f, body)
            elif kind == b"hdlr":
                f.seek(body + 8)
                track.handler = f.read(4).decode("latin-1")
            elif kind == b"stsd":
                f.seek(body + 8)  # version/flags + entry count
                entry = f.read(8)
                if len(entry) == 8:
                    track.codec = entry[4:8].decode("latin-1")

    walk(start, end)
    return track


def check_web_mp4(info: MP4Info) -> list[str]:
    """Problems that stop the file from being served as is."""
    problems = []
    v, a = info.video, info.audio
    if v is None:
        problems.append("no video track")
    elif v.codec not in {"avc1", "avc3"}:
        problems.append(f"video codec is {v.codec or 'unknown'}, expected H.264 (avc1)")
    if a is None:
        problems.append("no audio track")
    elif a.codec != "mp4a":
        problems.append(f"audio codec is {a.codec or 'unknown'}, expected AAC (mp4a)")
    if not info.faststart:
        problems.append("moov box is after mdat (not faststart)")
    if info.duration <= 0:
        problems.append("duration is zero")
    return problems
