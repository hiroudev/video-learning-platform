"""Learner-facing pages, progress API and media."""
from __future__ import annotations

import json
import re
import secrets

from flask import Blueprint, abort, flash, g, jsonify, make_response, redirect, render_template, request, session, url_for

from . import feedback as fb, site
from . import i18n
from .db import get_db
from .progress import (ProgressError, clean_display_name, normalize_learner_id, progress_map, reset_progress,
                       save_progress, upsert_learner, view_state)
from .web import (MEDIA_FILES, current_learner, is_admin, material_url, media_response, page, safe_next, update_session,
                  video_visible)

bp = Blueprint("public", __name__)


@bp.before_request
def _require_name():
    """The name became required later: a learner without one is asked for it once."""
    lr = current_learner()
    if lr and not lr["name"] and request.endpoint not in ("public.learner", "public.learner_clear", "public.set_lang", "public.save", "public.media",
                                                                     "public.send_feedback", "public.send_reactions"):
        flash(i18n.t("id.name_needed"), "info")
        return redirect(url_for("public.learner", next=request.full_path if request.method == "GET" else None))


# ---------------------------------------------------------------------------
# data helpers

def visible_video(video_id: str, *, preview: bool = False):
    row = get_db().execute("SELECT * FROM video WHERE id = ?", (video_id,)).fetchone()
    if row is None:
        abort(404)
    if preview and is_admin():
        return row
    if not video_visible(row):
        abort(404)
    return row


def published_videos():
    return get_db().execute(
        "SELECT v.* FROM video v LEFT JOIN series s ON s.id = v.series_id"
        " WHERE v.is_published = 1 AND (v.series_id IS NULL OR s.is_published = 1)"
        " ORDER BY COALESCE(s.sort_order, v.sort_order), v.series_id, v.episode_no, v.sort_order"
    ).fetchall()


def series_videos(series_id: str, *, include_drafts: bool = False):
    sql = "SELECT * FROM video WHERE series_id = ?" + ("" if include_drafts else " AND is_published = 1")
    return get_db().execute(sql + " ORDER BY episode_no, sort_order", (series_id,)).fetchall()


def learner_id() -> str | None:
    lr = current_learner()
    return lr["id"] if lr else None


def poster_url(v) -> str:
    return url_for("public.media", video_id=v["id"], version=v["media_dir"].rsplit("/", 1)[-1], filename="poster.jpg")


def materials_for(owner_type: str, owner_id: str, *, admin: bool = False):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM material WHERE owner_type = ? AND owner_id = ? AND (is_published = 1 OR ?)"
        " ORDER BY sort_order, id",
        (owner_type, owner_id, int(admin)),
    ).fetchall()
    out = []
    for m in rows:
        files = {f["lang"]: f for f in db.execute("SELECT * FROM material_file WHERE material_id = ?", (m["id"],))}
        f = files.get("zh-CN") if i18n.current() == "zh-CN" and "zh-CN" in files else files.get("ja")
        if f is None and files:
            f = next(iter(files.values()))
        if f is None:
            continue
        out.append({"row": m, "url": material_url(m["id"], f["lang"], f["sha256"], admin=admin)})
    return out


@bp.app_context_processor
def _ctx():
    return {"poster_url": poster_url, "lang": i18n.current()}


def series_of(v):
    if not v["series_id"]:
        return None
    return get_db().execute("SELECT * FROM series WHERE id = ?", (v["series_id"],)).fetchone()


