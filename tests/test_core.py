import json

import pytest

from app import manifest as mf
from app.mp4probe import check_web_mp4, probe
from app.progress import merge_ranges, normalize_learner_id
from tests.conftest import make_manifest, make_mp4


def test_mp4_probe_reads_duration_codecs_and_faststart(tmp_path):
    p = tmp_path / "a.mp4"
    make_mp4(p, 12.5)
    info = probe(p)
    assert round(info.duration, 2) == 12.5
    assert info.faststart and (info.video.width, info.video.height) == (1280, 720)
    assert check_web_mp4(info) == []
    make_mp4(p, 5, faststart=False, vcodec=b"hvc1")
    problems = check_web_mp4(probe(p))
    assert any("faststart" in x for x in problems) and any("H.264" in x for x in problems)


def test_cues_follow_frame_timing():
    cues = mf.build_cues(make_manifest(), "transcript")
    assert [(c.start, c.end) for c in cues][:2] == [(0.5, 3.5), (4.5, 6.5)]
    vtt = mf.to_vtt(cues)
    assert vtt.startswith("WEBVTT") and "00:00:00.500 --> 00:00:03.500" in vtt
    assert mf.parse_vtt(vtt)[1].text == "生産性の話をします。"


def test_chapters_auto_rules():
    ch = mf.build_chapters(make_manifest())
    assert [(c.start, c.title) for c in ch] == [(0.0, "オープニング"), (4.0, "1 本題"), (9.0, "2 まとめ")]
    m = make_manifest()
    for s in m["scenes"][1:]:
        s["chapter"] = "第1回 同じ値"
    ch = mf.build_chapters(m)
    assert [c.title for c in ch] == ["オープニング", "本題", "まとめ"]


@pytest.mark.parametrize("raw,expected", [(" ａ１２３４５ ", "A12345"), ("a 12", "A12"), ("", None), ("<x>", None),
                                          ("x" * 65, None)])
def test_learner_id_normalization(raw, expected):
    assert normalize_learner_id(raw) == expected


def test_merge_ranges_bridges_small_gaps():
    assert merge_ranges([[5, 10], [0, 3], [10.3, 12], [3.2, 4]]) == [[0.0, 4.0], [5.0, 12.0]]


def test_upgrade_from_first_schema(tmp_path):
    """A database created by 0001 only gets the later migrations on start."""
    from app import db as dbmod

    path = tmp_path / "old.db"
    c = dbmod.connect(path)
    first = dbmod._migrations()[:1]
    orig = dbmod._migrations
    dbmod._migrations = lambda: first
    try:
        dbmod.migrate(c)
    finally:
        dbmod._migrations = orig
    c.execute("INSERT INTO learner (id, created_at, last_seen_at) VALUES ('A1', 'x', 'x')")
    assert "0002_sessions.sql" in dbmod.migrate(c)
    assert c.execute("SELECT reset_gen FROM learner").fetchone()[0] == 0
    c.execute("SELECT id, gen FROM web_session")
