"""Learner ids and viewing progress."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata

from .db import transaction, utcnow

LEARNER_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,63}$")
COMPLETE_RATIO = 0.9
MAX_RANGES_PER_POST = 200


def normalize_learner_id(raw: str) -> str | None:
    """Trim, fold full-width to half-width (NFKC) and upper-case. None when not acceptable."""
    if raw is None:
        return None
    value = unicodedata.normalize("NFKC", raw).strip().upper()
    value = re.sub(r"\s+", "", value)
    return value if LEARNER_ID_RE.match(value) else None


def clean_display_name(raw: str | None) -> str:
    value = unicodedata.normalize("NFKC", raw or "").strip()
    value = "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")
    return value[:40]


def upsert_learner(conn: sqlite3.Connection, learner_id: str, display_name: str | None) -> None:
    now = utcnow()
    with transaction(conn):
        row = conn.execute("SELECT display_name FROM learner WHERE id = ?", (learner_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO learner (id, display_name, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
                (learner_id, display_name or "", now, now),
            )
        else:
            name = display_name if display_name else row["display_name"]
            conn.execute("UPDATE learner SET display_name = ?, last_seen_at = ? WHERE id = ?", (name, now, learner_id))


def merge_ranges(ranges: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for start, end in sorted(([float(a), float(b)] for a, b in ranges if b > a), key=lambda r: r[0]):
        if out and start <= out[-1][1] + 0.5:  # bridge tiny gaps between timeupdate events
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [[round(a, 2), round(b, 2)] for a, b in out]


def total(ranges: list[list[float]]) -> float:
    return round(sum(b - a for a, b in ranges), 2)


class ProgressError(ValueError):
    pass


def save_progress(conn: sqlite3.Connection, learner_id: str, video_id: str, *, build_id: str,
                  position: float, ranges: list, client_ts_ms: int, reset_gen: int,
                  session: tuple[str, str] | None = None) -> dict:
    """Merge a progress report from the player.

    * ranges: [[start, end], ...] actually played since the last report (seconds).
    * The newest client timestamp wins for the position (several tabs).
    * Completion = merged played time >= 90% of the duration; it is never cleared by re-watching.
    * session: (session id, generation) of the browser; checked again under the write lock, so a
      learner switch that lands while this request runs is not overtaken (stale_session).
    * Everything is checked inside the write transaction, so an ingest or a reset that happens
      meanwhile is seen (stale players get stale_build / stale_reset).
    """
    if not isinstance(ranges, list) or len(ranges) > MAX_RANGES_PER_POST:
        raise ProgressError("bad_ranges")
    for r in ranges:
        if not (isinstance(r, (list, tuple)) and len(r) == 2 and all(isinstance(x, (int, float)) for x in r)):
            raise ProgressError("bad_ranges")
    now = utcnow()
    with transaction(conn):
        if session is not None:
            ws = conn.execute("SELECT learner_id, gen FROM web_session WHERE id = ?", (session[0],)).fetchone()
            if ws is None or ws["learner_id"] != learner_id or ws["gen"] != session[1]:
                raise ProgressError("stale_session")
        video = conn.execute(
            "SELECT v.* FROM video v LEFT JOIN series s ON s.id = v.series_id WHERE v.id = ? AND v.is_published = 1"
            " AND (v.series_id IS NULL OR s.is_published = 1)", (video_id,)
        ).fetchone()
        if video is None:
            raise ProgressError("not_found")
        if build_id != video["build_id"]:
            raise ProgressError("stale_build")
        learner = conn.execute("SELECT reset_gen FROM learner WHERE id = ?", (learner_id,)).fetchone()
        if learner is None or learner["reset_gen"] != reset_gen:
            raise ProgressError("stale_reset")
        duration = float(video["duration"])
        clean = []
        for a, b in ranges:
            a, b = max(0.0, float(a)), min(duration, float(b))
            if b > a:
                clean.append([a, b])
        position = min(max(0.0, float(position)), duration)
        row = conn.execute(
            "SELECT * FROM progress WHERE learner_id = ? AND video_id = ?", (learner_id, video_id)
        ).fetchone()
        if row is None:
            played = merge_ranges(clean)
            seconds = total(played)
            completed = now if seconds >= duration * COMPLETE_RATIO else None
            conn.execute(
                "INSERT INTO progress (learner_id, video_id, build_id, position, played, played_seconds, completed_at,"
                " completed_build_id, client_ts_ms, started_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (learner_id, video_id, build_id, position, json.dumps(played), seconds, completed,
                 build_id if completed else None, client_ts_ms, now, now),
            )
        else:
            previous = json.loads(row["played"]) if row["build_id"] == build_id else []
            played = merge_ranges(previous + clean)
            seconds = total(played)
            if client_ts_ms < row["client_ts_ms"]:
                position = row["position"]  # an older tab: keep the newer position
            completed = row["completed_at"]
            completed_build = row["completed_build_id"]
            if seconds >= duration * COMPLETE_RATIO and (completed is None or completed_build != build_id):
                completed = completed or now
                completed_build = build_id
            conn.execute(
                "UPDATE progress SET build_id = ?, position = ?, played = ?, played_seconds = ?, completed_at = ?,"
                " completed_build_id = ?, client_ts_ms = MAX(client_ts_ms, ?), updated_at = ?"
                " WHERE learner_id = ? AND video_id = ?",
                (build_id, position, json.dumps(played), seconds, completed, completed_build, client_ts_ms, now,
                 learner_id, video_id),
            )
    return {
        "position": position,
        "played_seconds": seconds,
        "ratio": round(min(1.0, seconds / duration), 4) if duration else 0,
        "completed": completed is not None,
    }


def reset_progress(conn: sqlite3.Connection, learner_id: str, video_id: str | None = None) -> None:
    with transaction(conn):
        if video_id:
            conn.execute("DELETE FROM progress WHERE learner_id = ? AND video_id = ?", (learner_id, video_id))
        else:
            conn.execute("DELETE FROM progress WHERE learner_id = ?", (learner_id,))
        # open players hold the old generation and are refused, so they cannot bring progress back
        conn.execute("UPDATE learner SET reset_gen = reset_gen + 1 WHERE id = ?", (learner_id,))


def progress_map(conn: sqlite3.Connection, learner_id: str | None) -> dict[str, sqlite3.Row]:
    if not learner_id:
        return {}
    rows = conn.execute("SELECT * FROM progress WHERE learner_id = ?", (learner_id,))
    return {r["video_id"]: r for r in rows}


def view_state(p: sqlite3.Row | None, video: sqlite3.Row) -> dict:
    """What a card / list row shows for one video."""
    if p is None:
        return {"state": "new", "ratio": 0, "position": 0, "updated": False}
    ratio = min(1.0, p["played_seconds"] / video["duration"]) if video["duration"] else 0
    done = p["completed_at"] is not None
    return {
        "state": "done" if done else ("progress" if p["played_seconds"] > 0 or p["position"] > 0 else "new"),
        "ratio": 1.0 if done else ratio,
        "position": p["position"],
        "updated": done and p["completed_build_id"] != video["build_id"],
        "last": p["updated_at"],
    }