def build_cards(videos, pmap):
    """Group episodes into series cards; single videos stay as they are."""
    db = get_db()
    cards, seen = [], set()
    for v in videos:
        if v["series_id"]:
            if v["series_id"] in seen:
                continue
            seen.add(v["series_id"])
            s = db.execute("SELECT * FROM series WHERE id = ?", (v["series_id"],)).fetchone()
            eps = [e for e in videos if e["series_id"] == v["series_id"]]
            states = [view_state(pmap.get(e["id"]), e) for e in eps]
            done = sum(st["state"] == "done" for st in states)
            cards.append({
                "kind": "series", "series": s, "first": eps[0], "count": s["total_episodes"] or len(eps),
                "published": len(eps), "minutes": round(sum(e["duration"] for e in eps) / 60),
                "done": done, "ratio": done / len(eps) if eps else 0,
                "updated": any(st["updated"] for st in states),
                "started": any(st["state"] != "new" for st in states),
            })
        else:
            cards.append({"kind": "single", "video": v, "state": view_state(pmap.get(v["id"]), v)})
    return cards


# ---------------------------------------------------------------------------
# pages

@bp.route("/")
def index():
    videos = published_videos()
    pmap = progress_map(get_db(), learner_id())
    kind = request.args.get("kind", "all")
    cards = build_cards(videos, pmap)
    if kind in ("series", "single"):
        cards = [c for c in cards if c["kind"] == kind]
    continuing = []
    if pmap:
        byid = {v["id"]: v for v in videos}
        candidates = [p for p in pmap.values() if p["completed_at"] is None and p["video_id"] in byid and p["position"] > 5]
        candidates.sort(key=lambda r: r["updated_at"], reverse=True)
        continuing = [{"video": byid[p["video_id"]], "state": view_state(p, byid[p["video_id"]]),
                       "series": series_of(byid[p["video_id"]])} for p in candidates[:4]]
    resume = continuing[0] if continuing else None
    return page("index.html", cards=cards, kind=kind, resume=resume, continuing=continuing, nav="home",
                picks=recommended_cards(videos, pmap), popular=popular_cards(videos, pmap),
                onboarding=onboarding(videos, pmap), welcome_banner=not learner_id() and request.cookies.get("welcome") != "hide",
                intro=intro_video(videos))


ONB_COOKIE = "onb"


def intro_video(videos=None):
    """The intro video chosen in the site settings, if it is published."""
    vid = site.intro_video_id()
    if not vid:
        return None
    for v in videos if videos is not None else published_videos():
        if v["id"] == vid:
            return v
    return None


def onboarding(videos, pmap):
    """First steps for a learner: shown on the home page until every step is done or the learner hides it."""
    lid = learner_id()
    if not lid or request.cookies.get(ONB_COOKIE) == "hide":
        return None
    intro = intro_video(videos)
    byid = {v["id"]: v for v in videos}
    finished = [p for p in pmap.values() if p["completed_at"] is not None and p["video_id"] in byid]
    db = get_db()
    sent = db.execute("SELECT 1 FROM feedback WHERE learner_id = ? LIMIT 1", (lid,)).fetchone() or \
        db.execute("SELECT 1 FROM reaction WHERE learner_id = ? LIMIT 1", (lid,)).fetchone()
    last = max(finished, key=lambda p: p["completed_at"]) if finished else None
    steps = [{"key": "id", "done": True, "url": url_for("public.learner")}]
    if intro is not None:
        steps.append({"key": "intro", "done": any(p["video_id"] == intro["id"] for p in finished),
                      "url": url_for("public.watch", video_id=intro["id"]), "minutes": max(1, round(intro["duration"] / 60))})
    steps.append({"key": "first", "done": any(intro is None or p["video_id"] != intro["id"] for p in finished),
                  "url": url_for("public.index") + "#all-h"})
    steps.append({"key": "voice", "done": bool(sent),
                  "url": url_for("public.watch", video_id=last["video_id"]) if last else None})
    done = sum(s["done"] for s in steps)
    if done == len(steps):
        return None
    return {"steps": steps, "done": done, "total": len(steps)}


@bp.route("/welcome")
def welcome():
    intro = intro_video()
    ctx = {}
    if intro is not None:
        db = get_db()
        ctx["version"] = intro["media_dir"].rsplit("/", 1)[-1]
        ctx["tracks"] = db.execute("SELECT * FROM subtitle_track WHERE video_id = ? ORDER BY lang", (intro["id"],)).fetchall()
    gid = site.guide_video_id()
    guide = next((v for v in published_videos() if v["id"] == gid), None) if gid else None
    return page("welcome.html", intro=intro, guide=guide, nav="welcome", **ctx)


