import json
import re

from app import feedback as fb
from app.db import connect
from app.ingest import ingest_path
from tests.conftest import make_manifest, write_bundle
from tests.test_web import csrf, player_cfg, setup_video, sign_in


def admin_login(client):
    token = csrf(client, "/admin/login")
    client.post("/admin/login", data={"password": "admin-pass", "editor": "佐藤", "csrf_token": token})
    return token


def send(client, cfg, token, **body):
    body.setdefault("gen", cfg["gen"])
    body.setdefault("buildId", cfg["buildId"])
    return client.post(cfg["feedbackUrl"], json=body, headers={"X-CSRF-Token": token})


def test_scene_feedback_keeps_the_moment(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    r = send(client, cfg, token, source="scene", kind="wrong", at=5.0, lang="ja", tags=["subtitle", "bogus"], body="誤字です")
    assert r.status_code == 200, r.json
    c = connect(settings.database_path)
    f = c.execute("SELECT * FROM feedback").fetchone()
    assert f["learner_name"] == "山田 太郎" and f["build_id"] == cfg["buildId"]
    assert f["scene"] and f["segment"].startswith(f["scene"]) and f["quote"] and f["seg_start"] <= 5.0 <= f["seg_end"]
    assert json.loads(f["tags"]) == ["subtitle"] and f["allow_public"] == 0
    # an improvement needs a text or a quick choice
    assert send(client, cfg, token, source="scene", kind="better", at=1, body=" ").status_code == 400
    # an old page (other generation) cannot send
    assert send(client, cfg, token, gen="old", source="scene", kind="good", at=1).status_code == 409
    # a page still playing an older build cannot send: its moment would point at other content
    r = send(client, cfg, token, buildId="20200101T000000-old", source="scene", kind="good", at=1)
    assert r.status_code == 409 and r.json["error"] == "stale_build"


def test_feedback_needs_a_learner_and_a_visible_video(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    assert client.post("/api/feedback/demo-01", json={}, headers={"X-CSRF-Token": csrf(client)}).status_code == 401
    token = sign_in(client)
    cfg = player_cfg(client)
    c = connect(settings.database_path)
    c.execute("UPDATE series SET is_published = 0")
    assert send(client, cfg, token, source="scene", kind="good", at=1).status_code == 404


def test_public_voices_need_consent_and_admin_choice(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    send(client, cfg, token, source="done", kind="good", body="とても良かった", allowPublic=True)
    send(client, cfg, token, source="done", kind="good", body="内緒の感想", allowPublic=False)
    c = connect(settings.database_path)
    ids = [r[0] for r in c.execute("SELECT id FROM feedback ORDER BY id")]
    admin = admin_login(client)
    client.post("/admin/voices/act", data={"csrf_token": csrf(client, "/admin/voices"), "ids": ids, "action": "feature"})
    html = client.get("/watch/demo-01").get_data(as_text=True)
    assert "とても良かった" in html and "内緒の感想" not in html and "山田" not in html.split("panel-voices")[1][:2000]
    assert admin


def test_reactions_are_replaced(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    r = client.post(cfg["reactionsUrl"], json={"gen": cfg["gen"], "kinds": ["helpful", "usable", "bad"]},
                    headers={"X-CSRF-Token": token})
    assert r.json["kinds"] == ["helpful", "usable"]
    client.post(cfg["reactionsUrl"], json={"gen": cfg["gen"], "kinds": ["discovery"]}, headers={"X-CSRF-Token": token})
    assert player_cfg(client)["reactions"] == ["discovery"]


def test_issue_prompt_and_confirmation(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    send(client, cfg, token, source="scene", kind="wrong", at=5.0, lang="ja", body="数値が古い")
    send(client, cfg, token, source="scene", kind="better", at=5.2, lang="ja", tags=["example_wanted"], body="")
    send(client, cfg, token, source="scene", kind="good", at=8.0, lang="ja", body="図がわかりやすい")
    c = connect(settings.database_path)
    ids = [r[0] for r in c.execute("SELECT id FROM feedback ORDER BY id")]
    admin_login(client)
    t = csrf(client, "/admin/voices")
    r = client.post("/admin/voices/act", data={"csrf_token": t, "ids": ids[:2], "action": "issue_new"})
    assert r.status_code == 302 and "/admin/issues/" in r.headers["Location"]
    issue_id = int(r.headers["Location"].rsplit("/", 1)[1])
    points = c.execute("SELECT * FROM issue_point WHERE issue_id = ?", (issue_id,)).fetchall()
    assert len(points) == 2
    t = csrf(client, f"/admin/issues/{issue_id}")
    form = {"csrf_token": t, "action": "save", "status": "requested", "note": ""}
    for p in points:
        form[f"problem_{p['id']}"] = p["problem"] or "例が足りない"
        form[f"change_{p['id']}"] = "直す"
        form[f"check_{p['id']}"] = "確認する"
        form[f"topic_{p['id']}"] = "content"
    client.post(f"/admin/issues/{issue_id}", data=form)
    prompt = client.get(f"/admin/issues/{issue_id}/prompt.md").get_data(as_text=True)
    seg = points[0]["segment"]
    assert f"対象 video_id: demo-01" in prompt and seg in prompt and "現在の字幕：" in prompt
    assert "誤りの疑い" in prompt and "数値が古い" in prompt and "期待する変更：直す" in prompt
    assert "## 変えないでほしい点（好評）" in prompt and "図がわかりやすい" in prompt
    assert "山田" not in prompt and "A1" not in prompt
    assert "具体例がほしい" in prompt
    # a voice already in an issue cannot be put in another
    r = client.post("/admin/voices/act", data={"csrf_token": csrf(client, "/admin/voices"), "ids": ids[:1], "action": "issue_new"})
    assert c.execute("SELECT count(*) FROM issue").fetchone()[0] == 1
    # no new build yet: cannot confirm
    client.post(f"/admin/issues/{issue_id}", data={"csrf_token": t, "action": "confirm"})
    assert c.execute("SELECT status FROM issue").fetchone()[0] == "requested"
    [res] = ingest_path(c, settings, write_bundle(tmp_path / "b2", build_id="20261207T080000-demo-01", rev=2))
    assert res.status == "ok", res.message
    client.post(f"/admin/issues/{issue_id}", data={"csrf_token": t, "action": "confirm"})
    assert c.execute("SELECT status, done_build_id FROM issue").fetchone()[:] == ("done", "20261207T080000-demo-01")
    assert {r[0] for r in c.execute("SELECT status FROM feedback WHERE issue_id IS NOT NULL")} == {"done"}
    # editing the note of a completed issue keeps it completed
    client.post(f"/admin/issues/{issue_id}", data={"csrf_token": t, "action": "save", "status": "open", "note": "メモ"})
    assert c.execute("SELECT status, note FROM issue").fetchone()[:] == ("done", "メモ")
    # what reached the creators
    html = client.get("/admin/thanks?author=制作チーム").get_data(as_text=True)
    assert "図がわかりやすい" in html and "1項目" not in html and "2項目を反映" in html


def test_issue_only_from_one_video(conn, settings, tmp_path):
    ingest_path(conn, settings, write_bundle(tmp_path / "a"))
    ingest_path(conn, settings, write_bundle(tmp_path / "b", video_id="demo-02", build_id="20261206T080000-demo-02",
                                             manifest=make_manifest("demo-02"), series=False))
    for vid in ("demo-01", "demo-02"):
        conn.execute("INSERT INTO feedback (video_id, build_id, source, kind, learner_id, learner_name, created_at, body)"
                     " SELECT id, build_id, 'scene', 'wrong', 'A1', 'x', 'now', 'b' FROM video WHERE id = ?", (vid,))
    ids = [r[0] for r in conn.execute("SELECT id FROM feedback")]
    try:
        fb.create_issue(conn, "demo-01", ids, "佐藤")
    except fb.FeedbackError as exc:
        assert str(exc) == "mixed_videos"
    else:
        raise AssertionError("mixed videos accepted")


def test_popular_needs_several_learners_and_recommendations_show(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    c = connect(settings.database_path)
    now = "2099-01-01T00:00:00+00:00"
    build = c.execute("SELECT build_id FROM video").fetchone()[0]
    for n in range(2):
        c.execute("INSERT INTO learner (id, created_at, last_seen_at) VALUES (?, 'x', 'x')", (f"L{n}",))
        c.execute("INSERT INTO progress (learner_id, video_id, build_id, started_at, updated_at) VALUES (?, 'demo-01', ?, ?, ?)",
                  (f"L{n}", build, now, now))
    assert fb.popular(c, {"demo-01"}) == []
    c.execute("INSERT INTO learner (id, created_at, last_seen_at) VALUES ('L9', 'x', 'x')")
    c.execute("INSERT INTO progress (learner_id, video_id, build_id, started_at, updated_at) VALUES ('L9', 'demo-01', ?, ?, ?)",
              (build, now, now))
    assert fb.popular(c, {"demo-01"}) == [("series", "demo")]
    assert "最近よく見られている" in client.get("/").get_data(as_text=True)
    admin_login(client)
    t = csrf(client, "/admin/reco")
    client.post("/admin/reco", data={"csrf_token": t, "target": "series:demo", "audience_ja": "新入社員・着任1か月以内に",
                                     "reason_ja": "最初に見てください", "until": ""})
    html = client.get("/").get_data(as_text=True)
    assert "まず見てほしい" in html and "最初に見てください" in html
    client.post("/admin/reco", data={"csrf_token": t, "target": "series:demo", "until": "2000-01-01", "id": "1"})
    assert "まず見てほしい" not in client.get("/").get_data(as_text=True)
    client.post("/admin/reco", data={"csrf_token": t, "target": "series:demo", "until": ""})
    assert c.execute("SELECT count(*) FROM recommendation").fetchone()[0] == 1


def test_admin_voice_pages_render(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    admin_login(client)
    for path in ("/admin/voices", "/admin/voices?status=all&kind=good", "/admin/issues", "/admin/thanks",
                 "/admin/thanks?series=demo", "/admin/reco"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert re.search(r"学習者の声", r.get_data(as_text=True))
