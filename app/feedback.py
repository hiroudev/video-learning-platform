"""Learner voices, thanks reactions, improvement items, recommendations and popularity.

No scores: learners send "good / this would help / maybe wrong" about a moment of a video, and
optional positive reactions after finishing it. Admins turn voices into improvement items and
copy a ready-made prompt for the video pipeline; positive voices go to the material creators.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from .db import transaction, utcnow

KINDS = ("good", "better", "wrong")
SOURCES = ("scene", "done")
REACTIONS = ("helpful", "discovery", "usable")
TAGS = {
    "good": ("clear", "example", "figure", "practical", "length"),
    "better": ("fast", "example_wanted", "terms", "figure_wanted", "more_detail"),
    "wrong": ("content", "subtitle", "translation", "source"),
}
TAG_LABEL_JA = {
    "clear": "わかりやすい", "example": "例がいい", "figure": "図がわかりやすい", "practical": "すぐ使える",
    "length": "長さがちょうどいい", "fast": "速くて追いつけない", "example_wanted": "具体例がほしい",
    "terms": "用語が難しい", "figure_wanted": "図がほしい", "more_detail": "もっと詳しく",
    "content": "内容の誤り", "subtitle": "字幕の誤字", "translation": "中国語訳", "source": "出典・数値",
}
MAX_BODY = 1000
MAX_PER_HOUR = 20
POPULAR_DAYS = 30
POPULAR_MIN_LEARNERS = 3


class FeedbackError(Exception):
    pass


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# context of a moment

def moment(conn: sqlite3.Connection, video_id: str, at: float, lang: str) -> dict:
    """Chapter, segment and subtitle line at `at` seconds (the line shown in `lang`, else Japanese)."""
    chapter = conn.execute(
        "SELECT title_ja FROM chapter WHERE video_id = ? AND start <= ? ORDER BY start DESC LIMIT 1", (video_id, at + 0.01)
    ).fetchone()
    langs = [lang, "ja"] if lang in ("ja", "zh-CN") and lang != "ja" else ["ja"]
    cue = None
    for lg in langs:
        cue = conn.execute(
            "SELECT scene, segment, start, end, text, lang FROM cue WHERE video_id = ? AND lang = ? AND start <= ?"
            " ORDER BY start DESC LIMIT 1",
            (video_id, lg, at + 0.01),
        ).fetchone()
        if cue:
            break
    return {
        "chapter_title": chapter["title_ja"] if chapter else "",
        "scene": cue["scene"] if cue else "",
        "segment": cue["segment"] if cue else "",
        "seg_start": cue["start"] if cue else None,
        "seg_end": cue["end"] if cue else None,
        "quote": cue["text"] if cue else "",
        "lang": cue["lang"] if cue else ("off" if lang == "off" else "ja"),
    }


# ---------------------------------------------------------------------------
# learner side

def _clean_text(value, limit: int) -> str:
    text = str(value or "").replace("\r\n", "\n").strip()
    text = "".join(ch for ch in text if ch == "\n" or ch >= " ")
    return text[:limit]


def submit(conn: sqlite3.Connection, video, learner: dict, data: dict) -> int:
    """Store one voice. `video` must be visible to the learner (checked by the caller)."""
    kind = data.get("kind")
    source = data.get("source", "scene")
    if kind not in KINDS or source not in SOURCES:
        raise FeedbackError("bad_kind")
    tags = [t for t in (data.get("tags") or []) if isinstance(t, str) and t in TAGS[kind]][:5]
    body = _clean_text(data.get("body"), MAX_BODY)
    if not body and not tags and source == "scene" and kind != "good":
        raise FeedbackError("empty")
    if source == "done" and not body:
        raise FeedbackError("empty")
    ctx = {"chapter_title": "", "scene": "", "segment": "", "seg_start": None, "seg_end": None, "quote": "", "lang": "ja"}
    at = None
    if source == "scene":
        try:
            at = min(max(0.0, float(data.get("at"))), float(video["duration"]))
        except (TypeError, ValueError):
            raise FeedbackError("bad_time") from None
    build_id = str(data.get("buildId") or "")
    since = (_now_dt() - timedelta(hours=1)).isoformat(timespec="seconds")
    with transaction(conn):
        # the player must be showing the current build, or the moment would point at other content
        current = conn.execute("SELECT build_id FROM video WHERE id = ?", (video["id"],)).fetchone()
        if current is None:
            raise FeedbackError("not_found")
        if build_id != current["build_id"]:
            raise FeedbackError("stale_build")
        if source == "scene":
            ctx = moment(conn, video["id"], at, str(data.get("lang") or "ja"))
        recent = conn.execute(
            "SELECT count(*) FROM feedback WHERE learner_id = ? AND created_at > ?", (learner["id"], since)
        ).fetchone()[0]
        if recent >= MAX_PER_HOUR:
            raise FeedbackError("too_many")
        cur = conn.execute(
            "INSERT INTO feedback (video_id, build_id, source, kind, at, chapter_title, scene, segment, seg_start, seg_end,"
            " lang, quote, tags, body, learner_id, learner_name, allow_public, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (video["id"], build_id, source, kind, at, ctx["chapter_title"], ctx["scene"], ctx["segment"],
             ctx["seg_start"], ctx["seg_end"], ctx["lang"],
             ctx["quote"], json.dumps(tags), body, learner["id"], learner["name"],
             1 if kind == "good" and data.get("allowPublic") else 0, utcnow()),
        )
    return cur.lastrowid


def set_reactions(conn: sqlite3.Connection, learner_id: str, video_id: str, kinds) -> list[str]:
    chosen = sorted({k for k in (kinds or []) if k in REACTIONS})
    with transaction(conn):
        conn.execute("DELETE FROM reaction WHERE learner_id = ? AND video_id = ?", (learner_id, video_id))
        for k in chosen:
            conn.execute("INSERT INTO reaction VALUES (?, ?, ?, ?)", (learner_id, video_id, k, utcnow()))
    return chosen


def my_reactions(conn: sqlite3.Connection, learner_id: str | None, video_id: str) -> list[str]:
    if not learner_id:
        return []
    return [r[0] for r in conn.execute(
        "SELECT kind FROM reaction WHERE learner_id = ? AND video_id = ? ORDER BY kind", (learner_id, video_id))]


def public_voices(conn: sqlite3.Connection, video_id: str, limit: int = 12) -> list:
    """Comments the learner agreed to show AND an admin chose. Shown without names."""
    return conn.execute(
        "SELECT at, body, source, created_at FROM feedback WHERE video_id = ? AND kind = 'good' AND allow_public = 1"
        " AND featured = 1 AND body != '' ORDER BY created_at DESC LIMIT ?", (video_id, limit),
    ).fetchall()


# ---------------------------------------------------------------------------
# top page

def active_recommendations(conn: sqlite3.Connection) -> list:
    today = datetime.now().date().isoformat()
    return conn.execute(
        "SELECT * FROM recommendation WHERE until IS NULL OR until >= ? ORDER BY sort_order, id", (today,)
    ).fetchall()


def popular(conn: sqlite3.Connection, visible_ids: set[str], limit: int = 4, days: int = POPULAR_DAYS,
            min_learners: int = POPULAR_MIN_LEARNERS) -> list[tuple[str, str]]:
    """Series / single videos most learners started in the last `days` days: [(type, id)].

    Counts are never shown; a minimum number of learners keeps one person from making a list.
    """
    since = (_now_dt() - timedelta(days=days)).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT v.id, v.series_id, p.learner_id FROM progress p JOIN video v ON v.id = p.video_id WHERE p.started_at >= ?",
        (since,),
    ).fetchall()
    learners: dict[tuple[str, str], set] = {}
    for r in rows:
        if r["id"] not in visible_ids:
            continue
        key = ("series", r["series_id"]) if r["series_id"] else ("video", r["id"])
        learners.setdefault(key, set()).add(r["learner_id"])
    ranked = sorted((k for k, v in learners.items() if len(v) >= min_learners), key=lambda k: (-len(learners[k]), k))
    return ranked[:limit]


# ---------------------------------------------------------------------------
# admin: improvement items

def create_issue(conn: sqlite3.Connection, video_id: str, feedback_ids: list[int], editor: str) -> int:
    """New item from improvement voices of one video; voices on the same segment and kind share a point."""
    video = conn.execute("SELECT id, build_id FROM video WHERE id = ?", (video_id,)).fetchone()
    if video is None:
        raise FeedbackError("not_found")
    now = utcnow()
    with transaction(conn):
        rows = _improvement_rows(conn, video_id, feedback_ids)
        cur = conn.execute(
            "INSERT INTO issue (video_id, base_build_id, created_by, created_at, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", (video_id, video["build_id"], editor, now, editor, now))
        issue_id = cur.lastrowid
        _add_points(conn, issue_id, rows, start=0)
    return issue_id


def add_to_issue(conn: sqlite3.Connection, issue_id: int, feedback_ids: list[int], editor: str) -> None:
    issue = conn.execute("SELECT * FROM issue WHERE id = ?", (issue_id,)).fetchone()
    if issue is None:
        raise FeedbackError("not_found")
    with transaction(conn):
        rows = _improvement_rows(conn, issue["video_id"], feedback_ids)
        start = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM issue_point WHERE issue_id = ?",
                             (issue_id,)).fetchone()[0]
        _add_points(conn, issue_id, rows, start=start)
        conn.execute("UPDATE issue SET updated_by = ?, updated_at = ? WHERE id = ?", (editor, utcnow(), issue_id))


def _improvement_rows(conn, video_id, feedback_ids):
    ids = [int(i) for i in feedback_ids]
    if not ids:
        raise FeedbackError("empty")
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT * FROM feedback WHERE id IN ({marks}) ORDER BY at, id", ids).fetchall()
    if len(rows) != len(ids) or any(r["video_id"] != video_id for r in rows):
        raise FeedbackError("mixed_videos")
    rows = [r for r in rows if r["kind"] in ("better", "wrong")]
    if any(r["issue_id"] is not None for r in rows):
        raise FeedbackError("already_in_issue")
    if not rows:
        raise FeedbackError("no_improvements")
    return rows


def _add_points(conn, issue_id, rows, start):
    groups: dict[tuple, list] = {}
    for r in rows:
        key = (r["kind"], r["segment"] or f"t{int(r['at'] or 0)}", r["source"])
        groups.setdefault(key, []).append(r)
    for n, (_, group) in enumerate(sorted(groups.items(), key=lambda kv: (kv[1][0]["at"] or 0))):
        first = group[0]
        tags = dict.fromkeys(TAG_LABEL_JA.get(t, t) for g in group for t in json.loads(g["tags"]))
        problem = " / ".join(dict.fromkeys(g["body"] for g in group if g["body"]))
        if tags:
            problem = (problem + " " if problem else "") + "［" + "・".join(tags) + "］"
        topic = "translation" if any("translation" in json.loads(g["tags"]) for g in group) else "content"
        conn.execute(
            "INSERT INTO issue_point (issue_id, sort_order, kind, topic, at, scene, segment, seg_start, seg_end,"
            " chapter_title, lang, quote, problem, feedback_ids) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (issue_id, start + n, first["kind"], topic, first["at"], first["scene"], first["segment"],
             first["seg_start"], first["seg_end"], first["chapter_title"], first["lang"], first["quote"],
             problem[:2000], json.dumps([g["id"] for g in group])),
        )
        marks = ",".join("?" * len(group))
        conn.execute(f"UPDATE feedback SET status = 'issue', issue_id = ? WHERE id IN ({marks})",
                     (issue_id, *[g["id"] for g in group]))


def fmt_ts(seconds) -> str:
    if seconds is None:
        return ""
    s = int(round(float(seconds)))
    return f"{s // 60:02d}:{s % 60:02d}"


KIND_LABEL = {"good": "よかった", "better": "わかりにくい", "wrong": "誤りの疑い"}
LANG_LABEL = {"ja": "日本語字幕", "zh-CN": "中国語字幕", "off": "字幕なし"}


def point_label(p) -> str:
    return "翻訳" if p["topic"] == "translation" else KIND_LABEL[p["kind"]]


def point_place(p) -> str:
    """Where, in the form of the deliverable rules: `s4 / s4-2（04:18〜04:23）`."""
    ids = " / ".join(x for x in (p["scene"], p["segment"]) if x)
    if p["seg_start"] is not None and p["seg_end"] is not None:
        span = f"{fmt_ts(p['seg_start'])}〜{fmt_ts(p['seg_end'])}"
    else:
        span = fmt_ts(p["at"])
    if ids:
        return f"{ids}（{span}）" if span else ids
    return span or "動画全体"


def build_prompt(conn: sqlite3.Connection, issue_id: int) -> str:
    """The request for the video pipeline, in Markdown (deliverable rules v1.1, chapter 12).

    Places are given by scene / segment id (stable across builds) plus the current subtitle;
    times are a guide. Learner ids and names are left out.
    """
    issue = conn.execute("SELECT * FROM issue WHERE id = ?", (issue_id,)).fetchone()
    video = conn.execute("SELECT * FROM video WHERE id = ?", (issue["video_id"],)).fetchone()
    series = conn.execute("SELECT title_ja FROM series WHERE id = ?", (video["series_id"],)).fetchone() \
        if video["series_id"] else None
    points = conn.execute("SELECT * FROM issue_point WHERE issue_id = ? ORDER BY sort_order, id", (issue_id,)).fetchall()
    title = video["title_ja"] + (f"（{video['subtitle_ja']}）" if video["subtitle_ja"] else "")
    lines = [f"# 修正依頼：{title}", ""]
    if series:
        lines.append(f"シリーズ: {series['title_ja']} 第{video['episode_no']}回")
    lines += [
        f"対象 video_id: {video['id']}",
        f"元にする版: build_id {issue['base_build_id']}（学習者の声はこの版を見て送られたもの。"
        "項目に別の版が書かれている場合はそちらを見て送られたもの）",
        "作業ルール: 共通の成果物ルール（v1.1 以降）に従う。場所はシーン ID・segment ID と「現在の字幕」で特定し、時刻は目安とする。"
        "依頼された箇所だけを直し、ID は保つ。日本語を変えた segment は zh-CN.json も訳し直して reviewed を false にする。",
        "",
        "## 変更してほしいこと",
    ]
    for n, p in enumerate(points, 1):
        lines += ["", f"### {n}. {point_label(p)}：{point_place(p)}"]
        fids = json.loads(p["feedback_ids"])
        builds = sorted({r[0] for r in conn.execute(
            f"SELECT build_id FROM feedback WHERE id IN ({','.join('?' * len(fids))})", fids)}) if fids else []
        if p["segment"]:
            current = conn.execute("SELECT text FROM cue WHERE video_id = ? AND lang = 'ja' AND segment = ? ORDER BY idx",
                                   (video["id"], p["segment"])).fetchall()
            now_text = "".join(c[0] for c in current)
            if now_text:
                lines.append(f"- 現在の字幕：「{now_text}」")
            if p["topic"] == "translation" or p["lang"] == "zh-CN":
                zh = conn.execute("SELECT text FROM cue WHERE video_id = ? AND lang = 'zh-CN' AND segment = ? ORDER BY idx",
                                  (video["id"], p["segment"])).fetchall()
                if zh:
                    lines.append(f"- 現在の中国語字幕：「{''.join(c[0] for c in zh)}」")
            if p["quote"] and p["quote"] not in (now_text,):
                lines.append(f"- 学習者が見ていた{LANG_LABEL.get(p['lang'], '字幕')}：「{p['quote']}」")
        elif p["quote"]:
            lines.append(f"- 学習者が見ていた{LANG_LABEL.get(p['lang'], '字幕')}：「{p['quote']}」")
        if p["chapter_title"]:
            lines.append(f"- 章：{p['chapter_title']}")
        if builds and builds != [issue["base_build_id"]]:
            lines.append(f"- ※指摘は build {', '.join(builds)}")
        if p["problem"]:
            lines.append(f"- 問題：{p['problem']}")
        if fids:
            lines.append(f"- 学習者の声：{len(fids)}件")
        if p["change"]:
            lines.append(f"- 期待する変更：{p['change']}")
        if p["check_text"]:
            lines.append(f"- 確認条件：{p['check_text']}")
    if issue["note"]:
        lines += ["", "## 補足", issue["note"]]
    good = conn.execute(
        "SELECT at, scene, segment, chapter_title, body FROM feedback WHERE video_id = ? AND kind = 'good' AND body != ''"
        " AND status != 'declined' ORDER BY at IS NULL, at, id LIMIT 8", (video["id"],)).fetchall()
    if good:
        lines += ["", "## 変えないでほしい点（好評）"]
        kept = []
        for g in good:
            where = " ".join(x for x in (" / ".join(y for y in (g["scene"], g["segment"]) if y), fmt_ts(g["at"]),
                                         g["chapter_title"] and f"「{g['chapter_title']}」") if x)
            kept.append(f"- {where + '：' if where else ''}{g['body'][:120]}")
        lines += list(dict.fromkeys(kept))
    lines += ["", "## 報告", "項目ごとに「対応済み／対応せず（理由）／要相談」、変えたシーン・segment の ID、確認条件の確かめ方を書く。"
              "最後に新しい build_id と bundle_rev、消えた ID・増えた ID を書く。", ""]
    return "\n".join(lines)


def confirm_issue(conn: sqlite3.Connection, issue_id: int, editor: str) -> None:
    """The change is in the current build: close the item and its voices."""
    issue = conn.execute("SELECT i.*, v.build_id AS current_build FROM issue i JOIN video v ON v.id = i.video_id"
                         " WHERE i.id = ?", (issue_id,)).fetchone()
    if issue is None:
        raise FeedbackError("not_found")
    if issue["current_build"] == issue["base_build_id"]:
        raise FeedbackError("no_new_build")
    now = utcnow()
    with transaction(conn):
        conn.execute("UPDATE issue SET status = 'done', done_build_id = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                     (issue["current_build"], editor, now, issue_id))
        conn.execute("UPDATE feedback SET status = 'done', handled_by = ?, handled_at = ? WHERE issue_id = ?",
                     (editor, now, issue_id))


# ---------------------------------------------------------------------------
# admin: what reached the creators

def thanks(conn: sqlite3.Connection, video_ids: list[str], since: str) -> dict:
    if not video_ids:
        return {"reactions": {}, "voices": [], "improved": []}
    marks = ",".join("?" * len(video_ids))
    reactions = {k: 0 for k in REACTIONS}
    for r in conn.execute(f"SELECT kind, count(*) FROM reaction WHERE video_id IN ({marks}) AND created_at >= ?"
                          " GROUP BY kind", (*video_ids, since)):
        reactions[r[0]] = r[1]
    voices = conn.execute(
        f"SELECT f.*, v.title_ja, v.subtitle_ja, v.episode_no FROM feedback f JOIN video v ON v.id = f.video_id"
        f" WHERE f.video_id IN ({marks}) AND f.kind = 'good' AND f.body != '' AND f.status != 'declined'"
        f" AND f.created_at >= ? ORDER BY f.created_at DESC", (*video_ids, since)).fetchall()
    improved = conn.execute(
        f"SELECT i.*, v.title_ja, v.episode_no, (SELECT count(*) FROM issue_point p WHERE p.issue_id = i.id) AS points,"
        f" (SELECT count(*) FROM feedback f WHERE f.issue_id = i.id) AS voices"
        f" FROM issue i JOIN video v ON v.id = i.video_id WHERE i.video_id IN ({marks}) AND i.status = 'done'"
        f" AND i.updated_at >= ? ORDER BY i.updated_at DESC", (*video_ids, since)).fetchall()
    return {"reactions": reactions, "voices": voices, "improved": improved}