@bp.post("/onboarding/hide")
def onboarding_hide():
    which = request.form.get("which")
    resp = make_response(redirect(url_for("public.index")))
    if which in ("welcome", ONB_COOKIE):
        resp.set_cookie(which, "hide", max_age=365 * 86400, samesite="Lax", httponly=True, secure=bool(request.is_secure))
    return resp


def _target_card(target_type: str, target_id: str, videos, pmap):
    """A card for a series or a single video, if it is visible."""
    if target_type == "series":
        eps = [v for v in videos if v["series_id"] == target_id]
        cards = build_cards(eps, pmap) if eps else []
    else:
        vids = [v for v in videos if v["id"] == target_id]
        cards = [{"kind": "single", "video": vids[0], "state": view_state(pmap.get(target_id), vids[0])}] if vids else []
    return cards[0] if cards else None


def recommended_cards(videos, pmap) -> list:
    out = []
    for r in fb.active_recommendations(get_db()):
        card = _target_card(r["target_type"], r["target_id"], videos, pmap)
        if card:
            out.append({"card": card, "rec": r})
    return out[:3]


def popular_cards(videos, pmap) -> list:
    out = []
    for target_type, target_id in fb.popular(get_db(), {v["id"] for v in videos}):
        card = _target_card(target_type, target_id, videos, pmap)
        if card:
            out.append(card)
    return out


@bp.route("/series/<series_id>")
def series(series_id):
    db = get_db()
    s = db.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
    if s is None or not s["is_published"]:
        abort(404)
    eps = series_videos(series_id)
    if not eps:
        abort(404)
    pmap = progress_map(db, learner_id())
    rows = [{"video": e, "state": view_state(pmap.get(e["id"]), e)} for e in eps]
    done = sum(r["state"]["state"] == "done" for r in rows)
    next_ep = next((r["video"] for r in rows if r["state"]["state"] != "done"), None)
    last_update = max(e["ingested_at"] for e in eps)
    return page("series.html", s=s, rows=rows, done=done, next_ep=next_ep, last_update=last_update,
                           total_minutes=round(sum(e["duration"] for e in eps) / 60),
                           any_started=any(r["state"]["state"] != "new" for r in rows),
                           materials=materials_for("series", series_id), nav="home")


