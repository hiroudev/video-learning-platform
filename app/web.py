"""Flask application: learner pages, progress API, media, admin and the materials origin."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import time
from datetime import timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_file,
                   session, url_for)
from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix

from . import i18n, site
from .config import Settings
from .db import check_sqlite, close_db, connect, get_db, migrate, utcnow

MEDIA_FILES = {"video.mp4": "video/mp4", "poster.jpg": "image/jpeg",
               "subtitles.ja.vtt": "text/vtt", "subtitles.zh-CN.vtt": "text/vtt"}
MATERIAL_TTL = 6 * 3600
ADMIN_MATERIAL_TTL = 15 * 60


def create_app(settings: Settings | None = None, *, allow_insecure: bool = False) -> Flask:
    settings = settings or Settings.from_env()
    if settings.problems() and not allow_insecure:
        raise RuntimeError("unsafe settings: " + "; ".join(settings.problems()))
    check_sqlite()
    conn = connect(settings.database_path)
    migrate(conn)
    conn.close()

    app = Flask(__name__)
    app.config.update(
        SETTINGS=settings,
        SECRET_KEY=settings.secret_key or secrets.token_hex(32),
        SESSION_COOKIE_NAME="vlp",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.cookie_secure,
        SESSION_COOKIE_DOMAIN=None,  # host-only cookie: never shared with the materials host
        PERMANENT_SESSION_LIFETIME=timedelta(days=365),
        SESSION_REFRESH_EACH_REQUEST=True,
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
        SITE_NAME=settings.site_name,
    )
    if settings.trusted_proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=settings.trusted_proxies, x_proto=settings.trusted_proxies,
                                x_host=settings.trusted_proxies)
    app.teardown_appcontext(close_db)

    from .views_admin import bp as admin_bp
    from .views_public import bp as public_bp
    from .views_site import bp as site_bp
    from .views_voices import bp as voices_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(voices_bp, url_prefix="/admin")
    app.register_blueprint(site_bp)
    if not settings.material_origin:
        # no dedicated host name yet: serve materials here, with scripts disabled
        app.add_url_rule("/m/<int:material_id>/<lang>", "material_file", serve_material)

    @app.before_request
    def _before():
        session.permanent = True
        g.lang = i18n.pick_lang(request.cookies.get("lang"), request.accept_languages)
        if request.method == "POST" and not request.path.startswith("/m/"):
            check_csrf()

    @app.after_request
    def _headers(resp):
        # ?design=wide / ?design=classic previews a design in this browser; ?design=default ends it
        chosen = request.args.get("design")
        if chosen in site.DESIGNS:
            resp.set_cookie(site.DESIGN_COOKIE, chosen, max_age=30 * 86400, samesite="Lax", httponly=True)
        elif chosen == "default":
            resp.delete_cookie(site.DESIGN_COOKIE)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if resp.mimetype == "text/html" and "Content-Security-Policy" not in resp.headers:
            frame = settings.material_origin or "'self'"
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; "
                f"script-src 'self'; frame-src {frame}; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"
            )
        return resp

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(410)
    @app.errorhandler(413)
    def _error(err):
        message = i18n.t("error.not_found") if err.code == 404 else (err.description or err.name)
        return render_template("error.html", code=err.code, message=message), err.code

    app.jinja_env.globals.update(t=i18n.t, loc=i18n.loc, csrf_token=csrf_token, fmt_time=fmt_time,
                                 learner=current_learner, learner_summary=learner_summary, admin_editor=admin_editor, site_name=site.name, design=site.design,
                                 site_tagline=lambda: site.tagline(g.lang) or i18n.t("site.tagline"),
                                 site_icon=lambda: (url_for("site.icon", filename=site.icon_file())
                                                    if site.icon_file() else ""),
                                 # the uploaded icon, else the default logo shipped with the app
                                 brand_icon=lambda: (url_for("site.icon", filename=site.icon_file())
                                                     if site.icon_file() else url_for("static", filename="img/logo.svg")),
                                 is_admin=is_admin, highlight=highlight, json_list=json_list)
    app.jinja_env.filters["mmss"] = fmt_time
    app.jinja_env.filters["ja"] = ja_tag
    app.jinja_env.filters["phrases"] = keep_phrases
    app.jinja_env.filters["fromjson"] = lambda v: json.loads(v or "[]")
    return app


# ---------------------------------------------------------------------------
# helpers used by the views and templates

def page(name: str, **context):
    """Render a learner page in the current design: wide/<name> when it exists, else <name>."""
    if site.design() != "classic":
        candidate = f"{site.design()}/{name}"
        if candidate in _template_names():
            return render_template(candidate, **context)
    return render_template(name, **context)


def _template_names() -> set:
    names = current_app.config.get("_TEMPLATE_NAMES")
    if names is None:
        names = current_app.config["_TEMPLATE_NAMES"] = set(current_app.jinja_env.list_templates())
    return names


def fmt_time(seconds) -> str:
    s = int(round(float(seconds or 0)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def json_list(value) -> list:
    try:
        out = json.loads(value or "[]")
        return out if isinstance(out, list) else []
    except (TypeError, ValueError):
        return []


KANA_RE = re.compile(r"[\u3040-\u30ff]")


def ja_tag(text):
    """Japanese content shown in the Chinese UI: tag it so the browser breaks lines the Japanese way."""
    if text and i18n.current() != "ja" and KANA_RE.search(str(text)):
        return Markup('<span lang="ja">%s</span>') % text
    return text


def keep_phrases(text: str) -> Markup:
    """Short lists such as the key help: break only after a comma, never inside an item."""
    parts = re.split(r"(?<=[、，：:])", str(text))
    return Markup("").join(Markup('<span class="nw">%s</span>') % p for p in parts if p)


def highlight(text: str, query: str) -> Markup:
    """Escape `text` and wrap case-insensitive matches of `query` in <mark>."""
    text = str(text or "")
    if not query:
        return escape(text)
    lower, q = text.lower(), query.lower()
    out, pos = [], 0
    while True:
        i = lower.find(q, pos)
        if i < 0:
            out.append(escape(text[pos:]))
            break
        out += [escape(text[pos:i]), Markup("<mark>"), escape(text[i:i + len(q)]), Markup("</mark>")]
        pos = i + len(q)
    return Markup("").join(out)


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf() -> None:
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf", "")
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400, description="CSRF token missing or wrong. Reload the page and try again.")
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        abort(400, description="cross-origin request")


def _session_row():
    """The server-side session row for this browser (None until something is stored)."""
    if "ws" not in g:
        sid = session.get("sid")
        g.ws = get_db().execute("SELECT * FROM web_session WHERE id = ?", (sid,)).fetchone() if sid else None
    return g.ws


def update_session(**fields):
    db = get_db()
    row = _session_row()
    now = utcnow()
    if row is None:
        sid = secrets.token_urlsafe(24)
        db.execute("INSERT INTO web_session (id, gen, created_at, seen_at) VALUES (?, ?, ?, ?)",
                   (sid, secrets.token_urlsafe(12), now, now))
        session["sid"] = sid
    else:
        sid = row["id"]
    fields["seen_at"] = now
    db.execute(f"UPDATE web_session SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), sid))
    g.pop("ws", None)
    return _session_row()


def rotate_session():
    """New session id (after an admin sign-in), keeping the learner; the old id stops working."""
    db = get_db()
    row = _session_row()
    if row is not None:
        db.execute("DELETE FROM web_session WHERE id = ?", (row["id"],))
    session.pop("sid", None)
    g.pop("ws", None)
    keep = {"learner_id": row["learner_id"], "learner_name": row["learner_name"]} if row else {}
    return update_session(**keep)


def current_learner() -> dict | None:
    row = _session_row()
    if row is None or not row["learner_id"]:
        return None
    return {"id": row["learner_id"], "name": row["learner_name"], "gen": row["gen"]}


def learner_summary() -> dict | None:
    """What the account menu in the header shows: counts and the video to continue, for this browser's learner."""
    lr = current_learner()
    if not lr:
        return None
    visible = ("FROM progress p JOIN video v ON v.id = p.video_id LEFT JOIN series s ON s.id = v.series_id"
               " WHERE p.learner_id = ? AND v.is_published = 1 AND (v.series_id IS NULL OR s.is_published = 1)")
    db = get_db()
    # counted by the same rule as the My page
    row = db.execute("SELECT COUNT(p.completed_at) AS done, SUM(p.completed_at IS NULL) AS progress " + visible,
                     (lr["id"],)).fetchone()
    last = db.execute("SELECT v.*, p.position AS at " + visible +
                      " AND p.completed_at IS NULL AND (p.played_seconds > 0 OR p.position > 0)"
                      " ORDER BY p.updated_at DESC LIMIT 1", (lr["id"],)).fetchone()
    return {**lr, "done": row["done"] or 0, "progress": row["progress"] or 0, "last": last}


