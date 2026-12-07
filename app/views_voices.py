"""Admin pages for learner voices, improvement items, thanks for creators and recommendations."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from . import feedback as fb
from .db import get_db, transaction, utcnow
from .web import admin_editor, admin_required, safe_next

bp = Blueprint("voices", __name__)

STATUS_LABEL = {"new": "未確認", "issue": "改善案件にした", "declined": "見送り", "seen": "確認済み", "done": "反映済み"}
ISSUE_STATUS = {"open": "検討中", "requested": "依頼済み", "done": "反映を確認済み", "dropped": "取りやめ"}


@bp.app_context_processor
def _ctx():
    def new_voices() -> int:
        try:
            return get_db().execute("SELECT count(*) FROM feedback WHERE status = 'new'").fetchone()[0]
        except Exception:  # noqa: BLE001 - the badge must never break a page
            return 0
    return {"new_voices": new_voices}


def _ids(values) -> list[int]:
    out = []
    for v in values:
        if str(v).isdigit():
            out.append(int(v))
    return out


def _video_titles(db) -> list:
    return db.execute(
        "SELECT v.id, v.title_ja, v.subtitle_ja, v.episode_no, s.title_ja AS series_title FROM video v"
        " LEFT JOIN series s ON s.id = v.series_id ORDER BY COALESCE(s.sort_order, v.sort_order), v.series_id,"
        " v.episode_no, v.sort_order").fetchall()


# ---------------------------------------------------------------------------
# voices inbox

@bp.route("/voices")
@admin_required
def voices():
    db = get_db()
    status = request.args.get("status", "new")
    kind = request.args.get("kind", "")
    video_id = request.args.get("video", "")
    sql = ("SELECT f.*, v.title_ja, v.subtitle_ja, v.build_id AS current_build FROM feedback f"
           " JOIN video v ON v.id = f.video_id WHERE 1=1")
    args: list = []
    if status in STATUS_LABEL:
        sql += " AND f.status = ?"
        args.append(status)
    if kind in fb.KINDS:
        sql += " AND f.kind = ?"
        args.append(kind)
    if video_id:
        sql += " AND f.video_id = ?"
        args.append(video_id)
    sql += " ORDER BY f.created_at DESC LIMIT 300"
    rows = db.execute(sql, args).fetchall()
    counts = {r[0]: r[1] for r in db.execute(
        "SELECT kind, count(*) FROM feedback WHERE (? = '' OR status = ?) AND (? = '' OR video_id = ?) GROUP BY kind",
        (status if status in STATUS_LABEL else "", status, video_id, video_id))}
    open_issues = db.execute(
        "SELECT i.*, v.title_ja, v.subtitle_ja FROM issue i JOIN video v ON v.id = i.video_id"
        " WHERE i.status IN ('open', 'requested') ORDER BY i.updated_at DESC").fetchall()
    return render_template("admin/voices.html", rows=rows, status=status, kind=kind, video_id=video_id,
                           counts=counts, videos=_video_titles(db), open_issues=open_issues,
                           status_label=STATUS_LABEL, issue_status=ISSUE_STATUS, nav="voices")


@bp.post("/voices/act")
@admin_required
def voices_act():
    db = get_db()
    ids = _ids(request.form.getlist("ids"))
    action = request.form.get("action", "")
    back = safe_next(request.form.get("next"), url_for("voices.voices"))
    editor = admin_editor()
    if not ids:
        flash("声を選んでください。", "error")
        return redirect(back)
    try:
        if action == "issue_new":
            videos = {r[0] for r in db.execute(
                f"SELECT DISTINCT video_id FROM feedback WHERE id IN ({','.join('?' * len(ids))})", ids)}
            if len(videos) != 1:
                flash("改善案件は動画ごとに作ります。同じ動画の声だけを選んでください。", "error")
                return redirect(back)
            issue_id = fb.create_issue(db, videos.pop(), ids, editor)
            flash("改善案件を作りました。問題・期待する変更・確認条件を書き足してください。", "ok")
            return redirect(url_for("voices.issue", issue_id=issue_id))
        if action == "issue_add":
            issue_id = int(request.form.get("issue_id") or 0)
            fb.add_to_issue(db, issue_id, ids, editor)
            flash("改善案件に追加しました。", "ok")
            return redirect(url_for("voices.issue", issue_id=issue_id))
    except fb.FeedbackError as exc:
        messages = {"mixed_videos": "案件と同じ動画の声だけを追加できます。",
                    "no_improvements": "「こうだと助かる」か「間違いかも」の声を選んでください。",
                    "not_found": "案件が見つかりません。",
                    "already_in_issue": "すでに改善案件に入っている声が含まれています。外してから選び直してください。"}
        flash(messages.get(str(exc), "処理できませんでした。"), "error")
        return redirect(back)
    marks = ",".join("?" * len(ids))
    now = utcnow()
    with transaction(db):
        if action in ("declined", "seen", "new"):
            db.execute(f"UPDATE feedback SET status = ?, handled_by = ?, handled_at = ? WHERE id IN ({marks})"
                       " AND status != 'issue'", (action, editor, now, *ids))
        elif action == "feature":
            db.execute(f"UPDATE feedback SET featured = 1, status = CASE status WHEN 'new' THEN 'seen' ELSE status END,"
                       f" handled_by = ?, handled_at = ? WHERE id IN ({marks}) AND allow_public = 1 AND kind = 'good'",
                       (editor, now, *ids))
        elif action == "unfeature":
            db.execute(f"UPDATE feedback SET featured = 0 WHERE id IN ({marks})", ids)
        else:
            abort(400)
    flash("更新しました。", "ok")
    return redirect(back)


# ---------------------------------------------------------------------------
# improvement items

@bp.route("/issues")
@admin_required
def issues():
    db = get_db()
    rows = db.execute(
        "SELECT i.*, v.title_ja, v.subtitle_ja, v.build_id AS current_build,"
        " (SELECT count(*) FROM issue_point p WHERE p.issue_id = i.id) AS points,"
        " (SELECT count(*) FROM feedback f WHERE f.issue_id = i.id) AS voices"
        " FROM issue i JOIN video v ON v.id = i.video_id ORDER BY i.status = 'done', i.status = 'dropped', i.updated_at DESC"
    ).fetchall()
    return render_template("admin/issues.html", rows=rows, issue_status=ISSUE_STATUS, nav="issues")


@bp.route("/issues/<int:issue_id>", methods=["GET", "POST"])
@admin_required
def issue(issue_id):
    db = get_db()
    row = db.execute("SELECT i.*, v.title_ja, v.subtitle_ja, v.build_id AS current_build FROM issue i"
                     " JOIN video v ON v.id = i.video_id WHERE i.id = ?", (issue_id,)).fetchone()
    if row is None:
        abort(404)
    editor = admin_editor()
    if request.method == "POST":
        f = request.form
        action = f.get("action", "save")
        if action == "confirm":
            try:
                fb.confirm_issue(db, issue_id, editor)
                flash("反映を確認しました。元の声も「反映済み」になりました。", "ok")
            except fb.FeedbackError:
                flash("まだ新しい版が取り込まれていません。", "error")
            return redirect(url_for("voices.issue", issue_id=issue_id))
        now = utcnow()
        with transaction(db):
            # read again under the write lock: a confirmation may have landed since the page was read
            row = db.execute("SELECT status, requested_at FROM issue WHERE id = ?", (issue_id,)).fetchone()
            if row is None:
                abort(404)
            for p in db.execute("SELECT id FROM issue_point WHERE issue_id = ?", (issue_id,)).fetchall():
                pid = p["id"]
                if f.get(f"delete_{pid}"):
                    ids = json.loads(db.execute("SELECT feedback_ids FROM issue_point WHERE id = ?", (pid,)).fetchone()[0])
                    db.execute("DELETE FROM issue_point WHERE id = ?", (pid,))
                    if ids:
                        db.execute(f"UPDATE feedback SET status = 'new', issue_id = NULL WHERE issue_id = ?"
                                   f" AND id IN ({','.join('?' * len(ids))})", (issue_id, *ids))
                    continue
                topic = f.get(f"topic_{pid}") if f.get(f"topic_{pid}") in ("content", "translation") else "content"
                db.execute("UPDATE issue_point SET problem = ?, change = ?, check_text = ?, topic = ? WHERE id = ?",
                           (f.get(f"problem_{pid}", "").strip()[:2000], f.get(f"change_{pid}", "").strip()[:2000],
                            f.get(f"check_{pid}", "").strip()[:2000], topic, pid))
            # a completed issue stays completed: only "反映を確認" sets it, and nothing here reopens it
            if row["status"] == "done":
                status = "done"
            else:
                status = f.get("status") if f.get("status") in ISSUE_STATUS and f.get("status") != "done" else row["status"]
            requested_at = row["requested_at"] or (now if status == "requested" else None)
            db.execute("UPDATE issue SET note = ?, status = ?, requested_at = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                       (f.get("note", "").strip()[:4000], status, requested_at, editor, now, issue_id))
            if status == "dropped":
                db.execute("UPDATE feedback SET status = 'declined', handled_by = ?, handled_at = ? WHERE issue_id = ?",
                           (editor, now, issue_id))
        flash("保存しました。", "ok")
        return redirect(url_for("voices.issue", issue_id=issue_id))
    points = db.execute("SELECT * FROM issue_point WHERE issue_id = ? ORDER BY sort_order, id", (issue_id,)).fetchall()
    sources = {}
    for p in points:
        ids = json.loads(p["feedback_ids"])
        sources[p["id"]] = db.execute(
            f"SELECT * FROM feedback WHERE id IN ({','.join('?' * len(ids))}) ORDER BY created_at", ids).fetchall() if ids else []
    return render_template("admin/issue.html", row=row, points=points, sources=sources,
                           prompt=fb.build_prompt(db, issue_id), issue_status=ISSUE_STATUS, fmt_ts=fb.fmt_ts,
                           point_label=fb.point_label, point_place=fb.point_place, nav="issues")


@bp.route("/issues/<int:issue_id>/prompt.md")
@admin_required
def issue_prompt(issue_id):
    db = get_db()
    row = db.execute("SELECT video_id FROM issue WHERE id = ?", (issue_id,)).fetchone()
    if row is None:
        abort(404)
    text = fb.build_prompt(db, issue_id)
    return Response(text, mimetype="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="request-{row["video_id"]}-{issue_id}.md"'})


# ---------------------------------------------------------------------------
# what reached the creators

PERIODS = {"30": 30, "90": 90, "365": 365}


@bp.route("/thanks")
@admin_required
def thanks():
    db = get_db()
    series_id = request.args.get("series", "")
    video_id = request.args.get("video", "")
    author = request.args.get("author", "")
    period = request.args.get("period", "90") if request.args.get("period") in PERIODS else "90"
    since = (datetime.now(timezone.utc) - timedelta(days=PERIODS[period])).isoformat(timespec="seconds")
    all_videos = db.execute("SELECT id, series_id, title_ja, subtitle_ja, episode_no, authors FROM video").fetchall()
    authors = sorted({a["name"] for v in all_videos for a in json.loads(v["authors"] or "[]")})
    chosen = [v for v in all_videos
              if (not series_id or v["series_id"] == series_id) and (not video_id or v["id"] == video_id)
              and (not author or author in [a["name"] for a in json.loads(v["authors"] or "[]")])]
    data = fb.thanks(db, [v["id"] for v in chosen], since) if (series_id or video_id or author) else None
    series = db.execute("SELECT id, title_ja FROM series ORDER BY sort_order, id").fetchall()
    return render_template("admin/thanks.html", data=data, series=series, videos=_video_titles(db), authors=authors,
                           series_id=series_id, video_id=video_id, author=author, period=period, chosen=chosen,
                           reactions=fb.REACTIONS, fmt_ts=fb.fmt_ts, nav="thanks")


# ---------------------------------------------------------------------------
# recommendations

@bp.route("/reco", methods=["GET", "POST"])
@admin_required
def reco():
    db = get_db()
    if request.method == "POST":
        f = request.form
        target = f.get("target", "")
        if ":" not in target:
            abort(400)
        target_type, target_id = target.split(":", 1)
        table = {"video": "video", "series": "series"}.get(target_type)
        if not table or not db.execute(f"SELECT 1 FROM {table} WHERE id = ?", (target_id,)).fetchone():
            abort(400)
        until = f.get("until", "").strip() or None
        if until:
            try:
                datetime.strptime(until, "%Y-%m-%d")
            except ValueError:
                flash("表示期限は YYYY-MM-DD で入力してください。", "error")
                return redirect(url_for("voices.reco"))
        fields = (target_type, target_id, f.get("audience_ja", "").strip()[:80], f.get("audience_zh", "").strip()[:80],
                  f.get("reason_ja", "").strip()[:200], f.get("reason_zh", "").strip()[:200], until, admin_editor(), utcnow())
        rid = f.get("id", "")
        dup = db.execute("SELECT id FROM recommendation WHERE target_type = ? AND target_id = ? AND id != ?",
                         (target_type, target_id, int(rid) if rid.isdigit() else -1)).fetchone()
        if dup:
            flash("この教材はすでにおすすめに入っています。既存のものを編集してください。", "error")
            return redirect(url_for("voices.reco", edit=dup["id"]))
        with transaction(db):
            if rid.isdigit():
                db.execute("UPDATE recommendation SET target_type = ?, target_id = ?, audience_ja = ?, audience_zh = ?,"
                           " reason_ja = ?, reason_zh = ?, until = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                           (*fields, int(rid)))
            else:
                order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM recommendation").fetchone()[0]
                db.execute("INSERT INTO recommendation (target_type, target_id, audience_ja, audience_zh, reason_ja, reason_zh,"
                           " until, updated_by, updated_at, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?)", (*fields, order))
        flash("保存しました。トップに出るのは期限内の上位3件です。", "ok")
        return redirect(url_for("voices.reco"))
    rows = db.execute("SELECT * FROM recommendation ORDER BY sort_order, id").fetchall()
    names = {f"video:{v['id']}": v["title_ja"] + (f" {v['subtitle_ja']}" if v["subtitle_ja"] else "")
             for v in db.execute("SELECT id, title_ja, subtitle_ja FROM video")}
    names.update({f"series:{s['id']}": s["title_ja"] for s in db.execute("SELECT id, title_ja FROM series")})
    edit = None
    if request.args.get("edit", "").isdigit():
        edit = db.execute("SELECT * FROM recommendation WHERE id = ?", (int(request.args["edit"]),)).fetchone()
    today = datetime.now().date().isoformat()
    return render_template("admin/reco.html", rows=rows, names=names, edit=edit, today=today,
                           series=db.execute("SELECT id, title_ja FROM series ORDER BY sort_order, id").fetchall(),
                           videos=_video_titles(db), nav="reco")


@bp.post("/reco/<int:rid>/delete")
@admin_required
def reco_delete(rid):
    db = get_db()
    with transaction(db):
        db.execute("DELETE FROM recommendation WHERE id = ?", (rid,))
    flash("削除しました。", "ok")
    return redirect(url_for("voices.reco"))


@bp.post("/reco/<int:rid>/move")
@admin_required
def reco_move(rid):
    db = get_db()
    rows = [r["id"] for r in db.execute("SELECT id FROM recommendation ORDER BY sort_order, id")]
    if rid not in rows:
        abort(404)
    i = rows.index(rid)
    j = i - 1 if request.form.get("dir") == "up" else i + 1
    if 0 <= j < len(rows):
        rows[i], rows[j] = rows[j], rows[i]
        with transaction(db):
            for n, r in enumerate(rows):
                db.execute("UPDATE recommendation SET sort_order = ? WHERE id = ?", (n, r))
    return redirect(url_for("voices.reco"))