@bp.route("/watch/<video_id>")
def watch(video_id):
    preview = request.args.get("preview") == "1"
    v = visible_video(video_id, preview=preview)
    db = get_db()
    lid = learner_id()
    p = progress_map(db, lid).get(v["id"]) if lid else None
    state = view_state(p, v)
    chapters = db.execute("SELECT * FROM chapter WHERE video_id = ? ORDER BY idx", (v["id"],)).fetchall()
    transcript = []
    if v["has_transcript"]:
        lang = "zh-CN" if i18n.current() == "zh-CN" else "ja"
        transcript = db.execute(
            "SELECT start, end, text FROM cue WHERE video_id = ? AND lang = ? ORDER BY idx", (v["id"], lang)
        ).fetchall() or db.execute(
            "SELECT start, end, text FROM cue WHERE video_id = ? AND lang = 'ja' ORDER BY idx", (v["id"],)
        ).fetchall()
    tracks = db.execute("SELECT * FROM subtitle_track WHERE video_id = ? ORDER BY lang", (v["id"],)).fetchall()
    series_row, eps, prev_ep, next_ep, series_done = None, [], None, None, 0
    if v["series_id"]:
        series_row = db.execute("SELECT * FROM series WHERE id = ?", (v["series_id"],)).fetchone()
        eps = series_videos(v["series_id"], include_drafts=preview and is_admin())
        pmap = progress_map(db, lid)
        eps = [{"video": e, "state": view_state(pmap.get(e["id"]), e)} for e in eps]
        series_done = sum(e["state"]["state"] == "done" for e in eps)
        ids = [e["video"]["id"] for e in eps]
        if v["id"] in ids:
            i = ids.index(v["id"])
            prev_ep = eps[i - 1]["video"] if i > 0 else None
            next_ep = eps[i + 1]["video"] if i + 1 < len(eps) else None
    adm = preview and is_admin()
    materials = materials_for("video", v["id"], admin=adm)
    if series_row:
        materials += materials_for("series", series_row["id"], admin=adm)
    try:
        start_at = max(0.0, float(request.args.get("t", "")))
    except ValueError:
        start_at = None
    version = v["media_dir"].rsplit("/", 1)[-1]
    player = {
        "videoId": v["id"], "buildId": v["build_id"], "duration": v["duration"],
        "gen": current_learner()["gen"] if lid else None,
        "resetGen": get_db().execute("SELECT reset_gen FROM learner WHERE id = ?", (lid,)).fetchone()[0] if lid else 0,
        "resumeAt": state["position"] if state["state"] == "progress" and state["position"] > 5 else 0,
        "startAt": start_at,
        "saveUrl": url_for("public.save", video_id=v["id"]) if lid and video_visible(v) else None,
        "defaultTrack": "zh-CN" if i18n.current() == "zh-CN" and any(t["lang"] == "zh-CN" for t in tracks) else "ja",
        "feedbackUrl": url_for("public.send_feedback", video_id=v["id"]) if lid and video_visible(v) else None,
        "reactionsUrl": url_for("public.send_reactions", video_id=v["id"]) if lid and video_visible(v) else None,
        "reactions": fb.my_reactions(db, lid, v["id"]),
        "completed": state["state"] == "done",
    }
    return page("watch.html", v=v, state=state, chapters=chapters, transcript=transcript, tracks=tracks,
                           series=series_row, eps=eps, prev_ep=prev_ep, next_ep=next_ep, series_done=series_done,
                           materials=materials, version=version, player=player, preview=preview and is_admin(),
                           notices=json.loads(i18n.loc(v, "notices") or "[]"), sources=json.loads(v["sources"]),
                           authors=json.loads(v["authors"] or "[]"), voices=fb.public_voices(db, v["id"]),
                           fb_tags=fb.TAGS, fb_reactions=fb.REACTIONS, nav="home")


def find_videos(q: str, *, limit: int | None = None, all_hits: bool = True) -> tuple[list[dict], int]:
    """Published videos whose title, subtitle, summary or transcript contains `q`; title matches first.

    Returns (results, total). With all_hits=False each result carries only its first matching cue,
    which keeps the type-ahead list cheap."""
    if not q:
        return [], 0
    db = get_db()
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    visible = {v["id"]: v for v in published_videos()}
    meta_ids = {r["id"] for r in db.execute(
        "SELECT id FROM video WHERE title_ja LIKE :q ESCAPE '\\' OR title_zh LIKE :q ESCAPE '\\'"
        " OR subtitle_ja LIKE :q ESCAPE '\\' OR subtitle_zh LIKE :q ESCAPE '\\'"
        " OR summary_ja LIKE :q ESCAPE '\\' OR summary_zh LIKE :q ESCAPE '\\'",
        {"q": like},
    )}
    counts = {r["video_id"]: r["n"] for r in db.execute(
        "SELECT c.video_id, COUNT(*) AS n FROM cue c JOIN video v ON v.id = c.video_id"
        " WHERE v.has_transcript = 1 AND c.text LIKE ? ESCAPE '\\' GROUP BY c.video_id",
        (like,),
    )}
    ids = [vid for vid in visible if vid in counts or vid in meta_ids]
    ids.sort(key=lambda vid: (-int(vid in meta_ids), -counts.get(vid, 0)))
    total = len(ids)
    if limit is not None:
        ids = ids[:limit]
    results = []
    for vid in ids:
        hits = db.execute(
            "SELECT video_id, start, text, lang FROM cue WHERE video_id = ? AND text LIKE ? ESCAPE '\\' ORDER BY idx"
            + ("" if all_hits else " LIMIT 1"), (vid, like)).fetchall() if vid in counts else []
        results.append({"video": visible[vid], "hits": hits})
    return results, total


