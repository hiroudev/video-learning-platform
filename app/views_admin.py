"""Admin pages: shared password + allowed networks + HTTPS-or-loopback + CSRF (see web.py)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from .db import get_db, transaction, utcnow
from .web import admin_access_problem, admin_editor, admin_required, rotate_session, safe_next, update_session

bp = Blueprint("admin", __name__)

VIDEO_FIELDS = ["title_ja", "title_zh", "subtitle_ja", "subtitle_zh", "summary_ja", "summary_zh",
                "audience_ja", "audience_zh", "notices_ja", "notices_zh", "subtitle_kind", "series_id", "episode_no"]
SERIES_FIELDS = ["title_ja", "title_zh", "summary_ja", "summary_zh", "audience_ja", "audience_zh", "total_episodes"]
MAX_MATERIAL = 5 * 1024 * 1024
_failed: dict[str, list[float]] = {}


def editor() -> str:
    return admin_editor()


@bp.route("/login", methods=["GET", "POST"])
def login():
    problem = admin_access_problem()
    if problem:
        return render_template("admin/blocked.html", problem=problem), 403
    error = None
    if request.method == "POST":
        ip = request.remote_addr or "?"
        recent = [t for t in _failed.get(ip, []) if t > time.time() - 600]
        if len(recent) >= 10:
            error = "ログインの失敗が続いています。10分ほど待ってからやり直してください。"
        else:
            expected = current_app.config["SETTINGS"].admin_password.encode()
            given = request.form.get("password", "").encode()
            if expected and hmac.compare_digest(hashlib.sha256(given).digest(), hashlib.sha256(expected).digest()):
                name = " ".join(request.form.get("editor", "").split())[:40]
                rotate_session()
                session.pop("csrf", None)
                update_session(admin_until=time.time() + 8 * 3600, editor=name)
                _failed.pop(ip, None)
                return redirect(safe_next(request.form.get("next"), url_for("admin.videos")))
            recent.append(time.time())
            _failed[ip] = recent
            error = "パスワードが違います。"
    return render_template("admin/login.html", error=error, next=request.values.get("next", ""))


@bp.post("/logout")
def logout():
    update_session(admin_until=0, editor="")
    return redirect(url_for("public.index"))


# ---------------------------------------------------------------------------
# videos

@bp.route("/")
@admin_required
def videos():
    db = get_db()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    series_id = request.args.get("series", "")
    sql = "SELECT v.*, s.title_ja AS series_title FROM video v LEFT JOIN series s ON s.id = v.series_id WHERE 1=1"
    args: list = []
    if q:
        sql += " AND (v.title_ja LIKE ? OR v.id LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    if status in ("0", "1"):
        sql += " AND v.is_published = ?"
        args.append(int(status))
    if series_id:
        sql += " AND v.series_id = ?" if series_id != "-" else " AND v.series_id IS NULL"
        if series_id != "-":
            args.append(series_id)
    sql += " ORDER BY COALESCE(s.sort_order, v.sort_order), v.series_id, v.episode_no, v.sort_order"
    rows = db.execute(sql, args).fetchall()
    tracks = {}
    for t in db.execute("SELECT video_id, lang, machine_translated FROM subtitle_track"):
        tracks.setdefault(t["video_id"], []).append(t)
    series = db.execute("SELECT id, title_ja FROM series ORDER BY sort_order, id").fetchall()
    return render_template("admin/videos.html", rows=rows, tracks=tracks, series=series, q=q, status=status,
                           series_id=series_id, nav="videos")


def _diff_locked(row, updates: dict) -> list:
    locked = set(json.loads(row["locked_fields"]))
    for k, v in updates.items():
        if str(row[k] if row[k] is not None else "") != str(v if v is not None else ""):
            locked.add(k)
    return sorted(locked)


def _lines_json(text: str) -> str:
    return json.dumps([ln.strip() for ln in (text or "").splitlines() if ln.strip()], ensure_ascii=False)


@bp.route("/videos/<video_id>", methods=["GET", "POST"])
@admin_required
def video_edit(video_id):
    db = get_db()
    v = db.execute("SELECT * FROM video WHERE id = ?", (video_id,)).fetchone()
    if v is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        name = " ".join(f.get("editor", "").split())[:40] or editor()
        if not name:
            flash("編集者名を入力してください。", "error")
            return redirect(url_for("admin.video_edit", video_id=video_id))
        update_session(editor=name)
        episode = f.get("episode_no", "").strip()
        updates = {
            "title_ja": f.get("title_ja", "").strip() or v["title_ja"],
            "title_zh": f.get("title_zh", "").strip(),
            "subtitle_ja": f.get("subtitle_ja", "").strip(),
            "subtitle_zh": f.get("subtitle_zh", "").strip(),
            "summary_ja": f.get("summary_ja", "").strip(),
            "summary_zh": f.get("summary_zh", "").strip(),
            "audience_ja": f.get("audience_ja", "").strip(),
            "audience_zh": f.get("audience_zh", "").strip(),
            "notices_ja": _lines_json(f.get("notices_ja", "")),
            "notices_zh": _lines_json(f.get("notices_zh", "")),
            "subtitle_kind": f.get("subtitle_kind") if f.get("subtitle_kind") in ("speech", "telop") else v["subtitle_kind"],
            "series_id": f.get("series_id") or None,
            "episode_no": int(episode) if episode.isdigit() else None,
        }
        if updates["series_id"] and not db.execute("SELECT 1 FROM series WHERE id = ?", (updates["series_id"],)).fetchone():
            abort(400)
        locked = _diff_locked(v, updates)
        with transaction(db):
            sets = ", ".join(f"{k} = ?" for k in updates)
            db.execute(
                f"UPDATE video SET {sets}, locked_fields = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                (*updates.values(), json.dumps(locked), utcnow(), name, video_id),
            )
            # spoken subtitles depend on the subtitle kind when no transcript exists
            has_cues = db.execute("SELECT 1 FROM cue WHERE video_id = ? AND lang = 'ja' LIMIT 1", (video_id,)).fetchone()
            db.execute("UPDATE video SET has_transcript = ? WHERE id = ?",
                       (int(bool(has_cues) and updates["subtitle_kind"] == "speech" or _has_real_transcript(video_id)), video_id))
        flash("保存しました。", "ok")
        return redirect(url_for("admin.video_edit", video_id=video_id))
    series = db.execute("SELECT id, title_ja FROM series ORDER BY sort_order, id").fetchall()
    tracks = db.execute("SELECT * FROM subtitle_track WHERE video_id = ?", (video_id,)).fetchall()
    cue_counts = {r["lang"]: r["n"] for r in db.execute(
        "SELECT lang, COUNT(*) AS n FROM cue WHERE video_id = ? GROUP BY lang", (video_id,))}
    materials = db.execute(
        "SELECT * FROM material WHERE owner_type = 'video' AND owner_id = ? ORDER BY sort_order, id", (video_id,)
    ).fetchall()
    return render_template("admin/video_edit.html", v=v, series=series, tracks=tracks, cue_counts=cue_counts,
                           materials=materials, locked=set(json.loads(v["locked_fields"])), nav="videos",
                           notices_ja="\n".join(json.loads(v["notices_ja"])),
                           notices_zh="\n".join(json.loads(v["notices_zh"])))


def _has_real_transcript(video_id: str) -> bool:
    # a transcript-based build keeps has_transcript regardless of the subtitle kind
    row = get_db().execute("SELECT media_dir FROM video WHERE id = ?", (video_id,)).fetchone()
    if row is None:
        return False
    path = current_app.config["SETTINGS"].media_root / row["media_dir"] / "manifest.json"
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any((seg.get("transcript") or "").strip() for s in m.get("scenes", []) for seg in s.get("segments") or [])


@bp.post("/videos/<video_id>/publish")
@admin_required
def video_publish(video_id):
    value = 1 if request.form.get("value") == "1" else 0
    db = get_db()
    with transaction(db):
        cur = db.execute("UPDATE video SET is_published = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                         (value, utcnow(), editor(), video_id))
        if cur.rowcount == 0:
            abort(404)
    flash("公開しました。" if value else "非公開にしました。", "ok")
    return redirect(safe_next(request.form.get("next"), url_for("admin.videos")))


@bp.post("/videos/<video_id>/move")
@admin_required
def video_move(video_id):
    _move("video", video_id, request.form.get("dir"))
    return redirect(safe_next(request.form.get("next"), url_for("admin.videos")))


def _move(table: str, item_id: str, direction: str | None) -> None:
    """Swap sort_order with the neighbour. Videos move within their series (or among singles)."""
    db = get_db()
    row = db.execute(f"SELECT * FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        abort(404)
    if table == "video" and row["series_id"]:
        siblings = db.execute("SELECT id, episode_no AS k FROM video WHERE series_id = ? ORDER BY episode_no, sort_order",
                              (row["series_id"],)).fetchall()
        key = "episode_no"
    else:
        where = "WHERE series_id IS NULL" if table == "video" else ""
        siblings = db.execute(f"SELECT id, sort_order AS k FROM {table} {where} ORDER BY sort_order, id").fetchall()
        key = "sort_order"
    ids = [s["id"] for s in siblings]
    i = ids.index(item_id)
    j = i - 1 if direction == "up" else i + 1
    if not 0 <= j < len(ids):
        return
    with transaction(db):
        # renumber, then swap
        for n, sid in enumerate(ids):
            db.execute(f"UPDATE {table} SET {key} = ? WHERE id = ?", ((n + 1) * (1 if key == "episode_no" else 10), sid))
        a, b = ids[i], ids[j]
        va = (i + 1) * (1 if key == "episode_no" else 10)
        vb = (j + 1) * (1 if key == "episode_no" else 10)
        db.execute(f"UPDATE {table} SET {key} = ? WHERE id = ?", (vb, a))
        db.execute(f"UPDATE {table} SET {key} = ? WHERE id = ?", (va, b))
        if key == "episode_no":
            locked_rows = db.execute("SELECT id, locked_fields FROM video WHERE id IN (?, ?)", (a, b)).fetchall()
            for r in locked_rows:
                lk = sorted(set(json.loads(r["locked_fields"])) | {"episode_no"})
                db.execute("UPDATE video SET locked_fields = ? WHERE id = ?", (json.dumps(lk), r["id"]))


# ---------------------------------------------------------------------------
# series

@bp.route("/series")
@admin_required
def series_list():
    rows = get_db().execute(
        "SELECT s.*, (SELECT COUNT(*) FROM video v WHERE v.series_id = s.id) AS n,"
        " (SELECT COUNT(*) FROM video v WHERE v.series_id = s.id AND v.is_published = 1) AS n_pub"
        " FROM series s ORDER BY sort_order, id"
    ).fetchall()
    return render_template("admin/series.html", rows=rows, nav="series")


@bp.route("/series/<series_id>", methods=["GET", "POST"])
@admin_required
def series_edit(series_id):
    db = get_db()
    s = db.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
    if s is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        name = " ".join(f.get("editor", "").split())[:40] or editor()
        update_session(editor=name)
        total = f.get("total_episodes", "").strip()
        updates = {k: f.get(k, "").strip() for k in SERIES_FIELDS if k != "total_episodes"}
        updates["title_ja"] = updates["title_ja"] or s["title_ja"]
        updates["total_episodes"] = int(total) if total.isdigit() else None
        locked = _diff_locked(s, updates)
        with transaction(db):
            sets = ", ".join(f"{k} = ?" for k in updates)
            db.execute(f"UPDATE series SET {sets}, locked_fields = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                       (*updates.values(), json.dumps(locked), utcnow(), name, series_id))
        flash("保存しました。", "ok")
        return redirect(url_for("admin.series_edit", series_id=series_id))
    videos = db.execute("SELECT * FROM video WHERE series_id = ? ORDER BY episode_no", (series_id,)).fetchall()
    materials = db.execute(
        "SELECT * FROM material WHERE owner_type = 'series' AND owner_id = ? ORDER BY sort_order, id", (series_id,)
    ).fetchall()
    return render_template("admin/series_edit.html", s=s, videos=videos, materials=materials, nav="series")


@bp.post("/series/<series_id>/publish")
@admin_required
def series_publish(series_id):
    value = 1 if request.form.get("value") == "1" else 0
    db = get_db()
    with transaction(db):
        db.execute("UPDATE series SET is_published = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                   (value, utcnow(), editor(), series_id))
    flash("シリーズを公開しました。" if value else "シリーズを非公開にしました。", "ok")
    return redirect(safe_next(request.form.get("next"), url_for("admin.series_list")))


@bp.post("/series/<series_id>/move")
@admin_required
def series_move(series_id):
    _move("series", series_id, request.form.get("dir"))
    return redirect(url_for("admin.series_list"))


# ---------------------------------------------------------------------------
# materials (single HTML file per language)

@bp.post("/materials")
@admin_required
def material_create():
    db = get_db()
    f = request.form
    owner_type = f.get("owner_type")
    owner_id = f.get("owner_id", "")
    table = {"video": "video", "series": "series"}.get(owner_type)
    if table is None or not db.execute(f"SELECT 1 FROM {table} WHERE id = ?", (owner_id,)).fetchone():
        abort(400)
    title = f.get("title_ja", "").strip()
    upload = request.files.get("file_ja")
    back = url_for("admin.video_edit" if owner_type == "video" else "admin.series_edit",
                   **({"video_id": owner_id} if owner_type == "video" else {"series_id": owner_id}))
    if not title or upload is None or not upload.filename:
        flash("タイトル（日本語）と日本語の HTML ファイルは必須です。", "error")
        return redirect(back)
    files = {"ja": upload}
    if request.files.get("file_zh") and request.files["file_zh"].filename:
        files["zh-CN"] = request.files["file_zh"]
    blobs = {}
    for lang, fs in files.items():
        data = fs.read(MAX_MATERIAL + 1)
        if len(data) > MAX_MATERIAL:
            flash("HTML ファイルは 5MB までです。", "error")
            return redirect(back)
        if not fs.filename.lower().endswith((".html", ".htm")):
            flash("HTML ファイル（.html）を選んでください。", "error")
            return redirect(back)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            flash("HTML ファイルは UTF-8 で保存してください。", "error")
            return redirect(back)
        blobs[lang] = data
    now = utcnow()
    settings = current_app.config["SETTINGS"]
    with transaction(db):
        mid = db.execute(
            "INSERT INTO material (owner_type, owner_id, title_ja, title_zh, sort_order, created_at, updated_at, updated_by)"
            " VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(sort_order), 0) + 10 FROM material), ?, ?, ?) RETURNING id",
            (owner_type, owner_id, title, f.get("title_zh", "").strip(), now, now, editor()),
        ).fetchone()[0]
        for lang, data in blobs.items():
            _store_material(db, settings, mid, lang, data, now)
    flash("補足教材を登録しました。", "ok")
    return redirect(back)


def _store_material(db, settings, material_id: int, lang: str, data: bytes, now: str) -> None:
    if lang not in ("ja", "zh-CN"):
        raise ValueError("bad material language")
    sha = hashlib.sha256(data).hexdigest()
    rel = f"materials/{int(material_id)}/{lang}-{sha[:16]}.html"
    path = settings.media_root / rel
    if (settings.media_root / "materials").resolve() not in path.resolve().parents:
        raise ValueError("bad material path")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    db.execute(
        "INSERT INTO material_file (material_id, lang, rel_path, sha256, size, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (material_id, lang) DO UPDATE SET rel_path = excluded.rel_path, sha256 = excluded.sha256,"
        " size = excluded.size, updated_at = excluded.updated_at",
        (material_id, lang, rel, sha, len(data), now),
    )


@bp.post("/materials/<int:material_id>/delete")
@admin_required
def material_delete(material_id):
    db = get_db()
    m = db.execute("SELECT * FROM material WHERE id = ?", (material_id,)).fetchone()
    if m is None:
        abort(404)
    settings = current_app.config["SETTINGS"]
    paths = [settings.media_root / r["rel_path"] for r in
             db.execute("SELECT rel_path FROM material_file WHERE material_id = ?", (material_id,))]
    with transaction(db):
        db.execute("DELETE FROM material WHERE id = ?", (material_id,))
    for p in paths:
        p.unlink(missing_ok=True)
    flash("補足教材を削除しました。", "ok")
    if m["owner_type"] == "video":
        return redirect(url_for("admin.video_edit", video_id=m["owner_id"]))
    return redirect(url_for("admin.series_edit", series_id=m["owner_id"]))


# ---------------------------------------------------------------------------
# ingest results

@bp.route("/ingest")
@admin_required
def ingest_log():
    rows = get_db().execute("SELECT * FROM ingest_log ORDER BY id DESC LIMIT 200").fetchall()
    return render_template("admin/ingest.html", rows=rows, nav="ingest")
