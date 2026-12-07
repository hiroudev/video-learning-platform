"""Build subtitles (WebVTT cues) and chapters from a pipeline manifest.json.

Timing follows the pipeline's own SRT builder:
start = (scene.startFrame + segment.startFrame) / fps, end = start + segment.durationFrames / fps,
both rounded to milliseconds.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Cue:
    start: float
    end: float
    text: str


@dataclass
class Chapter:
    start: float
    title: str


class ManifestError(ValueError):
    pass


def _ms(frames: float, fps: float) -> float:
    return round(frames / fps * 1000) / 1000


def video_info(manifest: dict) -> dict:
    v = manifest.get("video")
    if not isinstance(v, dict) or not v.get("id"):
        raise ManifestError("manifest.video.id is missing")
    fps = v.get("fps")
    if not isinstance(fps, (int, float)) or fps <= 0:
        raise ManifestError("manifest.video.fps is missing or invalid")
    if not isinstance(manifest.get("scenes"), list):
        raise ManifestError("manifest.scenes is missing")
    return v


def build_cues(manifest: dict, field: str = "subtitle") -> list[Cue]:
    """One cue per segment. `field` selects the text ('subtitle', 'transcript', 'subtitle_zh')."""
    v = video_info(manifest)
    fps = float(v["fps"])
    cues: list[Cue] = []
    for scene in manifest["scenes"]:
        base = scene.get("startFrame", 0)
        for seg in scene.get("segments") or []:
            text = (seg.get(field) or "").strip()
            if not text:
                continue
            start_f = base + seg.get("startFrame", 0)
            start = _ms(start_f, fps)
            end = _ms(start_f + seg.get("durationFrames", 0), fps)
            if end <= start:
                raise ManifestError(f"segment {seg.get('id')} has no duration")
            cues.append(Cue(start, end, text))
    return cues


def has_field(manifest: dict, field: str) -> bool:
    return any(
        (seg.get(field) or "").strip()
        for scene in manifest.get("scenes") or []
        for seg in scene.get("segments") or []
    )


def _fmt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def to_vtt(cues: list[Cue]) -> str:
    out = ["WEBVTT", ""]
    for i, c in enumerate(cues, 1):
        text = c.text.replace("-->", "→").replace("\r", "")
        # a blank line would end the cue early
        text = "\n".join(ln for ln in text.split("\n") if ln.strip())
        out += [str(i), f"{_fmt(c.start)} --> {_fmt(c.end)}", text, ""]
    return "\n".join(out)


def parse_vtt(text: str) -> list[Cue]:
    """Parse a WebVTT file (enough for translated subtitle uploads)."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("WEBVTT"):
        raise ManifestError("not a WebVTT file (missing WEBVTT header)")
    cues: list[Cue] = []
    for block in text.split("\n\n")[1:]:
        lines = [ln for ln in block.split("\n") if ln.strip()]
        idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if idx is None:
            continue  # NOTE / STYLE / REGION blocks
        a, b = [p.strip().split(" ")[0] for p in lines[idx].split("-->", 1)]
        start, end = _parse_ts(a), _parse_ts(b)
        if end <= start:
            raise ManifestError(f"cue ends before it starts: {lines[idx]}")
        cues.append(Cue(start, end, "\n".join(lines[idx + 1:])))
    return cues


def _parse_ts(s: str) -> float:
    parts = s.split(":")
    try:
        if len(parts) == 3:
            h, m, sec = int(parts[0]), int(parts[1]), float(parts[2])
        elif len(parts) == 2:
            h, m, sec = 0, int(parts[0]), float(parts[1])
        else:
            raise ValueError
    except ValueError:
        raise ManifestError(f"bad timestamp {s!r}") from None
    return round((h * 3600 + m * 60 + sec) * 1000) / 1000


def build_chapters(manifest: dict, explicit: list[dict] | None = None) -> list[Chapter]:
    """Chapters from scenes.

    * explicit: [{"scene": "<scene id>", "title": "..."}] from publish.json wins.
    * 2+ distinct non-empty `chapter` values: consecutive scenes with the same value form a chapter.
    * 1 distinct value (episode title on every scene): one scene = one chapter, titled by heading/title.
    * Empty chapter: leading scenes -> "オープニング", trailing sources scene -> "出典",
      a divider in the middle joins the next chapter.
    """
    v = video_info(manifest)
    fps = float(v["fps"])
    scenes = manifest["scenes"]
    starts = {s.get("id"): _ms(s.get("startFrame", 0), fps) for s in scenes}

    if explicit:
        chapters = []
        for item in explicit:
            sid = item.get("scene")
            if sid not in starts:
                raise ManifestError(f"chapter scene {sid!r} is not in the manifest")
            chapters.append(Chapter(starts[sid], item["title"]))
        chapters.sort(key=lambda c: c.start)
        return chapters

    values = {(s.get("chapter") or "").strip() for s in scenes} - {""}
    per_scene = len(values) <= 1
    result: list[Chapter] = []
    pending_start: float | None = None  # start of an untitled divider waiting for the next chapter
    any_named = False

    for i, s in enumerate(scenes):
        start = starts[s.get("id")]
        name = (s.get("chapter") or "").strip()
        if per_scene:
            title = (s.get("heading") or s.get("title") or "").strip()
            if i == 0 and not name:
                title = "オープニング"
            if s.get("template") == "sources" and i == len(scenes) - 1:
                title = "出典"
            if not title:
                continue  # belongs to the previous chapter
            result.append(Chapter(start, title))
            continue

        if not name:
            if not any_named and result and s.get("template") != "sources":
                continue  # still in the opening (title, table of contents ...)
            if not result:
                if s.get("template") == "sources":
                    result.append(Chapter(start, "出典"))
                elif pending_start is None:
                    result.append(Chapter(start, "オープニング"))
            elif s.get("template") == "sources" and i == len(scenes) - 1:
                result.append(Chapter(start, "出典"))
            elif pending_start is None:
                pending_start = start
            continue
        if result and result[-1].title == name and pending_start is None:
            continue
        result.append(Chapter(pending_start if pending_start is not None else start, name))
        pending_start = None
        any_named = True

    # merge consecutive duplicates (e.g. opening repeated)
    merged: list[Chapter] = []
    for c in result:
        if merged and merged[-1].title == c.title:
            continue
        merged.append(c)
    if merged:
        merged[0].start = 0.0
    return merged
