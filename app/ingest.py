"""Import publish bundles (publish.json + video.mp4 + poster.jpg + manifest.json [+ zh-CN.json]).

Run: python -m app ingest <bundle folder | folder of bundles>

Nothing is registered unless every check passes. Files are copied into a staging folder,
verified there (so a file changed during the copy is caught), turned into the served
version, and only then does the database switch to it in one transaction.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import time
import uuid

try:  # file locks: fcntl on Linux and macOS, msvcrt on Windows
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
    import msvcrt
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from . import manifest as mf
from .config import Settings
from .db import transaction, utcnow
from .mp4probe import MP4Error, check_web_mp4, probe

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
REQUIRED_FILES = {"video.mp4", "poster.jpg", "manifest.json"}
KANA = re.compile(r"[぀-ヿ]")
# characters used only in Traditional Chinese (a short, conservative list)
TRADITIONAL = set("這們說個會與為時開發來對學們國後過還體點們從進當動長現實應問題經歡請讓頭邊關認識覺")


class BundleError(Exception):
    pass


@dataclass
class Result:
    bundle: Path
    status: str  # ok | skipped | error
    message: str
    video_id: str | None = None
    build_id: str | None = None
    bundle_rev: int | None = None


@dataclass
class Prepared:
    meta: dict
    manifest: dict
    zh: dict | None
    duration: float
    ja_cues: list = field(default_factory=list)
    zh_cues: list = field(default_factory=list)
    chapters: list = field(default_factory=list)  # (key, start, title_ja, title_zh)
    has_transcript: bool = False


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _schema_errors(validator: Draft202012Validator, data) -> list[str]:
    errs = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message}" for e in errs[:10]]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_bundles(path: Path) -> list[Path]:
    """A bundle folder, or a folder whose children are bundles (or pipeline video folders)."""
    path = path.resolve()
    if (path / "publish.json").is_file():
        return [path]
    found = []
    for child in sorted(p for p in path.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for cand in (child, child / "out" / "publish"):
            if (cand / "publish.json").is_file():
                found.append(cand)
                break
    return found


@contextmanager
def ingest_lock(settings: Settings):
    lock_dir = settings.data_dir / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / "ingest.lock").open("w") as fh:
        try:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise BundleError("another ingest is running") from None
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_UN)
            else:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def ingest_path(conn: sqlite3.Connection, settings: Settings, path: Path) -> list[Result]:
    bundles = find_bundles(path)
    if not bundles:
        return [Result(path, "error", "no publish.json found")]
    with ingest_lock(settings):
        return [ingest_bundle(conn, settings, b) for b in bundles]


def ingest_bundle(conn: sqlite3.Connection, settings: Settings, bundle: Path) -> Result:
    started = utcnow()
    log_id = conn.execute(
        "INSERT INTO ingest_log (started_at, bundle_path, status) VALUES (?, ?, 'running') RETURNING id",
        (started, _display_path(bundle)),
    ).fetchone()[0]
    result = Result(bundle, "error", "")
    staging: Path | None = None
    try:
        meta = _load_publish(bundle)
        result.video_id, result.build_id, result.bundle_rev = meta["video_id"], meta["build_id"], meta["bundle_rev"]
        current = conn.execute("SELECT bundle_rev, build_id, video_sha256 FROM video WHERE id = ?",
                               (meta["video_id"],)).fetchone()
        if current and meta["bundle_rev"] <= current["bundle_rev"]:
            result.status = "skipped"
            result.message = f"bundle_rev {meta['bundle_rev']} is not newer than the ingested {current['bundle_rev']}"
            return result
        if current and current["build_id"] == meta["build_id"] and current["video_sha256"] and \
                current["video_sha256"] != meta["files"]["video.mp4"]["sha256"]:
            raise BundleError("video.mp4 changed but build_id did not: a new video needs a new build_id")
        _collect_retired(conn, settings)

        video_root = settings.media_root / "videos" / meta["video_id"]
        video_root.mkdir(parents=True, exist_ok=True)
        staging = video_root / f".staging-{uuid.uuid4().hex[:8]}"
        staging.mkdir()
        for name in meta["files"]:
            _copy_regular(bundle / name, staging / name)
        _verify_files(meta, staging)
        prepared = _prepare(meta, staging, settings)
        _write_outputs(prepared, staging)

        version_dir = video_root / f"{meta['build_id']}-r{meta['bundle_rev']}"
        if version_dir.exists():  # left over from an attempt that never reached the database
            if conn.execute("SELECT 1 FROM video WHERE media_dir = ?",
                            (version_dir.relative_to(settings.media_root).as_posix(),)).fetchone():
                raise BundleError(f"{version_dir.name} is already in use")
            shutil.rmtree(version_dir)
        staging.rename(version_dir)
        staging = None
        rel = version_dir.relative_to(settings.media_root).as_posix()
        old_dir = _register(conn, prepared, rel)
        if old_dir and old_dir != rel:
            # keep the replaced version for a while: players that are open keep streaming it
            conn.execute("INSERT OR REPLACE INTO retired_media VALUES (?, ?, ?)",
                         (old_dir, meta["video_id"], time.time()))
        result.status = "ok"
        result.message = "updated" if current else "registered as draft"
        return result
    except (BundleError, mf.ManifestError, MP4Error, OSError, json.JSONDecodeError) as exc:
        result.status = "error"
        result.message = str(exc)
        return result
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        conn.execute(
            "UPDATE ingest_log SET finished_at = ?, video_id = ?, build_id = ?, bundle_rev = ?, status = ?, message = ? WHERE id = ?",
            (utcnow(), result.video_id, result.build_id, result.bundle_rev, result.status, result.message[:2000], log_id),
        )


RETIRED_KEEP_SECONDS = 24 * 3600


def _collect_retired(conn: sqlite3.Connection, settings: Settings) -> None:
    """Delete replaced media folders older than a day."""
    for row in conn.execute("SELECT rel_path FROM retired_media WHERE retired_at < ?",
                            (time.time() - RETIRED_KEEP_SECONDS,)).fetchall():
        target = (settings.media_root / row["rel_path"]).resolve()
        if settings.media_root.resolve() in target.parents:
            shutil.rmtree(target, ignore_errors=True)
        conn.execute("DELETE FROM retired_media WHERE rel_path = ?", (row["rel_path"],))


def _display_path(p: Path) -> str:
    # keep logs free of home-directory paths
    try:
        return "~/" + p.resolve().relative_to(Path.home()).as_posix()
    except ValueError:
        return p.as_posix()


def _load_publish(bundle: Path) -> dict:
    try:
        meta = json.loads((bundle / "publish.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"publish.json is not valid JSON: {exc}") from None
    errors = _schema_errors(_validator("publish.schema.json"), meta)
    if errors:
        raise BundleError("publish.json does not match the schema: " + "; ".join(errors))
    files = set(meta["files"])
    present = {p.name for p in bundle.iterdir() if p.name != "publish.json" and not p.name.startswith(".")}
    if files != present:
        missing, extra = sorted(files - present), sorted(present - files)
        raise BundleError(f"bundle files do not match publish.json files (missing {missing}, extra {extra})")
    want = set(meta["translations"])
    if ("zh-CN" in want) != ("zh-CN.json" in files):
        raise BundleError("translations and zh-CN.json in files do not agree")
    return meta


def _copy_regular(src: Path, dst: Path) -> None:
    if src.is_symlink() or not src.is_file():
        raise BundleError(f"{src.name} is not a regular file")
    shutil.copyfile(src, dst)


def _verify_files(meta: dict, staging: Path) -> None:
    for name, info in meta["files"].items():
        path = staging / name
        size = path.stat().st_size
        if size != info["bytes"]:
            raise BundleError(f"{name}: size {size} does not match publish.json ({info['bytes']})")
        digest = sha256_file(path)
        if digest != info["sha256"]:
            raise BundleError(f"{name}: sha256 does not match publish.json")


def _prepare(meta: dict, staging: Path, settings: Settings) -> Prepared:
    tol = settings.duration_tolerance
    info = probe(staging / "video.mp4")
    problems = check_web_mp4(info)
    v = info.video
    fv = meta["files"]["video.mp4"]
    if v and (v.width, v.height) != (fv["width"], fv["height"]):
        problems.append(f"video is {v.width}x{v.height}, publish.json says {fv['width']}x{fv['height']}")
    if problems:
        raise BundleError("video.mp4: " + "; ".join(problems))
    duration = info.duration
    if abs(duration - fv["duration_sec"]) > tol:
        raise BundleError(f"video.mp4 is {duration:.2f}s, publish.json files says {fv['duration_sec']}s")

    manifest = json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
    mv = mf.video_info(manifest)
    if mv["id"] != meta["video_id"]:
        raise BundleError(f"manifest video.id {mv['id']!r} does not match video_id {meta['video_id']!r}")
    m_duration = mv.get("durationSeconds") or mv.get("durationFrames", 0) / float(mv["fps"])
    for label, value in (("manifest", m_duration), ("publish.json duration_sec", meta["duration_sec"])):
        if abs(duration - value) > tol:
            raise BundleError(f"video.mp4 is {duration:.2f}s but {label} is {value:.2f}s (different build?)")
    scene_ids = [s.get("id") for s in manifest["scenes"]]
    if len(scene_ids) != len(set(scene_ids)) or None in scene_ids:
        raise BundleError("manifest scene ids must be present and unique")
    segment_ids = [seg.get("id") for s in manifest["scenes"] for seg in s.get("segments") or []]
    if len(segment_ids) != len(set(segment_ids)) or None in segment_ids:
        raise BundleError("manifest segment ids are missing or not unique")

    p = Prepared(meta=meta, manifest=manifest, zh=None, duration=duration)
    # spoken text: transcript first; legacy manifests fall back to speech subtitles
    if mf.has_field(manifest, "transcript"):
        p.ja_cues = _cues_with_ids(manifest, "transcript")
        p.has_transcript = True
    elif meta["subtitle_kind"] == "speech":
        p.ja_cues = _cues_with_ids(manifest, "subtitle")
        p.has_transcript = True
    if p.ja_cues and p.ja_cues[-1][1].end > duration + 0.05:
        raise BundleError(f"last subtitle ends at {p.ja_cues[-1][1].end:.2f}s, after the video ({duration:.2f}s)")

    scenes = {s.get("id"): i for i, s in enumerate(manifest["scenes"])}
    fps = float(mv["fps"])
    last = -1
    seen = set()
    for i, ch in enumerate(meta["chapters"]):
        idx = scenes.get(ch["start_scene"])
        if idx is None:
            raise BundleError(f"chapter {ch['id']}: scene {ch['start_scene']!r} is not in the manifest")
        if (i == 0 and idx != 0) or idx <= last or ch["id"] in seen:
            raise BundleError("chapters must start at the first scene, follow scene order and have unique ids")
        last = idx
        seen.add(ch["id"])
        start = round(manifest["scenes"][idx].get("startFrame", 0) / fps * 1000) / 1000
        p.chapters.append([ch["id"], start, ch["title"], ""])

    if "zh-CN" in meta["translations"]:
        p.zh = _load_zh(meta, staging, manifest, segment_ids, p)
    return p


def _cues_with_ids(manifest: dict, field: str) -> list[tuple[str, mf.Cue]]:
    out = []
    fps = float(manifest["video"]["fps"])
    for scene in manifest["scenes"]:
        base = scene.get("startFrame", 0)
        for seg in scene.get("segments") or []:
            text = (seg.get(field) or "").strip()
            if not text:
                continue
            start = round((base + seg.get("startFrame", 0)) / fps * 1000) / 1000
            end = round((base + seg.get("startFrame", 0) + seg.get("durationFrames", 0)) / fps * 1000) / 1000
            if end <= start:
                raise BundleError(f"segment {seg.get('id')} has no duration")
            out.append((seg["id"], mf.Cue(start, end, text)))
    return out


def _load_zh(meta: dict, staging: Path, manifest: dict, segment_ids: list, p: Prepared) -> dict:
    zh = json.loads((staging / "zh-CN.json").read_text(encoding="utf-8"))
    errors = _schema_errors(_validator("zh-CN.schema.json"), zh)
    if errors:
        raise BundleError("zh-CN.json does not match the schema: " + "; ".join(errors))
    if zh["video_id"] != meta["video_id"] or zh["source_build_id"] != meta["build_id"]:
        raise BundleError("zh-CN.json video_id / source_build_id do not match publish.json")
    if set(zh["segments"]) != set(segment_ids):
        raise BundleError("zh-CN.json segments must cover every manifest segment id exactly")
    if set(zh["chapters"]) != {c[0] for c in p.chapters}:
        raise BundleError("zh-CN.json chapters must cover every chapter id exactly")
    if len(zh["notices"]) != len(meta["notices"]):
        raise BundleError("zh-CN.json notices must have the same count as publish.json notices")
    for key in ("title", "audience", "summary"):
        if zh[key]["ja"] != meta[key]:
            raise BundleError(f"zh-CN.json {key}.ja does not match publish.json (translation is out of date)")
    if (zh["subtitle"] is None) != (meta["subtitle"] is None) or (
        zh["subtitle"] and zh["subtitle"]["ja"] != meta["subtitle"]
    ):
        raise BundleError("zh-CN.json subtitle.ja does not match publish.json")
    for pair, ja in zip(zh["notices"], meta["notices"]):
        if pair["ja"] != ja:
            raise BundleError("zh-CN.json notices[].ja do not match publish.json")
    for ch in p.chapters:
        if zh["chapters"][ch[0]]["ja"] != ch[2]:
            raise BundleError(f"zh-CN.json chapter {ch[0]} ja does not match publish.json")
        ch[3] = zh["chapters"][ch[0]]["zh"]
    if p.has_transcript and mf.has_field(manifest, "transcript"):
        ja_by_id = {sid: c.text for sid, c in p.ja_cues}
        for sid, pair in zh["segments"].items():
            if sid in ja_by_id and pair["ja"] != ja_by_id[sid]:
                raise BundleError(f"zh-CN.json segment {sid} ja does not match the transcript")
    texts = [pair["zh"] for pair in zh["segments"].values()]
    texts += [zh[k]["zh"] for k in ("title", "audience", "summary")] + [n["zh"] for n in zh["notices"]]
    for t in texts:
        if KANA.search(t):
            raise BundleError(f"zh-CN.json contains kana: {t[:30]!r}")
        if TRADITIONAL & set(t):
            raise BundleError(f"zh-CN.json contains Traditional Chinese characters: {t[:30]!r}")
    timing = {sid: c for sid, c in _cues_with_ids(manifest, "transcript" if mf.has_field(manifest, "transcript") else "subtitle")}
    fps = float(manifest["video"]["fps"])
    for scene in manifest["scenes"]:
        base = scene.get("startFrame", 0)
        for seg in scene.get("segments") or []:
            text = zh["segments"][seg["id"]]["zh"].strip()
            cue = timing.get(seg["id"])
            if cue is None:
                start = round((base + seg.get("startFrame", 0)) / fps * 1000) / 1000
                cue = mf.Cue(start, round((base + seg.get("startFrame", 0) + seg.get("durationFrames", 0)) / fps * 1000) / 1000, "")
            p.zh_cues.append((seg["id"], mf.Cue(cue.start, cue.end, text)))
    return zh


def _write_outputs(p: Prepared, staging: Path) -> None:
    if p.ja_cues:
        (staging / "subtitles.ja.vtt").write_text(mf.to_vtt([c for _, c in p.ja_cues]), encoding="utf-8")
    if p.zh_cues:
        (staging / "subtitles.zh-CN.vtt").write_text(mf.to_vtt([c for _, c in p.zh_cues]), encoding="utf-8")


def _locked(row) -> set:
    return set(json.loads(row["locked_fields"])) if row else set()


def _register(conn: sqlite3.Connection, p: Prepared, media_dir: str) -> str | None:
    """Switch the database to the new version. Returns the previous media_dir."""
    meta, zh = p.meta, p.zh
    now = utcnow()
    zh_val = (lambda k: (zh[k]["zh"] if zh and zh.get(k) else ""))
    with transaction(conn):
        series = meta["series"]
        if series:
            srow = conn.execute("SELECT * FROM series WHERE id = ?", (series["id"],)).fetchone()
            pipeline = {"title_ja": series["title"], "project": meta["project"]["id"], "total_episodes": series["total"]}
            if srow is None:
                conn.execute(
                    "INSERT INTO series (id, project, title_ja, total_episodes, created_at, updated_at, updated_by)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'ingest')",
                    (series["id"], pipeline["project"], pipeline["title_ja"], pipeline["total_episodes"], now, now),
                )
            else:
                locked = _locked(srow)
                sets = {k: v for k, v in pipeline.items() if k not in locked}
                if sets:
                    conn.execute(
                        f"UPDATE series SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                        (*sets.values(), series["id"]),
                    )

        row = conn.execute("SELECT * FROM video WHERE id = ?", (meta["video_id"],)).fetchone()
        old_dir = row["media_dir"] if row else None
        pipeline_fields = {
            "series_id": series["id"] if series else None,
            "episode_no": series["episode"] if series else None,
            "project": meta["project"]["id"],
            "title_ja": meta["title"],
            "subtitle_ja": meta["subtitle"] or "",
            "summary_ja": meta["summary"],
            "audience_ja": meta["audience"],
            "notices_ja": json.dumps(meta["notices"], ensure_ascii=False),
            "sources": json.dumps(meta["sources"], ensure_ascii=False),
            "subtitle_kind": meta["subtitle_kind"],
            "authors": json.dumps(meta["authors"], ensure_ascii=False),
            "title_zh": zh_val("title"),
            "subtitle_zh": zh_val("subtitle"),
            "summary_zh": zh_val("summary"),
            "audience_zh": zh_val("audience"),
            "notices_zh": json.dumps([n["zh"] for n in zh["notices"]] if zh else [], ensure_ascii=False),
        }
        system_fields = {
            "language": meta["language"],
            "duration": p.duration,
            "build_id": meta["build_id"],
            "bundle_rev": meta["bundle_rev"],
            "media_dir": media_dir,
            "video_sha256": meta["files"]["video.mp4"]["sha256"],
            "zh_status": ("reviewed" if zh["reviewed"] else "machine") if zh else "none",
            "has_transcript": int(bool(p.ja_cues)),
            "has_poster": 1,
            "ingested_at": now,
        }
        if row is None:
            cols = {**pipeline_fields, **system_fields, "id": meta["video_id"], "is_published": 0,
                    "created_at": now, "updated_at": now, "updated_by": "ingest",
                    "sort_order": _next_sort(conn)}
            conn.execute(
                f"INSERT INTO video ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values())
            )
        else:
            locked = _locked(row)
            sets = {k: v for k, v in pipeline_fields.items() if k not in locked}
            sets.update(system_fields)
            conn.execute(
                f"UPDATE video SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                (*sets.values(), meta["video_id"]),
            )
            if row["build_id"] != meta["build_id"]:
                _rebase_progress(conn, meta["video_id"], meta["build_id"], row["duration"], p.duration)

        vid = meta["video_id"]
        conn.execute("DELETE FROM chapter WHERE video_id = ?", (vid,))
        conn.executemany(
            "INSERT INTO chapter (video_id, idx, key, start, title_ja, title_zh) VALUES (?, ?, ?, ?, ?, ?)",
            [(vid, i, *c) for i, c in enumerate(p.chapters)],
        )
        conn.execute("DELETE FROM cue WHERE video_id = ?", (vid,))
        scene_of = {seg["id"]: s["id"] for s in p.manifest["scenes"] for seg in s.get("segments") or []}
        for lang, cues in (("ja", p.ja_cues), ("zh-CN", p.zh_cues)):
            conn.executemany(
                "INSERT INTO cue (video_id, lang, idx, scene, segment, start, end, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(vid, lang, i, scene_of.get(sid, ""), sid, c.start, c.end, c.text) for i, (sid, c) in enumerate(cues)],
            )
        conn.execute("DELETE FROM subtitle_track WHERE video_id = ?", (vid,))
        if p.ja_cues:
            conn.execute(
                "INSERT INTO subtitle_track VALUES (?, 'ja', ?, 0)", (vid, f"{media_dir}/subtitles.ja.vtt")
            )
        if p.zh_cues:
            conn.execute(
                "INSERT INTO subtitle_track VALUES (?, 'zh-CN', ?, ?)",
                (vid, f"{media_dir}/subtitles.zh-CN.vtt", 0 if zh["reviewed"] else 1),
            )
    return old_dir


def _next_sort(conn) -> int:
    return (conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM video").fetchone()[0] or 0) + 10


def _rebase_progress(conn, video_id: str, build_id: str, old_duration: float, new_duration: float) -> None:
    """A new build: keep completion; restart the position if the length changed."""
    if math.isclose(old_duration, new_duration, abs_tol=0.5):
        conn.execute("UPDATE progress SET build_id = ? WHERE video_id = ?", (build_id, video_id))
    else:
        conn.execute(
            "UPDATE progress SET build_id = ?, position = 0, played = '[]', played_seconds = 0 WHERE video_id = ?",
            (build_id, video_id),
        )


# ---------------------------------------------------------------------------
# Helper to build a bundle from loose files (legacy videos, videos made outside the pipeline)

def make_bundle(out_dir: Path, *, video: Path, poster: Path, manifest_path: Path, meta: dict,
                zh_path: Path | None = None) -> Path:
    """Write a bundle folder. `meta` holds the publish.json fields that are not derived from files
    (project, series, title, subtitle, audience, summary, authors, subtitle_kind, notices, sources, chapters?,
    bundle_rev?, build_id?). Chapters default to the automatic rules in manifest.build_chapters."""
    from datetime import datetime, timezone

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mv = mf.video_info(manifest)
    for src, name in ((video, "video.mp4"), (poster, "poster.jpg"), (manifest_path, "manifest.json")):
        shutil.copyfile(src, out_dir / name)
    if zh_path:
        shutil.copyfile(zh_path, out_dir / "zh-CN.json")
    info = probe(out_dir / "video.mp4")
    v = info.video
    files = {
        "video.mp4": {"sha256": sha256_file(out_dir / "video.mp4"), "bytes": (out_dir / "video.mp4").stat().st_size,
                      "duration_sec": round(info.duration, 2), "width": v.width if v else 0, "height": v.height if v else 0},
    }
    for name in ("poster.jpg", "manifest.json") + (("zh-CN.json",) if zh_path else ()):
        files[name] = {"sha256": sha256_file(out_dir / name), "bytes": (out_dir / name).stat().st_size}

    chapters = meta.get("chapters")
    if not chapters:
        auto = mf.build_chapters(manifest)
        starts = {round(s.get("startFrame", 0) / float(mv["fps"]) * 1000) / 1000: s["id"] for s in manifest["scenes"]}
        chapters = []
        for i, c in enumerate(auto):
            scene = manifest["scenes"][0]["id"] if i == 0 else starts.get(c.start)
            if scene is None:
                continue
            chapters.append({"id": f"ch{i}", "start_scene": scene, "title": c.title})
    stamp = datetime.fromtimestamp(os.path.getmtime(video), timezone.utc).strftime("%Y%m%dT%H%M%S")
    duration = mv.get("durationSeconds") or mv["durationFrames"] / float(mv["fps"])
    publish = {
        "schema_version": 1,
        "video_id": mv["id"],
        "build_id": meta.get("build_id") or f"{stamp}-{mv['id']}",
        "bundle_rev": meta.get("bundle_rev", 1),
        "published_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "project": meta["project"],
        "series": meta.get("series"),
        "title": meta.get("title") or mv["title"],
        "subtitle": meta.get("subtitle"),
        "audience": meta["audience"],
        "summary": meta["summary"],
        "authors": meta["authors"],
        "language": "ja",
        "duration_sec": round(duration, 2),
        "subtitle_kind": meta.get("subtitle_kind", "speech"),
        "notices": meta.get("notices", []),
        "sources": meta.get("sources", []),
        "chapters": chapters,
        "files": files,
        "translations": ["zh-CN"] if zh_path else [],
    }
    errors = _schema_errors(_validator("publish.schema.json"), publish)
    if errors:
        raise BundleError("generated publish.json is invalid: " + "; ".join(errors))
    tmp = out_dir / "publish.json.tmp"
    tmp.write_text(json.dumps(publish, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.rename(out_dir / "publish.json")
    return out_dir