def admin_editor() -> str:
    row = _session_row()
    return row["editor"] if row else ""


def is_admin() -> bool:
    """Signed in AND on an allowed network over a safe channel (checked on every use)."""
    row = _session_row()
    return bool(row and row["admin_until"] > time.time()) and admin_access_problem() is None


def video_visible(row) -> bool:
    """A learner may see a video when it and its series (if any) are published."""
    if row is None or not row["is_published"]:
        return False
    if row["series_id"]:
        s = get_db().execute("SELECT is_published FROM series WHERE id = ?", (row["series_id"],)).fetchone()
        return bool(s and s["is_published"])
    return True


def client_ip():
    try:
        return ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return None


def admin_access_problem() -> str | None:
    """Admin pages need an allowed network AND a channel that does not leak the password:
    HTTPS, or a loopback connection (SSH port forwarding), unless plain HTTP is explicitly allowed."""
    settings: Settings = current_app.config["SETTINGS"]
    ip = client_ip()
    if ip is None or not any(ip in net for net in settings.admin_networks):
        return "network"
    if not request.is_secure and not ip.is_loopback and not settings.admin_plain_http:
        return "insecure"
    return None


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        problem = admin_access_problem()
        if problem:
            return render_template("admin/blocked.html", problem=problem), 403
        row = _session_row()
        now = time.time()
        # check and extend in one statement: a sign-out that lands in between must win
        extended = row is not None and get_db().execute(
            "UPDATE web_session SET admin_until = ?, seen_at = ? WHERE id = ? AND admin_until > ?",
            (now + 8 * 3600, utcnow(), row["id"], now),
        ).rowcount == 1
        g.pop("ws", None)
        if not extended:
            return redirect(url_for("admin.login", next=request.full_path))
        return view(*args, **kwargs)

    return wrapper