def clean_query(raw: str | None) -> str:
    return " ".join((raw or "").split())[:100]


@bp.route("/search")
def search():
    q = clean_query(request.args.get("q"))
    results, _ = find_videos(q)
    # the type filter has controls only in the wide design; the classic page always shows everything
    kind = request.args.get("kind", "all") if site.design() == "wide" else "all"
    counts = {"all": len(results), "series": sum(1 for r in results if r["video"]["series_id"]),
              "single": sum(1 for r in results if not r["video"]["series_id"])}
    if kind in ("series", "single"):
        results = [r for r in results if bool(r["video"]["series_id"]) == (kind == "series")]
    else:
        kind = "all"
    for r in results:
        r["series"] = series_of(r["video"])
    return page("search.html", q=q, results=results, kind=kind, counts=counts)


SUGGEST_MAX = 6


@bp.route("/search/suggest")
def search_suggest():
    """The header search box asks this while the learner types: a few matches as an HTML fragment."""
    q = clean_query(request.args.get("q"))
    results, total = find_videos(q, limit=SUGGEST_MAX, all_hits=False)
    for r in results:
        r["series"] = series_of(r["video"])
    resp = make_response(render_template("_suggest.html", q=q, results=results, total=total))
    resp.headers["Cache-Control"] = "private, max-age=30"
    return resp


@bp.route("/my")
def my():
    lid = learner_id()
    tab = request.args.get("tab", "progress")
    items, stats = [], {"done": 0, "progress": 0, "minutes": 0}
    if lid:
        db = get_db()
        rows = db.execute(
            "SELECT p.*, v.id AS vid FROM progress p JOIN video v ON v.id = p.video_id"
            " WHERE p.learner_id = ? AND v.is_published = 1 ORDER BY p.updated_at DESC",
            (lid,),
        ).fetchall()
        videos = {v["id"]: v for v in published_videos()}
        for p in rows:
            v = videos.get(p["vid"])
            if v is None:
                continue
            st = view_state(p, v)
            stats["done" if st["state"] == "done" else "progress"] += 1
            stats["minutes"] += p["played_seconds"] / 60
            if (tab == "done") == (st["state"] == "done"):
                s = db.execute("SELECT * FROM series WHERE id = ?", (v["series_id"],)).fetchone() if v["series_id"] else None
                items.append({"video": v, "state": st, "progress": p, "series": s})
        stats["minutes"] = round(stats["minutes"])
    return page("my.html", items=items, stats=stats, tab=tab, nav="my")


@bp.post("/my/reset")
def my_reset():
    lid = learner_id()
    if lid:
        reset_progress(get_db(), lid, request.form.get("video_id") or None)
    return redirect(url_for("public.my", tab=request.form.get("tab", "progress")))


@bp.route("/learner", methods=["GET", "POST"])
def learner():
    nxt = safe_next(request.values.get("next"), url_for("public.index"))
    errors = {}
    if request.method == "POST":
        lid = normalize_learner_id(request.form.get("learner_id", ""))
        name = clean_display_name(request.form.get("display_name"))
        if lid is None:
            errors["id"] = i18n.t("id.invalid")
        if not name:
            errors["name"] = i18n.t("id.name_required")
        if not errors:
            upsert_learner(get_db(), lid, name)
            # a new generation: players opened under another id can no longer save
            update_session(learner_id=lid, learner_name=name, gen=secrets.token_urlsafe(12))
            flash(i18n.t("id.saved", id=lid), "ok")
            return redirect(nxt)
    return page("learner.html", errors=errors, next=nxt)


@bp.post("/learner/clear")
def learner_clear():
    update_session(learner_id=None, learner_name="", gen=secrets.token_urlsafe(12))
    flash(i18n.t("id.cleared"), "ok")
    return redirect(url_for("public.index"))


@bp.route("/lang/<code>")
def set_lang(code):
    if code not in i18n.LANGS:
        abort(404)
    resp = make_response(redirect(safe_next(request.args.get("next"), url_for("public.index"))))
    resp.set_cookie("lang", code, max_age=365 * 86400, samesite="Lax", httponly=True,
                    secure=bool(request.is_secure))
    return resp


# ---------------------------------------------------------------------------
# progress API

def _api_learner_and_video(video_id):
    """The learner of this browser (same generation as the page) and a visible video, or an error response."""
    lr = current_learner()
    if not lr:
        return None, None, (jsonify(error="no_learner"), 401)
    data = request.get_json(silent=True) or {}
    if not data.get("gen") or data.get("gen") != lr["gen"]:
        return None, None, (jsonify(error="stale_session"), 409)
    if not lr["name"]:
        return None, None, (jsonify(error="no_name"), 409)
    v = get_db().execute("SELECT * FROM video WHERE id = ?", (video_id,)).fetchone()
    if not video_visible(v):
        return None, None, (jsonify(error="not_found"), 404)
    return lr, v, None


@bp.post("/api/feedback/<video_id>")
def send_feedback(video_id):
    lr, v, err = _api_learner_and_video(video_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        fid = fb.submit(get_db(), v, lr, data)
    except fb.FeedbackError as exc:
        code = str(exc)
        status = {"too_many": 429, "stale_build": 409, "not_found": 404}.get(code, 400)
        return jsonify(error=code), status
    return jsonify(ok=True, id=fid)


@bp.post("/api/reactions/<video_id>")
def send_reactions(video_id):
    lr, v, err = _api_learner_and_video(video_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    kinds = data.get("kinds") if isinstance(data.get("kinds"), list) else []
    return jsonify(ok=True, kinds=fb.set_reactions(get_db(), lr["id"], v["id"], kinds))


@bp.post("/api/progress/<video_id>")
def save(video_id):
    lr = current_learner()
    if not lr:
        return jsonify(error="no_learner"), 401
    data = request.get_json(silent=True) or {}
    if not data.get("gen") or data.get("gen") != lr["gen"]:
        return jsonify(error="stale_session"), 409
    try:
        result = save_progress(
            get_db(), lr["id"], video_id, build_id=str(data.get("buildId", "")),
            position=float(data.get("position", 0)), ranges=data.get("ranges", []),
            client_ts_ms=int(data.get("ts", 0)), reset_gen=int(data.get("resetGen", -1)),
            session=(session["sid"], str(data["gen"])),
        )
    except (ProgressError, TypeError, ValueError) as exc:
        code = str(exc)
        if code == "not_found":
            return jsonify(error=code), 404
        return jsonify(error=code or "bad_request"), 409 if code.startswith("stale_") else 400
    return jsonify(ok=True, **result)


# ---------------------------------------------------------------------------
# media (the app checks visibility; nginx streams the bytes with X-Accel-Redirect)

VERSION_RE = re.compile(r"^[0-9]{8}T[0-9]{6}-[a-z0-9]+(-[a-z0-9]+)*-r[0-9]+$")


@bp.route("/media/<video_id>/<version>/<filename>")
def media(video_id, version, filename):
    if filename not in MEDIA_FILES or not VERSION_RE.match(version):
        abort(404)
    db = get_db()
    v = db.execute("SELECT * FROM video WHERE id = ?", (video_id,)).fetchone()
    if v is None or not (video_visible(v) or is_admin()):
        abort(404)
    rel = f"videos/{video_id}/{version}"
    if rel != v["media_dir"] and not db.execute(
        "SELECT 1 FROM retired_media WHERE rel_path = ? AND video_id = ?", (rel, video_id)
    ).fetchone():
        abort(404)
    return media_response(rel, filename)
