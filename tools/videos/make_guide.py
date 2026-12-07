"""How-to video for learners: records the screens of the site, adds highlights and narration.

Two sources for what the screens show:

    # fictional sample videos made on the fly (what the published repository uses; no real content)
    uv run --with playwright --with imageio-ffmpeg python tools/videos/make_guide.py --demo

    # the real videos of a running service, read from a copy of its data folder (the original is not changed)
    uv run --with playwright --with imageio-ffmpeg python tools/videos/make_guide.py --live --data /path/to/data

Either way the tool starts its own server on a throwaway data folder at a free local port, so it never
touches the running service. The learner shown is fictional. --live picks a series with two or more
episodes, a single video and a search word by itself; pass --picks picks.json to choose them
(keys: series, first, watch, single, seek, search, feedback; see README.md).

Needs the AivisSpeech engine for the narration (--tts). Writes build/videos/guide/: video.mp4, poster.jpg,
manifest.json, meta.json and bundle/, ready for `python -m app ingest build/videos/guide/bundle`.
"""
from __future__ import annotations

import argparse
import array
import base64
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

OUT = c.BUILD / "guide"
VW, VH = 1440, 810                 # browser viewport; screenshots are scaled to 1920x1080
SCALE = c.W / VW
LEARNER = ("A10001", "山田 花子")   # fictional learner for the recording
VIDEO_ID = "guide-howto"

# (subtitle, options) - shot: screen to show, hl: selectors to highlight, say: narration if it differs
SCENES = [
    {"id": "g1", "chapter": "はじめに", "kind": "title",
     "body": """<div class="title-wrap"><div class="kicker">利用者向けガイド</div>
        <h1>使い方ガイド</h1><p class="lead">学習者IDの設定から、感想の送り方まで</p></div>""",
     "segments": [
         ("この動画では、学習サービスの使い方を、実際の画面で紹介します。", {}),
         ("学習者IDの設定から、動画の見方、検索、感想の送り方まで、ひととおり見ていきましょう。", {}),
     ]},
    {"id": "g2", "chapter": "学習者IDを設定する", "segments": [
        ("はじめに、画面右上の「学習者IDを設定」を押します。", {"shot": "home_anon", "hl": [".learner-chip"]}),
        ("学習者IDと名前を入れて、保存します。", {"shot": "learner", "hl": ["main form"]}),
        ("IDを設定すると、どこまで見たかが記録され、次からは続きの場面から再生できます。",
         {"shot": "home", "hl": [".learner-chip"]}),
    ]},
    {"id": "g3", "chapter": "学習一覧", "segments": [
        ("トップの学習一覧には、はじめの一歩のリストが出ます。終わったものから、チェックが付いていきます。",
         {"shot": "home", "hl": [".onb"]}),
        ("その下には、学習担当のおすすめと、すべての動画が並びます。", {"shot": "home", "hl": ["#picks-h", ".w-picks"]}),
        ("シリーズと単発で、絞り込むこともできます。", {"shot": "home_all", "hl": [".w-head .chips"]}),
    ]},
    {"id": "g4", "chapter": "シリーズ", "segments": [
        ("シリーズを開くと、各回の内容と長さ、進み具合が、ひと目で分かります。", {"shot": "series", "hl": [".w-eps"]}),
        ("見終わった回には印が付き、途中の回は、続きから再生できます。",
         {"shot": "series", "hl": [".w-eps li:nth-child(1) .w-ep", ".w-eps li:nth-child(2) .w-ep"]}),
    ]},
    {"id": "g5", "chapter": "動画を見る", "segments": [
        ("動画のページでは、上に動画、その下に、チャプターや文字起こしのタブが並びます。", {"shot": "watch", "hl": [".w-stage", ".tabs"]}),
        ("チャプターを押すと、その場面から再生できます。", {"shot": "chapters", "hl": ["#panel-chapters"]}),
        ("字幕の切り替えや再生速度の変更は、動画の下のボタンで行います。", {"shot": "watch", "hl": [".w-bar"]}),
        ("キーボードでも操作できます。スペースで再生と一時停止、ZとXで10秒戻る・進む、SとDで速度を変えられます。",
         {"shot": "keys", "hl": [".w-keys-pop"],
          "say": "キーボードでも操作できます。スペースで、再生と一時停止、ゼットとエックスで、10秒戻る・進む、エスとディーで、速度を変えられます。"}),
        ("文字起こしのタブでは、話している内容を文章で読めます。行を押すと、その場面へ移動します。",
         {"shot": "transcript", "hl": ["#panel-transcript"]}),
    ]},
    {"id": "g6", "chapter": "検索する", "segments": [
        ("探したい言葉を検索ボックスに入れると、入力している間に、候補が表示されます。", {"shot": "search", "hl": ["#site-q", "#site-q-pop"]}),
        ("タイトルだけでなく、動画の中で話している言葉からも探せるので、その場面へ直接移動できます。",
         {"shot": "search", "hl": ["#sg-1 .sg-hit"]}),
    ]},
    {"id": "g7", "chapter": "感想を送る", "segments": [
        ("見ている途中で、分かりにくい場面や、よかった場面があれば、「この場面について伝える」を押します。",
         {"shot": "watch", "hl": ["#fb-open"]}),
        ("よかった、こうだと助かる、間違いかも、から選んで、ひとこと書いて送ります。場面と字幕は、自動で添付されます。",
         {"shot": "fb", "hl": ["#fb-panel"]}),
        ("見終わったときにも、感想を送れます。届いた声は、作成者にも伝わり、動画の改善に使われます。",
         {"shot": "done", "hl": ["#done-card"]}),
    ]},
    {"id": "g8", "chapter": "自分の学習", "segments": [
        ("「自分の学習」では、見ている途中の動画と、見終わった動画を確かめられます。",
         {"shot": "my", "hl": [".nav a:nth-child(2)", ".chips", ".w-continue"]}),
    ]},
    {"id": "g9", "chapter": "おわりに", "kind": "title",
     "body": """<div class="title-wrap"><h1 class="closing">使い方は、<span class="hl">これだけ</span>です。</h1>
        <p class="lead">分からないときは、画面下の「はじめての方へ」もどうぞ。</p></div>""",
     "segments": [
         ("使い方は、これだけです。分からないときは、画面の下にある「はじめての方へ」も見てください。", {}),
         ("それでは、学習を始めましょう。", {}),
     ]},
]

OVERLAY = """<!doctype html><html><head><meta charset="utf-8"><style>
html, body { margin: 0; width: 1920px; height: 1080px; overflow: hidden; background: #000; }
img { position: absolute; inset: 0; width: 1920px; height: 1080px; }
svg { position: absolute; inset: 0; }
</style></head><body><img src="{src}"><svg width="1920" height="1080" viewBox="0 0 1920 1080">
<defs><mask id="m"><rect width="1920" height="1080" fill="#fff"/>{holes}</mask></defs>
<rect width="1920" height="1080" fill="rgba(15,23,42,.42)" mask="url(#m)"/>{rings}</svg></body></html>"""

FEEDBACK = "この場面の前に、具体的な例があると分かりやすいです。"
# words too common to make a good search example
STOP = set("今回 動画 場合 最初 必要 確認 説明 内容 方法 自分 部分 使用 利用 以下 以上 一つ 二つ 三つ 次回 前回 全体 本日 皆さん".split())


# ---- data ------------------------------------------------------------------------------------------
def copy_live(src: Path, data: Path, db_path: Path | None, media: Path | None) -> None:
    """A copy of the database (consistent even while the service runs) and links to the media; nothing is written to src."""
    db_path = db_path or src / "app.db"
    media = media or src / "media"
    if not db_path.is_file() or not media.is_dir():
        raise SystemExit(f"expected {db_path} and {media}; pass --db / --media if they live elsewhere")
    # read only. With the service stopped (no -wal file) the file cannot change, so `immutable` keeps SQLite
    # from creating any side file next to it; while the service runs, its -wal/-shm files are already there.
    live = Path(str(db_path) + "-wal").exists()
    s = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro" + ("" if live else "&immutable=1"), uri=True)
    d = sqlite3.connect(data / "app.db")
    s.backup(d)
    d.close(); s.close()
    (data / "media").symlink_to(media.resolve(), target_is_directory=True)
    if (src / "branding").is_dir():   # the service's own icon
        (data / "branding").symlink_to((src / "branding").resolve(), target_is_directory=True)


def fill_picks(data: Path, given: dict) -> dict:
    """The given picks, with what is missing chosen from the published videos: a series with two or more
    episodes, a single video, a position in the watched episode and a search word. Checks the result."""
    db = sqlite3.connect(data / "app.db")
    db.row_factory = sqlite3.Row
    try:
        skip = {r[0] for r in db.execute("SELECT value FROM site_setting WHERE key IN ('intro_video', 'guide_video')") if r[0]}
        allv = {r["id"]: r for r in db.execute("SELECT * FROM video")}
        vids = [r for r in db.execute(
            "SELECT v.* FROM video v LEFT JOIN series s ON s.id = v.series_id WHERE v.is_published = 1 "
            "AND (v.series_id IS NULL OR s.is_published = 1) ORDER BY v.series_id, v.episode_no, v.sort_order")
            if r["id"] not in skip]
        picks = dict(given)
        eps: dict[str, list] = {}
        for v in vids:
            if v["series_id"]:
                eps.setdefault(v["series_id"], []).append(v)
        if "series" not in picks:
            picks["series"] = max((s for s in eps if len(eps[s]) >= 2), key=lambda s: len(eps[s]), default=None)
        mine = [v["id"] for v in eps.get(picks["series"] or "", [])]
        for key, i in (("first", 0), ("watch", 1)):
            if key not in picks and len(mine) > i:
                picks[key] = mine[i]
        missing = [k for k in ("series", "first", "watch") if not picks.get(k)]
        if missing:
            raise SystemExit(f"no published series with two or more episodes; give {', '.join(missing)} with --picks")
        if "single" not in picks:
            single = next((v for v in vids if not v["series_id"]), None) or \
                next((v for v in vids if v["id"] not in (picks["first"], picks["watch"])), None)
            picks["single"] = single["id"] if single else picks["first"]
        for k in ("first", "watch", "single"):
            if picks[k] not in allv:
                raise SystemExit(f"picks: video {picks[k]!r} ({k}) is not in the database")
        if not db.execute("SELECT 1 FROM series WHERE id = ?", (picks["series"],)).fetchone():
            raise SystemExit(f"picks: series {picks['series']!r} is not in the database")
        dur = allv[picks["watch"]]["duration"]
        # a moment inside the watched video, away from both ends
        picks["seek"] = round(min(max(float(picks.get("seek", dur * 0.4)), 1.0), max(dur - 3, 1.0)), 1)
        if not picks.get("search"):
            # a word spoken in the watched episode that also appears in other videos
            text = {v["id"]: " ".join(r[0] for r in db.execute("SELECT text FROM cue WHERE video_id = ? AND lang = 'ja'", (v["id"],)))
                    + " " + v["title_ja"] for v in vids}
            words = Counter(re.findall(r"[ァ-ヴー]{3,8}|[一-龥]{2,4}", text.get(picks["watch"], "")))
            picks["search"] = max((w for w in words if w not in STOP),
                                  key=lambda w: (sum(w in t for t in text.values()) >= 2, words[w], len(w)), default="")
        picks.setdefault("feedback", FEEDBACK)
        return picks
    finally:
        db.close()


def seed(data: Path, picks: dict) -> None:
    """Progress for the fictional learner: the first episode finished, the next one partly watched, a single started."""
    db = sqlite3.connect(data / "app.db")
    lid, name = LEARNER
    now = datetime.now(timezone.utc)
    for table in ("progress", "feedback", "reaction"):
        db.execute(f"DELETE FROM {table} WHERE learner_id = ?", (lid,))
    db.execute("DELETE FROM learner WHERE id = ?", (lid,))
    vids = {r[0]: r for r in db.execute("SELECT id, duration, build_id FROM video")}
    rows = [(picks["first"], vids[picks["first"]][1], True, now - timedelta(days=2)),
            (picks["watch"], float(picks["seek"]), False, now - timedelta(hours=3))]
    if picks["single"] not in (picks["first"], picks["watch"]):
        rows.append((picks["single"], vids[picks["single"]][1] * 0.4, False, now - timedelta(days=1)))
    db.execute("INSERT INTO learner (id, display_name, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
               (lid, name, (now - timedelta(days=3)).isoformat(), now.isoformat()))
    for vid, pos, done, at in rows:
        build = vids[vid][2]
        db.execute("INSERT INTO progress (learner_id, video_id, build_id, position, played, played_seconds, completed_at, "
                   "completed_build_id, started_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (lid, vid, build, 0 if done else pos, json.dumps([[0, round(pos, 2)]]), pos,
                    at.isoformat() if done else None, build if done else None, at.isoformat(), at.isoformat()))
    db.commit()
    db.close()


# ---- screens ---------------------------------------------------------------------------------------
def rects(pg, sels):
    out = {}
    for s in sels:
        el = pg.query_selector(s)
        b = el.bounding_box() if el else None
        if not b:
            print(f"  warning: nothing to highlight for {s!r} on {pg.url}", flush=True)
            continue
        # keep the highlight inside the visible screen
        x, y = max(b["x"], 4), max(b["y"], 4)
        w, h = min(b["x"] + b["width"], VW - 4) - x, min(b["y"] + b["height"], VH - 4) - y
        if w > 0 and h > 0:
            out[s] = [round(v * SCALE) for v in (x, y, w, h)]
    return out


def capture(base: str, picks: dict, frames: Path, captions: bool) -> dict:
    """Screens used by the script: name -> (png path, {selector: box}) with boxes measured on that page."""
    from playwright.sync_api import sync_playwright

    shots, wanted = {}, {}
    for sc in SCENES:
        for _, o in sc["segments"]:
            if o.get("shot"):
                wanted.setdefault(o["shot"], []).extend(o.get("hl", []))
    with sync_playwright() as p:
        b = c.launch(p)
        ctx = b.new_context(viewport={"width": VW, "height": VH}, device_scale_factor=SCALE, locale="ja-JP")
        pg = ctx.new_page()

        def snap(name, prep=None):
            pg.evaluate("document.fonts.ready")
            pg.wait_for_timeout(400)
            if prep:
                prep()
            pg.mouse.move(VW - 2, VH - 2)
            path = frames / f"{name}.png"
            pg.screenshot(path=str(path))
            shots[name] = (path, rects(pg, wanted.get(name, [])))

        def open_watch():
            pg.goto(f"{base}/watch/{picks['watch']}")
            if pg.query_selector("#resume-no") and pg.is_visible("#resume-no"):
                pg.click("#resume-no")
            pg.wait_for_function("document.getElementById('player').readyState >= 1", timeout=15000)

        def seek(t):
            pg.evaluate(f"""() => new Promise(r => {{ const v = document.getElementById('player'); v.pause();
                v.addEventListener('seeked', () => setTimeout(r, 300), {{once: true}}); setTimeout(r, 5000);
                v.currentTime = {t}; }})""")
            # wait until the frame is there, or the browser's loading spinner ends up in the still
            pg.wait_for_function("document.getElementById('player').readyState >= 3", timeout=15000)
            pg.wait_for_timeout(500)
            if not captions:
                # videos usually carry their subtitles in the picture: keep the browser's caption text out of the stills
                # (the subtitle menu still shows the language that is on)
                pg.add_style_tag(content="video::cue { color: transparent; background: transparent; text-shadow: none; }")

        pg.goto(f"{base}/?design=wide")
        snap("home_anon")
        pg.goto(f"{base}/learner")
        pg.fill("#lid", LEARNER[0]); pg.fill("#dn", LEARNER[1])
        snap("learner")
        pg.click("main form button[type=submit]")
        pg.goto(f"{base}/")
        snap("home")
        pg.evaluate("document.querySelector('#all-h').scrollIntoView({block: 'start'}); scrollBy(0, -80)")
        snap("home_all")
        pg.goto(f"{base}/series/{picks['series']}")
        snap("series")
        open_watch()
        seek(picks["seek"])
        snap("watch")
        snap("chapters", lambda: pg.evaluate("scrollTo(0, document.querySelector('.tabs').getBoundingClientRect().top + scrollY - 140)"))
        pg.evaluate("scrollTo(0, document.querySelector('.w-bar').getBoundingClientRect().top + scrollY - 260)")
        pg.click(".w-keys summary")
        snap("keys")
        pg.keyboard.press("Escape")
        if pg.is_visible(".w-keys-pop"):
            pg.click(".w-keys summary")
        pg.click("button[aria-controls='panel-transcript']")
        snap("transcript", lambda: pg.evaluate("document.querySelector('#panel-transcript').scrollIntoView({block: 'nearest'})"))

        open_watch()
        seek(picks["seek"])
        pg.click("#fb-open")
        pg.click(".fb-kind.is-better")
        pg.click(".fb-tags[data-for='better'] .chip[data-tag='example_wanted']")
        pg.fill("#fb-body", picks["feedback"])
        snap("fb", lambda: (pg.evaluate("document.getElementById('fb-panel').scrollIntoView({block: 'center'})"),
                            pg.wait_for_timeout(200)))

        open_watch()

        def show_done():
            # the card the player shows when a video ends
            pg.evaluate("() => { const v = document.getElementById('player'); v.currentTime = v.duration - 0.2; }")
            pg.wait_for_timeout(300)
            pg.evaluate("document.getElementById('player').dispatchEvent(new Event('ended'))")
            pg.wait_for_timeout(500)
            pg.evaluate("document.getElementById('done-card').scrollIntoView({block: 'center'})")
            pg.wait_for_timeout(200)
        snap("done", show_done)

        pg.goto(f"{base}/")
        pg.click("#site-q")
        pg.keyboard.type(picks["search"], delay=80)
        try:
            pg.wait_for_selector("#site-q-pop:not([hidden]) .sg-item", timeout=5000)
        except Exception:
            print(f"  warning: no suggestions for {picks['search']!r}; choose another word with --search", flush=True)
        snap("search")
        pg.keyboard.press("Escape")
        pg.goto(f"{base}/my")
        snap("my")
        b.close()
    return shots


def merge_boxes(boxes: list, gap: float = 48) -> list:
    """Boxes that touch or nearly touch become one frame: two rings side by side read as a glitch."""
    out = [list(b) for b in boxes if b]
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                (x1, y1, w1, h1), (x2, y2, w2, h2) = out[i], out[j]
                if x1 - gap <= x2 + w2 and x2 - gap <= x1 + w1 and y1 - gap <= y2 + h2 and y2 - gap <= y1 + h1:
                    nx, ny = min(x1, x2), min(y1, y2)
                    out[i] = [nx, ny, max(x1 + w1, x2 + w2) - nx, max(y1 + h1, y2 + h2) - ny]
                    del out[j]
                    changed = True
                    break
            if changed:
                break
    return [tuple(b) for b in out]


def overlay(pg, png: Path, boxes: list, out: Path) -> None:
    boxes = merge_boxes(boxes)
    holes = "".join(f'<rect x="{x - 10}" y="{y - 10}" width="{w + 20}" height="{h + 20}" rx="8" fill="#000"/>' for x, y, w, h in boxes)
    rings = "".join(f'<rect x="{x - 10}" y="{y - 10}" width="{w + 20}" height="{h + 20}" rx="8" fill="none" stroke="#f59e0b" stroke-width="6"/>'
                    for x, y, w, h in boxes)
    src = "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode()
    page = OVERLAY.replace("{src}", src).replace("{holes}", holes).replace("{rings}", rings)
    if not boxes:
        page = page.replace('mask="url(#m)"', 'opacity="0"')
    pg.set_content(page, wait_until="load")
    pg.screenshot(path=str(out))