def safe_next(target: str | None, default: str) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


# ---------------------------------------------------------------------------
# materials (supplementary single-file HTML)

def material_sig(secret: str, material_id: int, lang: str, sha: str, exp: int, scope: str) -> str:
    msg = f"{material_id}:{lang}:{sha}:{exp}:{scope}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def material_url(material_id: int, lang: str, sha: str, *, admin: bool = False) -> str:
    """Signed, expiring URL; the materials host has no cookies, so the signature is the permission.
    Scope "p" (public) is re-checked against the publish state on every request; scope "a" is a short
    admin preview link for drafts."""
    settings: Settings = current_app.config["SETTINGS"]
    if admin:
        scope, exp = "a", int(time.time()) + ADMIN_MATERIAL_TTL
    else:
        scope, exp = "p", (int(time.time()) // 3600 + 1) * 3600 + MATERIAL_TTL  # stable for an hour
    sig = material_sig(current_app.config["SECRET_KEY"], material_id, lang, sha, exp, scope)
    path = f"/m/{material_id}/{lang}?v={sha[:12]}&s={scope}&exp={exp}&sig={sig}"
    return (settings.material_origin + path) if settings.material_origin else path


def _material_public(db, material_id: int) -> bool:
    m = db.execute("SELECT * FROM material WHERE id = ?", (material_id,)).fetchone()
    if m is None or not m["is_published"]:
        return False
    if m["owner_type"] == "video":
        return video_visible(db.execute("SELECT * FROM video WHERE id = ?", (m["owner_id"],)).fetchone())
    s = db.execute("SELECT is_published FROM series WHERE id = ?", (m["owner_id"],)).fetchone()
    return bool(s and s["is_published"])


def serve_material(material_id: int, lang: str):
    settings: Settings = current_app.config["SETTINGS"]
    scope = request.args.get("s", "")
    try:
        exp = int(request.args.get("exp", "0"))
    except ValueError:
        abort(404)
    if exp < time.time() or scope not in ("p", "a"):
        abort(410)
    db = get_db()
    row = db.execute(
        "SELECT rel_path, sha256 FROM material_file WHERE material_id = ? AND lang = ?", (material_id, lang)
    ).fetchone()
    if row is None:
        abort(404)
    expected = material_sig(current_app.config["SECRET_KEY"], material_id, lang, row["sha256"], exp, scope)
    if not hmac.compare_digest(expected, request.args.get("sig", "")):
        abort(404)
    if scope == "p" and not _material_public(db, material_id):
        abort(404)
    path = settings.media_root / row["rel_path"]
    resp = send_file(path, mimetype="text/html", max_age=0 if scope == "a" else 300, conditional=True)
    scripts = bool(settings.material_origin)
    sandbox = "sandbox allow-scripts" if scripts else "sandbox"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; "
        + ("script-src 'unsafe-inline'; " if scripts else "")
        + f"frame-ancestors {settings.public_origin or '*'}; {sandbox}"
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    resp.headers.pop("Set-Cookie", None)
    return resp


def create_material_app(settings: Settings | None = None) -> Flask:
    """WSGI app for the dedicated materials host name. It never sets or reads cookies."""
    settings = settings or Settings.from_env()
    app = Flask(__name__ + ".materials")
    app.config.update(SETTINGS=settings, SECRET_KEY=settings.secret_key)
    if settings.trusted_proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=settings.trusted_proxies, x_proto=settings.trusted_proxies)
    app.teardown_appcontext(close_db)
    app.add_url_rule("/m/<int:material_id>/<lang>", "material_file", serve_material)
    return app


# ---------------------------------------------------------------------------
# media

def media_response(rel_path: str, filename: str):
    settings: Settings = current_app.config["SETTINGS"]
    mimetype = MEDIA_FILES[filename]
    if settings.use_x_accel:
        resp = current_app.response_class(status=200, mimetype=mimetype)
        resp.headers["X-Accel-Redirect"] = f"{settings.x_accel_prefix}/{rel_path}/{filename}"
        resp.headers["Cache-Control"] = "private, max-age=86400"
        return resp
    path = (settings.media_root / rel_path / filename).resolve()
    if settings.media_root.resolve() not in path.parents or not path.is_file():
        abort(404)
    resp = send_file(path, mimetype=mimetype, conditional=True, max_age=86400)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp
