import re

from app.ingest import ingest_path
from tests.conftest import write_bundle


def csrf(client, path="/"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def setup_video(app, settings, tmp_path, publish=True):
    from app.db import connect

    c = connect(settings.database_path)
    ingest_path(c, settings, write_bundle(tmp_path / "b"))
    if publish:
        c.execute("UPDATE video SET is_published = 1")
        c.execute("UPDATE series SET is_published = 1")
    c.close()


def sign_in(client, lid="A1"):
    token = csrf(client)
    r = client.post("/learner", data={"learner_id": lid, "display_name": "山田 太郎", "csrf_token": token,
                                       "next": "/"})
    assert r.status_code == 302
    return token


def test_draft_is_hidden(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path, publish=False)
    assert client.get("/watch/demo-01").status_code == 404
    assert client.get("/").status_code == 200


def test_watch_and_progress_flow(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    html = client.get("/watch/demo-01").get_data(as_text=True)
    cfg = re.search(r'id="player-config">(.*?)</script>', html).group(1)
    import json
    cfg = json.loads(cfg)
    body = {"gen": cfg["gen"], "resetGen": cfg["resetGen"], "buildId": cfg["buildId"], "position": 11, "ranges": [[0, 11.5]], "ts": 5}
    r = client.post(cfg["saveUrl"], json=body, headers={"X-CSRF-Token": token})
    assert r.status_code == 200 and r.json["completed"] is True
    # missing CSRF token
    assert client.post(cfg["saveUrl"], json=body).status_code == 400
    # switching the learner id makes the old tab stale
    sign_in(client, "B2")
    r = client.post(cfg["saveUrl"], json=body, headers={"X-CSRF-Token": token})
    assert r.status_code == 409
    assert "demo-01" not in client.get("/my?tab=done").get_data(as_text=True)


def test_media_requires_current_version(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    html = client.get("/watch/demo-01").get_data(as_text=True)
    src = re.search(r'<source src="([^"]+)"', html).group(1)
    r = client.get(src, headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and len(r.data) == 10
    assert client.get(src.replace("-r1/", "-r0/")).status_code == 404


def test_search_finds_transcript(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    html = client.get("/search?q=生産性").get_data(as_text=True)
    assert "<mark>生産性</mark>" in html and "t=4.5" in html
    assert "<mark>" not in client.get("/search?q=%25").get_data(as_text=True)


def test_search_suggest_while_typing(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    r = client.get("/search/suggest?q=生産性")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "<html" not in html
    assert "<mark>生産性</mark>" in html and 'role="option"' in html and "/search?q=" in html
    assert client.get("/search/suggest?q=").get_data(as_text=True).strip() == ""
    none = client.get("/search/suggest?q=<script>zz").get_data(as_text=True)
    assert "<script>" not in none and "sg-none" in none
    # the page loads the script that asks for it
    assert "js/search.js" in client.get("/").get_data(as_text=True)
    # every page can play or pause a video by clicking its picture
    assert "js/video-click.js" in client.get("/").get_data(as_text=True)


def test_admin_requires_password_and_safe_channel(client, settings):
    assert client.get("/admin/").status_code == 302
    # allowed network but plain HTTP from another host -> blocked
    r = client.get("/admin/login", environ_base={"REMOTE_ADDR": "10.1.2.3"})
    assert r.status_code == 403
    r = client.get("/admin/login", environ_base={"REMOTE_ADDR": "10.1.2.3"}, base_url="https://localhost")
    assert r.status_code == 200
    r = client.get("/admin/login", environ_base={"REMOTE_ADDR": "192.168.1.5"}, base_url="https://localhost")
    assert r.status_code == 403
    token = csrf(client, "/admin/login")
    r = client.post("/admin/login", data={"password": "wrong", "editor": "x", "csrf_token": token})
    assert "パスワードが違います" in r.get_data(as_text=True)
    r = client.post("/admin/login", data={"password": "admin-pass", "editor": "佐藤", "csrf_token": token})
    assert r.status_code == 302
    assert client.get("/admin/").status_code == 200


def test_admin_edit_locks_field(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path, publish=False)
    token = csrf(client, "/admin/login")
    client.post("/admin/login", data={"password": "admin-pass", "editor": "佐藤", "csrf_token": token})
    token = csrf(client, "/admin/videos/demo-01")
    form = {"csrf_token": token, "title_ja": "デモ講座 第1回", "subtitle_ja": "はじめの一歩", "summary_ja": "手で直した概要",
            "audience_ja": "全社員", "notices_ja": "数値は例です", "subtitle_kind": "speech", "series_id": "demo",
            "episode_no": "1", "editor": "佐藤"}
    assert client.post("/admin/videos/demo-01", data=form).status_code == 302
    from app.db import connect

    row = connect(settings.database_path).execute("SELECT summary_ja, locked_fields, updated_by FROM video").fetchone()
    assert row["summary_ja"] == "手で直した概要" and row["locked_fields"] == '["summary_ja"]' and row["updated_by"] == "佐藤"
    # preview of a draft works for admins only
    assert client.get("/watch/demo-01?preview=1").status_code == 200


def test_material_signed_url_without_scripts(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = csrf(client, "/admin/login")
    client.post("/admin/login", data={"password": "admin-pass", "editor": "佐藤", "csrf_token": token})
    import io

    token = csrf(client, "/admin/videos/demo-01")
    r = client.post("/admin/materials", data={"csrf_token": token, "owner_type": "video", "owner_id": "demo-01",
                                              "title_ja": "練習問題", "file_ja": (io.BytesIO(b"<h1>hi</h1>"), "q.html")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    html = client.get("/watch/demo-01").get_data(as_text=True)
    url = re.search(r'data-material="([^"]+)"', html).group(1).replace("&amp;", "&")
    r = client.get(url)
    assert r.status_code == 200 and "sandbox" in r.headers["Content-Security-Policy"]
    assert "allow-scripts" not in r.headers["Content-Security-Policy"]
    assert client.get(url.replace("sig=", "sig=0")).status_code == 404


def player_cfg(client, path="/watch/demo-01"):
    import json

    html = client.get(path).get_data(as_text=True)
    return json.loads(re.search(r'id="player-config">(.*?)</script>', html).group(1))


def body_for(cfg, ts=5):
    return {"gen": cfg["gen"], "resetGen": cfg["resetGen"], "buildId": cfg["buildId"], "position": 11,
            "ranges": [[0, 11.5]], "ts": ts}


def test_reset_is_not_revived_by_open_tab(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    assert client.post(cfg["saveUrl"], json=body_for(cfg), headers={"X-CSRF-Token": token}).status_code == 200
    assert client.post("/my/reset", data={"csrf_token": token}).status_code == 302
    r = client.post(cfg["saveUrl"], json=body_for(cfg, 9), headers={"X-CSRF-Token": token})
    assert r.status_code == 409 and r.json["error"] == "stale_reset"
    assert "demo-01" not in client.get("/my?tab=done").get_data(as_text=True)


def test_unpublished_series_hides_media_progress_and_materials(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    token = sign_in(client)
    cfg = player_cfg(client)
    html = client.get("/watch/demo-01").get_data(as_text=True)
    src = re.search(r'<source src="([^"]+)"', html).group(1)
    from app.db import connect

    c = connect(settings.database_path)
    c.execute("UPDATE series SET is_published = 0")
    c.close()
    assert client.get(src).status_code == 404
    r = client.post(cfg["saveUrl"], json=body_for(cfg), headers={"X-CSRF-Token": token})
    assert r.status_code == 404


def test_old_version_stays_streamable_after_new_build(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    html = client.get("/watch/demo-01").get_data(as_text=True)
    src = re.search(r'<source src="([^"]+)"', html).group(1)
    from app.db import connect

    c = connect(settings.database_path)
    [r] = ingest_path(c, settings, write_bundle(tmp_path / "b2", build_id="20261207T080000-demo-01", rev=2,
                                                duration=12.5))
    c.close()
    assert r.status == "ok", r.message
    assert client.get(src, headers={"Range": "bytes=0-9"}).status_code == 206
    assert client.get(src.replace("-r1/", "-r9/")).status_code == 404


def test_import_rejects_bad_material_lang(settings, conn):
    import pytest

    from app.transfer import FORMAT, VERSION, import_data

    data = {"format": FORMAT, "version": VERSION, "series": [], "videos": [],
            "materials": [{"owner_type": "video", "owner_id": "x", "title_ja": "t",
                           "files": [{"lang": "../../etc", "html": "<p>x</p>"}]}]}
    with pytest.raises(ValueError):
        import_data(conn, settings, data)


def test_signed_out_admin_session_is_not_extended(client, settings):
    token = csrf(client, "/admin/login")
    client.post("/admin/login", data={"password": "admin-pass", "editor": "佐藤", "csrf_token": token})
    from app.db import connect

    c = connect(settings.database_path)
    c.execute("UPDATE web_session SET admin_until = 0")  # a sign-out from another tab
    assert client.get("/admin/").status_code == 302
    assert c.execute("SELECT max(admin_until) FROM web_session").fetchone()[0] == 0
    c.close()


def test_progress_refused_when_session_switched_meanwhile(conn, settings, tmp_path):
    import pytest

    from app.progress import ProgressError, save_progress

    ingest_path(conn, settings, write_bundle(tmp_path / "b"))
    conn.execute("UPDATE video SET is_published = 1")
    conn.execute("UPDATE series SET is_published = 1")
    conn.execute("INSERT INTO learner (id, created_at, last_seen_at) VALUES ('A1', 'x', 'x')")
    conn.execute("INSERT INTO web_session (id, learner_id, gen, created_at, seen_at) VALUES ('s', 'B2', 'g2', 'x', 'x')")
    with pytest.raises(ProgressError, match="stale_session"):
        save_progress(conn, "A1", "demo-01", build_id=conn.execute("SELECT build_id FROM video").fetchone()[0],
                      position=1, ranges=[[0, 1]], client_ts_ms=1, reset_gen=0, session=("s", "g1"))


def test_learner_name_is_required(client, app, settings):
    token = csrf(client)
    r = client.post("/learner", data={"learner_id": "A1", "display_name": " ", "csrf_token": token})
    assert r.status_code == 200 and "氏名を入力してください" in r.get_data(as_text=True)
    sign_in(client)
    assert "山田 太郎" in client.get("/").get_data(as_text=True)


def test_session_without_name_is_asked_for_it(client, app, settings):
    sign_in(client)
    from app.db import connect

    c = connect(settings.database_path)
    c.execute("UPDATE web_session SET learner_name = ''")
    c.close()
    r = client.get("/my")
    assert r.status_code == 302 and "/learner" in r.headers["Location"]


def test_welcome_page_and_first_steps(client, app, settings, tmp_path):
    from app.db import connect

    setup_video(app, settings, tmp_path)
    # no intro chosen: the page still works, without a player
    html = client.get("/welcome").get_data(as_text=True)
    assert "学びも、速くなる時代へ" in html and "<video" not in html
    # visitors without an ID see the welcome strip until they close it
    home = client.get("/").get_data(as_text=True)
    assert "onb-banner" in home and "はじめの一歩" not in home
    token = csrf(client)
    r = client.post("/onboarding/hide", data={"which": "welcome", "csrf_token": token})
    assert r.status_code == 302 and "onb-banner" not in client.get("/").get_data(as_text=True)

    c = connect(settings.database_path)
    c.execute("INSERT INTO site_setting (key, value, updated_by, updated_at) VALUES ('intro_video', 'demo-01', 't', 'x')")
    c.close()
    html = client.get("/welcome").get_data(as_text=True)
    assert "<video" in html and "/media/demo-01/" in html and "lp-guide" not in html
    c = connect(settings.database_path)
    c.execute("INSERT INTO site_setting (key, value, updated_by, updated_at) VALUES ('guide_video', 'demo-01', 't', 'x')")
    c.close()
    assert "lp-guide" in client.get("/welcome").get_data(as_text=True)
    sign_in(client)
    home = client.get("/").get_data(as_text=True)
    assert "はじめの一歩" in home and "1/4" in home and "/watch/demo-01" in home
    # the learner can close the list; it does not come back in this browser
    client.post("/onboarding/hide", data={"which": "onb", "csrf_token": csrf(client)})
    assert "はじめの一歩" not in client.get("/").get_data(as_text=True)
    # anything else is ignored
    r = client.post("/onboarding/hide", data={"which": "lang", "csrf_token": csrf(client)})
    assert r.status_code == 302 and "lang=hide" not in r.headers.get("Set-Cookie", "")


def test_account_menu(client, app, settings, tmp_path):
    setup_video(app, settings, tmp_path)
    # without an ID the chip still leads to the form
    html = client.get("/").get_data(as_text=True)
    assert 'id="acct"' not in html and "learner-chip is-anon" in html
    token = sign_in(client)
    html = client.get("/").get_data(as_text=True)
    assert 'id="acct"' in html and "学習者ID A1" in html and "名前・IDを変更" in html and "acct-next" not in html
    # a video started and not finished is offered to continue
    cfg = player_cfg(client)
    body = {**body_for(cfg), "position": 4, "ranges": [[0, 4]]}
    assert client.post(cfg["saveUrl"], json=body, headers={"X-CSRF-Token": token}).status_code == 200
    html = client.get("/").get_data(as_text=True)
    assert "acct-next" in html and "/watch/demo-01?t=4" in html and "続きから（00:04〜）" in html
    assert re.search(r"<b>1</b>視聴中", html)
    # once finished it counts as done and is no longer offered
    assert client.post(cfg["saveUrl"], json={**body_for(cfg), "ts": 9}, headers={"X-CSRF-Token": token}).status_code == 200
    html = client.get("/").get_data(as_text=True)
    assert "acct-next" not in html and re.search(r"<b>1</b>完了した動画", html)
    # the menu can clear the ID
    assert client.post("/learner/clear", data={"csrf_token": csrf(client)}).status_code == 302
    assert 'id="acct"' not in client.get("/").get_data(as_text=True)


def test_admin_plain_http_only_when_allowed(app, client, settings):
    # off by default: plain HTTP from an allowed network is refused (see the test above)
    assert client.get("/admin/login", environ_base={"REMOTE_ADDR": "10.1.2.3"}).status_code == 403
    settings.admin_plain_http = True
    assert client.get("/admin/login", environ_base={"REMOTE_ADDR": "10.1.2.3"}).status_code == 200
    # the network list still applies
    assert client.get("/admin/login", environ_base={"REMOTE_ADDR": "192.168.1.5"}).status_code == 403


def test_default_logo_is_shipped(client):
    html = client.get("/").get_data(as_text=True)
    assert '<link rel="icon" href="/static/img/logo.svg">' in html
    assert 'class="brand-icon" src="/static/img/logo.svg"' in html
    assert client.get("/static/img/logo.svg").status_code == 200
