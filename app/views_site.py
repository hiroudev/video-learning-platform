"""Admin page for the service name and icon, and the public route that serves the icon."""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from . import site
from .db import get_db
from .web import admin_editor, admin_required

bp = Blueprint("site", __name__)

ERRORS = {
    "icon_empty": "画像ファイルを選んでください。",
    "icon_too_large": "アイコン画像は 1MB までです。",
    "icon_broken": "画像ファイルが壊れているか、途中で切れています。",
    "icon_dimensions": "アイコン画像の縦横は 16〜4096 ピクセルにしてください。",
    "icon_type": "アイコン画像は PNG・JPEG・WebP のどれかにしてください（SVG は使えません）。",
}


@bp.route("/admin/site", methods=["GET", "POST"])
@admin_required
def settings():
    db = get_db()
    if request.method == "POST":
        f = request.form
        name = site.clean_line(f.get("name"), site.NAME_MAX)
        if not name:
            flash("サービス名を入力してください。", "error")
            return redirect(url_for("site.settings"))
        design = f.get("design")
        values = {
            "design": design if design in site.DESIGNS else site.DEFAULT_DESIGN,
            "name": name,
            "tagline_ja": site.clean_line(f.get("tagline_ja"), site.TAGLINE_MAX),
            "tagline_zh": site.clean_line(f.get("tagline_zh"), site.TAGLINE_MAX),
        }
        for key, label in (("intro_video", "紹介動画"), ("guide_video", "使い方の動画")):
            vid = f.get(key, "")
            if vid and not db.execute("SELECT 1 FROM video WHERE id = ?", (vid,)).fetchone():
                flash(f"{label}に選んだ動画が見つかりません。", "error")
                return redirect(url_for("site.settings"))
            values[key] = vid
        upload = request.files.get("icon")
        if f.get("icon_reset"):
            values["icon"] = ""
        elif upload is not None and upload.filename:
            try:
                values["icon"] = site.store_icon(upload.read(site.ICON_MAX + 1))
            except site.SiteError as exc:
                flash(ERRORS.get(str(exc), "画像を保存できませんでした。"), "error")
                return redirect(url_for("site.settings"))
        site.save(db, values, admin_editor())
        site.remove_unused_icons(db)
        flash("保存しました。", "ok")
        return redirect(url_for("site.settings"))
    row = db.execute("SELECT updated_by, updated_at FROM site_setting ORDER BY updated_at DESC LIMIT 1").fetchone()
    videos = db.execute(
        "SELECT v.id, v.title_ja, v.subtitle_ja, v.is_published, s.title_ja AS series_title FROM video v"
        " LEFT JOIN series s ON s.id = v.series_id ORDER BY v.series_id IS NOT NULL, s.title_ja, v.episode_no, v.title_ja"
    ).fetchall()
    return render_template("admin/site.html", values=site.current(), videos=videos, default_name=site.name(), updated=row,
                           site_design=site.site_design(), designs=site.DESIGNS,
                           name_max=site.NAME_MAX, tagline_max=site.TAGLINE_MAX, nav="site")


@bp.route("/brand/<filename>")
def icon(filename):
    if not site.ICON_RE.match(filename) or filename != site.icon_file():
        abort(404)
    path = site.branding_dir() / filename
    if not path.is_file():
        abort(404)
    # the name carries the content hash, so the file never changes under it
    resp = send_file(path, mimetype=site.ICON_TYPES[filename.rsplit(".", 1)[1]], conditional=True, max_age=31536000)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp
