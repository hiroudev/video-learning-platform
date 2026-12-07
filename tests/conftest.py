"""Fixtures: a fictional tiny bundle built in a temp folder (no real videos in the repository)."""
from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

from app.config import Settings


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def make_mp4(path: Path, duration: float = 12.0, *, faststart: bool = True, vcodec=b"avc1", acodec=b"mp4a",
             width=1280, height=720) -> None:
    """A structurally valid MP4 header (no real frames) good enough for the box parser."""
    ts = 1000
    mvhd = box(b"mvhd", b"\x00\x00\x00\x00" + struct.pack(">IIII", 0, 0, ts, int(duration * ts)) + b"\x00" * 80)

    def trak(handler: bytes, codec: bytes, w=0, h=0):
        tkhd = box(b"tkhd", b"\x00\x00\x00\x00" + b"\x00" * 72 + struct.pack(">II", w << 16, h << 16))
        mdhd = box(b"mdhd", b"\x00\x00\x00\x00" + struct.pack(">IIII", 0, 0, ts, int(duration * ts)) + b"\x00" * 4)
        hdlr = box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 12)
        stsd = box(b"stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + struct.pack(">I", 16) + codec + b"\x00" * 8)
        stbl = box(b"stbl", stsd)
        minf = box(b"minf", stbl)
        mdia = box(b"mdia", mdhd + hdlr + minf)
        return box(b"trak", tkhd + mdia)

    moov = box(b"moov", mvhd + trak(b"vide", vcodec, width, height) + trak(b"soun", acodec))
    ftyp = box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41")
    mdat = box(b"mdat", b"\x00" * 64)
    path.write_bytes(ftyp + (moov + mdat if faststart else mdat + moov))


def make_manifest(video_id="demo-01", fps=30, transcript=True) -> dict:
    def seg(sid, start, dur, text):
        s = {"id": sid, "startFrame": start, "durationFrames": dur, "subtitle": text, "narration": text}
        if transcript:
            s["transcript"] = text
        return s

    return {
        "video": {"id": video_id, "title": "デモ 第1回", "fps": fps, "width": 1920, "height": 1080,
                  "language": "ja-JP", "durationFrames": 360, "durationSeconds": 12.0},
        "scenes": [
            {"id": "s1", "template": "title", "heading": "はじめに", "startFrame": 0, "durationFrames": 120,
             "segments": [seg("s1-1", 15, 90, "これはデモです。")]},
            {"id": "s2", "template": "bullets", "chapter": "1 本題", "title": "本題", "startFrame": 120,
             "durationFrames": 150, "segments": [seg("s2-1", 15, 60, "生産性の話をします。"), seg("s2-2", 80, 60, "UIの例です。")]},
            {"id": "s3", "template": "bullets", "chapter": "2 まとめ", "title": "まとめ", "startFrame": 270,
             "durationFrames": 90, "segments": [seg("s3-1", 10, 70, "まとめます。")]},
        ],
    }


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_bundle(folder: Path, *, video_id="demo-01", build_id="20261206T080000-demo-01", rev=1,
                 duration=12.0, zh: dict | None = None, manifest: dict | None = None, series=True, **over) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    make_mp4(folder / "video.mp4", duration)
    (folder / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
    (folder / "manifest.json").write_text(json.dumps(manifest or make_manifest(video_id), ensure_ascii=False))
    files = {
        "video.mp4": {"sha256": sha(folder / "video.mp4"), "bytes": (folder / "video.mp4").stat().st_size,
                      "duration_sec": duration, "width": 1280, "height": 720},
        "poster.jpg": {"sha256": sha(folder / "poster.jpg"), "bytes": (folder / "poster.jpg").stat().st_size},
        "manifest.json": {"sha256": sha(folder / "manifest.json"), "bytes": (folder / "manifest.json").stat().st_size},
    }
    if zh is not None:
        (folder / "zh-CN.json").write_text(json.dumps(zh, ensure_ascii=False))
        files["zh-CN.json"] = {"sha256": sha(folder / "zh-CN.json"), "bytes": (folder / "zh-CN.json").stat().st_size}
    meta = {
        "schema_version": 1, "video_id": video_id, "build_id": build_id, "bundle_rev": rev,
        "published_at": "2026-12-06T09:00:00+09:00",
        "project": {"id": "demo", "title": "デモ"},
        "series": {"id": "demo", "title": "デモ講座", "episode": 1, "total": 3} if series else None,
        "title": "デモ講座 第1回", "subtitle": "はじめの一歩", "audience": "全社員", "summary": "デモの概要です。", "authors": [{"name": "制作チーム", "role": "制作"}],
        "language": "ja", "duration_sec": duration, "subtitle_kind": "speech", "notices": ["数値は例です"],
        "sources": [{"title": "架空の資料", "url": None, "date": None}],
        "chapters": [{"id": "opening", "start_scene": "s1", "title": "オープニング"},
                     {"id": "ch1", "start_scene": "s2", "title": "本題"},
                     {"id": "ch2", "start_scene": "s3", "title": "まとめ"}],
        "files": files, "translations": ["zh-CN"] if zh is not None else [],
    }
    meta.update(over)
    (folder / "publish.json").write_text(json.dumps(meta, ensure_ascii=False))
    return folder


def zh_for(build_id="20261206T080000-demo-01", video_id="demo-01", reviewed=False) -> dict:
    return {
        "schema_version": 1, "lang": "zh-CN", "video_id": video_id, "source_build_id": build_id, "reviewed": reviewed,
        "title": {"ja": "デモ講座 第1回", "zh": "演示课程 第1讲"},
        "subtitle": {"ja": "はじめの一歩", "zh": "第一步"},
        "audience": {"ja": "全社員", "zh": "全体员工"},
        "summary": {"ja": "デモの概要です。", "zh": "演示的简介。"},
        "notices": [{"ja": "数値は例です", "zh": "数值为示例"}],
        "chapters": {"opening": {"ja": "オープニング", "zh": "开场"}, "ch1": {"ja": "本題", "zh": "正题"},
                     "ch2": {"ja": "まとめ", "zh": "总结"}},
        "segments": {"s1-1": {"ja": "これはデモです。", "zh": "这是演示。"},
                     "s2-1": {"ja": "生産性の話をします。", "zh": "谈谈生产效率。"},
                     "s2-2": {"ja": "UIの例です。", "zh": "UI的例子。"},
                     "s3-1": {"ja": "まとめます。", "zh": "总结一下。"}},
    }


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings.from_env({
        "VLP_DATA_DIR": str(tmp_path / "data"),
        "VLP_SECRET_KEY": "x" * 40,
        "VLP_ADMIN_PASSWORD": "admin-pass",
        "VLP_ADMIN_ALLOWED_NETWORKS": "127.0.0.1/32,10.0.0.0/8",
    })


@pytest.fixture
def conn(settings):
    from app.db import connect, migrate

    c = connect(settings.database_path)
    migrate(c)
    yield c
    c.close()


@pytest.fixture
def app(settings):
    from app import create_app

    a = create_app(settings)
    a.config["TESTING"] = True
    return a


@pytest.fixture
def client(app):
    return app.test_client()