# ---- video -----------------------------------------------------------------------------------------
def render(shots: dict, tts: str, notice: str, rev: int) -> None:
    frames = OUT / "frames"
    rate, clips, manifest_scenes, stills = None, [], [], []   # stills: (key, scene, start)
    t = 0.0
    for sc in SCENES:
        s_start, segs = t, []
        t += c.LEAD
        for i, (text, o) in enumerate(sc["segments"], 1):
            say = o.get("say") or c.reading(text)
            sr, ch, pcm = c.read_wav(c.tts(tts, say))
            rate = rate or sr
            assert ch == 1 and sr == rate
            dur = len(pcm) / 2 / sr
            key = ("title", sc["id"]) if sc.get("kind") == "title" else ("shot", o["shot"], tuple(o.get("hl", [])))
            if not stills or stills[-1][0] != key:
                stills.append((key, sc, s_start if i == 1 else t))
            clips.append((t, pcm))
            segs.append({"id": f"{sc['id']}-{i}", "startFrame": round((t - s_start) * c.FPS), "durationFrames": round(dur * c.FPS),
                         "audioSeconds": round(dur, 3), "subtitle": text, "narration": say})
            t += dur + c.PAUSE
        t += c.TAIL - c.PAUSE
        manifest_scenes.append({"id": sc["id"], "chapter": sc["chapter"], "title": sc["chapter"],
                                "startFrame": round(s_start * c.FPS), "durationFrames": round((t - s_start) * c.FPS),
                                "segments": segs})
    total = t
    print(f"duration {total:.1f}s, {len(stills)} stills", flush=True)
    buf = array.array("h", bytes(round(total * rate) * 2))
    for start, pcm in clips:
        a = array.array("h", pcm)
        off = round(start * rate)
        buf[off:off + len(a)] = a
    with wave.open(str(OUT / "narration.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(buf.tobytes())

    from playwright.sync_api import sync_playwright
    css = c.font_css()
    files = []
    with sync_playwright() as p:
        b = c.launch(p)
        pg = b.new_page(viewport={"width": c.W, "height": c.H})
        for n, (key, sc, _) in enumerate(stills):
            out = frames / f"still-{n:02d}.png"
            if key[0] == "title":
                pg.set_content(c.title_html(sc["body"], "利用者向けガイド", css), wait_until="load")
                pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(150)
                pg.screenshot(path=str(out))
            else:
                png, boxes = shots[key[1]]
                overlay(pg, png, [boxes[s] for s in key[2] if s in boxes], out)
            files.append(out)
        pg.set_viewport_size({"width": 1280, "height": 720})
        pg.set_content(c.title_html(SCENES[0]["body"], "利用者向けガイド", css).replace("<body", "<body style='zoom:.6667'"), wait_until="load")
        pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(150)
        pg.screenshot(path=str(OUT / "poster.jpg"), type="jpeg", quality=88)
        b.close()

    starts = [s for _, _, s in stills] + [total]
    fades = [0.5 if stills[i + 1][1] is not stills[i][1] else 0.3 for i in range(len(stills) - 1)]
    cmd = [c.ffmpeg(), "-y", "-loglevel", "error"]
    for i, f in enumerate(files):
        before = fades[i - 1] / 2 if i else 0
        after = fades[i] / 2 if i < len(fades) else 0
        d = starts[i + 1] - starts[i] + before + after + 0.2
        cmd += ["-loop", "1", "-framerate", str(c.FPS), "-t", f"{d:.3f}", "-i", str(f)]
    cmd += ["-i", str(OUT / "narration.wav")]
    chain, prev = [], "0:v"
    for i in range(1, len(files)):
        f = fades[i - 1]
        chain.append(f"[{prev}][{i}:v]xfade=transition=fade:duration={f}:offset={max(starts[i] - f / 2, 0.01):.3f}[x{i}]")
        prev = f"x{i}"
    chain.append(f"[{prev}]format=yuv420p,trim=duration={total:.3f}[v]")
    cmd += ["-filter_complex", ";".join(chain), "-map", "[v]", "-map", f"{len(files)}:a",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", str(c.FPS),
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart", "-shortest", str(OUT / "video.mp4")]
    subprocess.run(cmd, check=True)

    manifest = {
        "generatedBy": "tools/videos/make_guide.py",
        "video": {"id": VIDEO_ID, "title": "使い方ガイド", "fps": c.FPS, "width": c.W, "height": c.H,
                  "language": "ja-JP", "durationFrames": round(total * c.FPS), "durationSeconds": round(total, 2)},
        "voice": {"engine": "aivisspeech", "speaker": c.SPEAKER},
        "scenes": manifest_scenes,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = {
        "project": {"id": "guide", "title": "利用者向けガイド"},
        "series": None,
        "title": "使い方ガイド",
        "subtitle": "学習者IDの設定から感想の送り方まで",
        "audience": "このサービスを使うすべての人",
        "summary": "学習者IDの設定、学習一覧とシリーズ、動画の見方（チャプター・字幕・速度・キー操作・文字起こし）、検索、感想の送り方、自分の学習を、実際の画面で紹介します。",
        "authors": [{"name": "学習サービス運営", "role": "制作"}],
        "subtitle_kind": "speech",
        "notices": ["ナレーションは音声合成（AivisSpeech）です。", notice],
        "sources": [],
        "bundle_rev": rev,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="record fictional sample videos made on the fly")
    mode.add_argument("--live", action="store_true", help="record the videos of an existing data folder (copied first)")
    ap.add_argument("--data", type=Path, help="--live: the service's data folder (VLP_DATA_DIR)")
    ap.add_argument("--db", type=Path, help="--live: the database, when it is not DATA/app.db")
    ap.add_argument("--media", type=Path, help="--live: the media folder, when it is not DATA/media")
    ap.add_argument("--picks", type=Path, help="JSON with any of: series, first, watch, single, seek, search, feedback")
    ap.add_argument("--search", help="the word typed into the search box")
    ap.add_argument("--captions", choices=["on", "off"],
                    default="off", help="show the browser's subtitle layer in the stills (default: off)")
    ap.add_argument("--tts", default="http://127.0.0.1:10101", help="AivisSpeech engine")
    ap.add_argument("--rev", type=int, default=int(time.time()),
                    help="bundle_rev; must be higher than the published one (default: the current Unix time)")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway data folder (build/videos/guide/data-*)")
    args = ap.parse_args()
    if args.live and not args.data:
        ap.error("--live needs --data")

    if args.live:
        for src in filter(None, (args.data, args.db, args.media)):
            r = src.resolve()
            if r == c.BUILD.resolve() or c.BUILD.resolve() in r.parents:
                ap.error(f"{src} is inside {c.BUILD}, which this tool cleans; point --data at the service's data folder")
    OUT.mkdir(parents=True, exist_ok=True)
    frames = OUT / "frames"
    shutil.rmtree(frames, ignore_errors=True)
    frames.mkdir()
    # a new folder each run, so nothing given on the command line can be in it
    data = Path(tempfile.mkdtemp(prefix="data-", dir=OUT))
    try:
        if args.demo:
            import demo_content
            print("making the sample videos", flush=True)
            picks = demo_content.build(data, OUT / "samples")
            notice = "画面の教材・学習者名・IDは、説明用の架空のものです。"
        else:
            copy_live(args.data, data, args.db, args.media)
            picks = {}
            notice = "画面の学習者名・IDは、説明用の架空のものです。"
        if args.picks:
            picks.update(json.loads(args.picks.read_text(encoding="utf-8")))
        if args.search:
            picks["search"] = args.search
        picks = fill_picks(data, picks)
        if not picks.get("search"):
            raise SystemExit("no search word found; pass --search")
        print("picks:", json.dumps(picks, ensure_ascii=False), flush=True)
        seed(data, picks)
        with c.server(data) as base:
            shots = capture(base, picks, frames, args.captions == "on")
    finally:
        if not args.keep:
            shutil.rmtree(data, ignore_errors=True)
        else:
            print("kept the data folder:", data)
    render(shots, args.tts, notice, args.rev)

    from app.ingest import make_bundle   # noqa: E402  (the repository root is on sys.path via -m or below)
    shutil.rmtree(OUT / "bundle", ignore_errors=True)
    make_bundle(OUT / "bundle", video=OUT / "video.mp4", poster=OUT / "poster.jpg", manifest_path=OUT / "manifest.json",
                meta=json.loads((OUT / "meta.json").read_text(encoding="utf-8")))
    print("done:", OUT / "video.mp4")
    print("publish with: python -m app ingest", OUT.relative_to(c.REPO) / "bundle")


if __name__ == "__main__":
    sys.path.insert(1, str(c.REPO))
    main()
