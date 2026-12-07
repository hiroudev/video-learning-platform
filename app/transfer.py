"""Export / import of service-side data (for moving content between installations).

Bundles carry what the pipeline owns. This file carries what was entered in the admin pages:
series rows, admin-edited video fields, order and publish state, and HTML materials.
Learner progress is never exported.
"""
from __future__ import annotations

import base64
import hashlib
import json

from .db import transaction, utcnow

FORMAT = "vlp-export"
LANGS = ("ja", "zh-CN")
VERSION = 1
SERIES_COLS = ["id", "project", "title_ja", "title_zh", "summary_ja", "summary_zh", "audience_ja", "audience_zh",
               "total_episodes", "sort_order", "is_published", "locked_fields"]


def export_data(conn, settings) -> dict:
    series = [{k: r[k] for k in SERIES_COLS} for r in conn.execute("SELECT * FROM series ORDER BY id")]
    videos = []
    for r in conn.execute("SELECT * FROM video ORDER BY id"):
        locked = json.loads(r["locked_fields"])
        videos.append({
            "id": r["id"], "sort_order": r["sort_order"], "is_published": r["is_published"],
            "locked_fields": locked, "values": {k: r[k] for k in locked},
        })
    materials = []
    for m in conn.execute("SELECT * FROM material ORDER BY id"):
        files = []
        for f in conn.execute("SELECT * FROM material_file WHERE material_id = ?", (m["id"],)):
            data = (settings.media_root / f["rel_path"]).read_bytes()
            files.append({"lang": f["lang"], "sha256": f["sha256"], "data": base64.b64encode(data).decode()})
        materials.append({k: m[k] for k in ("owner_type", "owner_id", "title_ja", "title_zh", "sort_order",
                                            "is_published")} | {"files": files})
    return {"format": FORMAT, "version": VERSION, "exported_at": utcnow(), "series": series, "videos": videos,
            "materials": materials}


def import_data(conn, settings, data: dict) -> str:
    """Apply an export. Series are upserted; videos must already be ingested (others are reported)."""
    from .views_admin import _store_material

    if data.get("format") != FORMAT or data.get("version") != VERSION:
        raise ValueError("not a vlp-export version 1 file")
    now = utcnow()
    missing, n_series, n_videos, n_materials = [], 0, 0, 0
    with transaction(conn):
        for s in data["series"]:
            cols = {k: s[k] for k in SERIES_COLS}
            conn.execute(
                f"INSERT INTO series ({', '.join(cols)}, created_at, updated_at, updated_by)"
                f" VALUES ({', '.join('?' * len(cols))}, ?, ?, 'import')"
                f" ON CONFLICT (id) DO UPDATE SET {', '.join(f'{k} = excluded.{k}' for k in cols if k != 'id')},"
                " updated_at = excluded.updated_at, updated_by = 'import'",
                (*cols.values(), now, now),
            )
            n_series += 1
        allowed = {"title_ja", "title_zh", "subtitle_ja", "subtitle_zh", "summary_ja", "summary_zh", "audience_ja",
                   "audience_zh", "notices_ja", "notices_zh", "subtitle_kind", "series_id", "episode_no"}
        for v in data["videos"]:
            if not conn.execute("SELECT 1 FROM video WHERE id = ?", (v["id"],)).fetchone():
                missing.append(v["id"])
                continue
            values = {k: val for k, val in v["values"].items() if k in allowed}
            sets = {**values, "sort_order": v["sort_order"], "is_published": v["is_published"],
                    "locked_fields": json.dumps(sorted(set(v["locked_fields"]) & allowed))}
            conn.execute(f"UPDATE video SET {', '.join(f'{k} = ?' for k in sets)}, updated_at = ?, updated_by = 'import'"
                         " WHERE id = ?", (*sets.values(), now, v["id"]))
            n_videos += 1
        for m in data["materials"]:
            if m.get("owner_type") not in ("video", "series") or any(f.get("lang") not in LANGS for f in m["files"]):
                raise ValueError(f"material {m.get('title_ja')!r}: bad owner_type or lang")
            exists = conn.execute(
                "SELECT m.id FROM material m JOIN material_file f ON f.material_id = m.id"
                " WHERE m.owner_type = ? AND m.owner_id = ? AND f.sha256 = ?",
                (m["owner_type"], m["owner_id"], m["files"][0]["sha256"] if m["files"] else ""),
            ).fetchone()
            if exists:
                continue
            mid = conn.execute(
                "INSERT INTO material (owner_type, owner_id, title_ja, title_zh, sort_order, is_published, created_at,"
                " updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'import') RETURNING id",
                (m["owner_type"], m["owner_id"], m["title_ja"], m["title_zh"], m["sort_order"], m["is_published"],
                 now, now),
            ).fetchone()[0]
            for f in m["files"]:
                blob = base64.b64decode(f["data"])
                if hashlib.sha256(blob).hexdigest() != f["sha256"]:
                    raise ValueError(f"material {m['title_ja']}: checksum mismatch")
                _store_material(conn, settings, mid, f["lang"], blob, now)
            n_materials += 1
    msg = f"series {n_series}, videos {n_videos}, materials {n_materials}"
    if missing:
        msg += f"; not ingested yet (skipped): {', '.join(missing)}"
    return msg
