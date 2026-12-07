import json

from app.ingest import ingest_path
from app.progress import save_progress
from tests.conftest import make_manifest, make_mp4, write_bundle, zh_for


def run(conn, settings, folder):
    return ingest_path(conn, settings, folder)


def test_ingest_registers_draft_with_chapters_and_subtitles(conn, settings, tmp_path):
    b = write_bundle(tmp_path / "inbox" / "demo-01")
    [r] = run(conn, settings, tmp_path / "inbox")
    assert r.status == "ok", r.message
    v = conn.execute("SELECT * FROM video").fetchone()
    assert v["is_published"] == 0 and v["series_id"] == "demo" and v["has_transcript"] == 1
    assert [c["title_ja"] for c in conn.execute("SELECT * FROM chapter ORDER BY idx")] == ["オープニング", "本題", "まとめ"]
    vtt = (settings.media_root / v["media_dir"] / "subtitles.ja.vtt").read_text()
    assert "これはデモです。" in vtt
    # same revision again: nothing happens
    [r2] = run(conn, settings, b)
    assert r2.status == "skipped"


def test_hash_mismatch_is_rejected(conn, settings, tmp_path):
    b = write_bundle(tmp_path / "b")
    (b / "poster.jpg").write_bytes(b"changed")
    [r] = run(conn, settings, b)
    assert r.status == "error" and "poster.jpg" in r.message
    assert conn.execute("SELECT COUNT(*) FROM video").fetchone()[0] == 0
    assert not any(p.name.startswith(".staging") for p in (settings.media_root / "videos" / "demo-01").iterdir())


def test_duration_mismatch_between_video_and_manifest(conn, settings, tmp_path):
    b = write_bundle(tmp_path / "b", duration=8.0)
    [r] = run(conn, settings, b)
    assert r.status == "error" and "manifest" in r.message


def test_extra_file_and_schema_errors(conn, settings, tmp_path):
    b = write_bundle(tmp_path / "b")
    (b / "script.md").write_text("secret")
    [r] = run(conn, settings, b)
    assert r.status == "error" and "extra" in r.message
    b2 = write_bundle(tmp_path / "c", unknown_field=1)
    [r] = run(conn, settings, b2)
    assert r.status == "error" and "schema" in r.message


def test_zh_translation_and_machine_flag(conn, settings, tmp_path):
    b = write_bundle(tmp_path / "b", zh=zh_for())
    [r] = run(conn, settings, b)
    assert r.status == "ok", r.message
    v = conn.execute("SELECT * FROM video").fetchone()
    assert v["title_zh"] == "演示课程 第1讲" and v["zh_status"] == "machine"
    t = conn.execute("SELECT * FROM subtitle_track WHERE lang = 'zh-CN'").fetchone()
    assert t["machine_translated"] == 1
    assert conn.execute("SELECT title_zh FROM chapter WHERE key = 'ch1'").fetchone()[0] == "正题"


def test_zh_out_of_date_or_traditional_is_rejected(conn, settings, tmp_path):
    zh = zh_for()
    zh["segments"]["s2-1"]["ja"] = "古い文"
    [r] = run(conn, settings, write_bundle(tmp_path / "a", zh=zh))
    assert r.status == "error" and "transcript" in r.message
    zh = zh_for()
    zh["summary"]["zh"] = "這是演示"
    [r] = run(conn, settings, write_bundle(tmp_path / "b", zh=zh))
    assert r.status == "error" and "Traditional" in r.message


def test_new_build_keeps_publish_state_and_admin_edits_and_resets_position(conn, settings, tmp_path):
    run(conn, settings, write_bundle(tmp_path / "r1"))
    conn.execute("UPDATE video SET is_published = 1, summary_ja = '手入力', locked_fields = '[\"summary_ja\"]'")
    conn.execute("UPDATE series SET is_published = 1")
    conn.execute("INSERT INTO learner (id, display_name, created_at, last_seen_at) VALUES ('A1', '', 'now', 'now')")
    v = conn.execute("SELECT * FROM video").fetchone()
    save_progress(conn, "A1", v["id"], build_id=v["build_id"], position=11, ranges=[[0, 11.5]], client_ts_ms=1,
                  reset_gen=0)
    assert conn.execute("SELECT completed_at FROM progress").fetchone()[0]

    m = make_manifest()
    m["video"]["durationSeconds"] = 14.0
    [r] = run(conn, settings, write_bundle(tmp_path / "r2", build_id="20261207T080000-demo-01", rev=2,
                                          duration=14.0, manifest=m))
    assert r.status == "ok", r.message
    v = conn.execute("SELECT * FROM video").fetchone()
    assert v["is_published"] == 1 and v["summary_ja"] == "手入力" and v["build_id"].startswith("20261207")
    p = conn.execute("SELECT * FROM progress").fetchone()
    assert p["position"] == 0 and p["completed_at"] and p["completed_build_id"] != v["build_id"]
    # old version folder removed
    dirs = [d.name for d in (settings.media_root / "videos" / "demo-01").iterdir()]
    # the replaced version stays for open players and is recorded for later clean-up
    assert sorted(dirs) == ["20261206T080000-demo-01-r1", v["media_dir"].rsplit("/", 1)[-1]]
    assert conn.execute("SELECT rel_path FROM retired_media").fetchone()[0].endswith("-r1")


def test_telop_without_transcript_has_no_subtitles(conn, settings, tmp_path):
    m = make_manifest(transcript=False)
    [r] = run(conn, settings, write_bundle(tmp_path / "b", manifest=m, subtitle_kind="telop"))
    assert r.status == "ok", r.message
    assert conn.execute("SELECT has_transcript FROM video").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM subtitle_track").fetchone()[0] == 0


def test_same_build_id_with_different_video_is_rejected(conn, settings, tmp_path):
    run(conn, settings, write_bundle(tmp_path / "r1"))
    [r] = run(conn, settings, write_bundle(tmp_path / "r2", rev=2, duration=12.3))
    assert r.status == "error" and "build_id" in r.message


def test_retired_versions_are_removed_after_a_day(conn, settings, tmp_path):
    run(conn, settings, write_bundle(tmp_path / "r1"))
    run(conn, settings, write_bundle(tmp_path / "r2", build_id="20261207T080000-demo-01", rev=2))
    old = conn.execute("SELECT rel_path FROM retired_media").fetchone()[0]
    conn.execute("UPDATE retired_media SET retired_at = retired_at - 90000")
    run(conn, settings, write_bundle(tmp_path / "r3", build_id="20261208T080000-demo-01", rev=3))
    assert not (settings.media_root / old).exists()
    assert conn.execute("SELECT count(*) FROM retired_media").fetchone()[0] == 1


def test_authors_are_required_and_stored(conn, settings, tmp_path):
    [r] = run(conn, settings, write_bundle(tmp_path / "a", authors=[]))
    assert r.status == "error" and "authors" in r.message
    [r] = run(conn, settings, write_bundle(tmp_path / "b", authors=[{"name": "山田 太郎", "role": None}]))
    assert r.status == "ok", r.message
    assert json.loads(conn.execute("SELECT authors FROM video").fetchone()[0]) == [{"name": "山田 太郎", "role": None}]


def test_cues_keep_scene_ids(conn, settings, tmp_path):
    run(conn, settings, write_bundle(tmp_path / "b"))
    rows = conn.execute("SELECT scene, segment FROM cue WHERE lang = 'ja' ORDER BY idx").fetchall()
    assert all(seg.startswith(scene + "-") for scene, seg in rows) and ("s2", "s2-2") in [tuple(r) for r in rows]
