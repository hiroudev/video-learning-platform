"""Fictional sample videos for recording the how-to guide without real content.

`build(data)` makes a fresh data folder: slide videos rendered here (no narration, silent audio track,
subtitles in the manifest so search and the transcript work), packed with `app make-bundle`, ingested,
published, and one of them recommended. Every title, name and sentence below is made up.
"""
from __future__ import annotations

import html
import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import common as c

VW, VH = 1280, 720
PROJECT = {"id": "sample", "title": "サンプル教材"}
SERIES = {"id": "sample-basics", "title": "業務システム入門（サンプル）",
          "summary": "架空の申請システムを例に、画面の見方から申請・承認の流れまでを学ぶサンプルのシリーズです。"}
AUTHORS = [{"name": "サンプル制作チーム", "role": "制作"}]
NOTICE = "説明用のサンプル教材です。登場するシステムや手順は架空のものです。"

# kinds: title, bullets (items), flow (items), cards (items: (label, text)), qa (items: (q, a)), check (items)
VIDEOS = [
    {"id": "sample-basics-01", "series": 1, "theme": ("#134e4a", "#ccfbf1"),
     "title": "業務システム入門（サンプル） 第1回", "subtitle": "全体像をつかむ", "audience": "新しく参画した人",
     "summary": "申請システムが何をしているのか、主な画面と役割の分担から全体像をつかみます。",
     "scenes": [
         {"kind": "title", "chapter": "はじめに", "lines": [
             "業務システム入門の第1回では、申請システムの全体像をつかみます。",
             "細かな操作は次の回で扱うので、まずは役割と画面の関係を見ていきましょう。"]},
         {"kind": "bullets", "chapter": "システムの役割", "heading": "申請システムの3つの役割",
          "items": ["申請を受け付ける", "承認の流れを管理する", "記録を残して、あとから確かめられるようにする"],
          "lines": ["申請システムには、大きく三つの役割があります。",
                    "申請を受け付けること、承認の流れを管理すること、そして記録を残すことです。",
                    "記録が残るので、あとから誰がいつ承認したかを確かめられます。"]},
         {"kind": "cards", "chapter": "主な画面", "heading": "よく使う3つの画面",
          "items": [("申請一覧", "自分の申請と状態を確かめる"), ("申請フォーム", "新しい申請を入力する"), ("承認画面", "届いた申請を確認して承認する")],
          "lines": ["よく使う画面は、申請一覧、申請フォーム、承認画面の三つです。",
                    "申請する人は一覧とフォームを、承認する人は承認画面を主に使います。"]},
         {"kind": "check", "chapter": "まとめ", "heading": "第1回のまとめ",
          "items": ["役割は、受付・承認・記録の3つ", "画面は、一覧・フォーム・承認画面", "次回は、申請から承認までの流れ"],
          "lines": ["今回は、申請システムの役割と主な画面を確認しました。", "次回は、申請から承認までの流れを、順に見ていきます。"]},
     ]},
    {"id": "sample-basics-02", "series": 2, "theme": ("#134e4a", "#ccfbf1"), "seek_scene": 2,
     "title": "業務システム入門（サンプル） 第2回", "subtitle": "申請から承認まで", "audience": "新しく参画した人",
     "summary": "申請の入力から、確認、承認、差し戻しへの対応まで、ひとつの申請が進む流れを追います。",
     "scenes": [
         {"kind": "title", "chapter": "はじめに", "lines": [
             "第2回では、ひとつの申請が、入力されてから承認されるまでの流れを追います。",
             "途中で差し戻されたときの対応も、あわせて確認しましょう。"]},
         {"kind": "bullets", "chapter": "入力のポイント", "heading": "申請フォームの入力のポイント",
          "items": ["件名は、あとで探しやすい言葉にする", "金額と日付は、添付資料と合わせる", "補足は、承認する人が読む前提で書く"],
          "lines": ["申請フォームでは、件名を、あとで探しやすい言葉にしておきます。",
                    "金額と日付は、添付する資料と合っているかを確かめます。",
                    "補足欄は、承認する人が読むことを前提に、短く具体的に書きましょう。"]},
         {"kind": "flow", "chapter": "申請の流れ", "heading": "申請が進む流れ",
          "items": ["申請", "上長の確認", "担当部署の承認", "完了"],
          "note": "いまどの段階にあるかは、申請一覧の「状態」の欄で確かめられます。",
          "lines": ["申請を送ると、まず上長が内容を確認します。",
                    "上長の確認が終わると、担当部署が承認し、申請は完了になります。",
                    "いまどの段階にあるかは、申請一覧の状態の欄で確かめられます。",
                    "承認が止まっているときは、状態の欄に表示される担当者に確認しましょう。"]},
         {"kind": "qa", "chapter": "差し戻されたら", "heading": "差し戻されたときは",
          "items": [("どこを直せばよい？", "差し戻しのコメントに、直してほしい点が書かれています"),
                    ("直したあとは？", "同じ申請を修正して、もう一度送ります。新しく作り直す必要はありません")],
          "lines": ["申請が差し戻されたら、まずコメントを読み、直してほしい点を確かめます。",
                    "直したあとは、同じ申請を修正して、もう一度送れば大丈夫です。"]},
         {"kind": "check", "chapter": "まとめ", "heading": "第2回のまとめ",
          "items": ["件名・金額・日付をていねいに", "流れは、申請・確認・承認・完了", "差し戻しは、修正して再送"],
          "lines": ["今回は、申請から承認までの流れと、差し戻しへの対応を確認しました。", "次回は、よくある質問をまとめて紹介します。"]},
     ]},
    {"id": "sample-basics-03", "series": 3, "theme": ("#134e4a", "#ccfbf1"),
     "title": "業務システム入門（サンプル） 第3回", "subtitle": "よくある質問", "audience": "新しく参画した人",
     "summary": "代理申請、承認者の不在、申請の取り消しなど、よく寄せられる質問に答えます。",
     "scenes": [
         {"kind": "title", "chapter": "はじめに", "lines": ["第3回では、申請システムについて、よく寄せられる質問に答えます。"]},
         {"kind": "qa", "chapter": "申請について", "heading": "申請についての質問",
          "items": [("ほかの人の代わりに申請できる？", "代理申請の設定をすると、申請者の名前で申請できます"),
                    ("送った申請を取り消したい", "承認される前なら、申請一覧から取り消せます")],
          "lines": ["ほかの人の代わりに申請したいときは、代理申請の設定を使います。",
                    "送った申請は、承認される前なら、申請一覧から取り消せます。"]},
         {"kind": "qa", "chapter": "承認について", "heading": "承認についての質問",
          "items": [("承認する人が不在のときは？", "あらかじめ代わりの承認者を設定しておけます"),
                    ("承認の期限はある？", "期限はありませんが、締め日の前は早めの承認をお願いしています")],
          "lines": ["承認する人が不在のときに備えて、代わりの承認者を設定しておけます。",
                    "承認に期限はありませんが、締め日の前は、早めの承認をお願いしています。"]},
         {"kind": "check", "chapter": "まとめ", "heading": "シリーズのまとめ",
          "items": ["全体像、流れ、よくある質問を確認した", "分からないときは、詳しい人に聞く", "気づいたことは、感想で送る"],
          "lines": ["このシリーズでは、申請システムの全体像、流れ、よくある質問を確認しました。",
                    "分からないところは、詳しい人に聞いたり、感想で送ったりしてください。"]},
     ]},
    {"id": "sample-expense", "theme": ("#1e3a8a", "#dbeafe"),
     "title": "経費精算のポイント（サンプル）", "subtitle": "締め日と領収書", "audience": "すべての人",
     "summary": "経費精算で迷いやすい、対象になる費用、領収書の扱い、締め日をまとめます。",
     "scenes": [
         {"kind": "title", "chapter": "はじめに", "lines": ["この動画では、経費精算で迷いやすいところを、三つにしぼって紹介します。"]},
         {"kind": "bullets", "chapter": "対象になる費用", "heading": "精算できる費用",
          "items": ["業務のための交通費", "業務で使う消耗品", "事前に承認された出張の費用"],
          "lines": ["精算できるのは、業務のための交通費や、業務で使う消耗品などです。",
                    "出張の費用は、事前に承認されていることが条件です。"]},
         {"kind": "cards", "chapter": "領収書と締め日", "heading": "領収書と締め日",
          "items": [("領収書", "日付・金額・宛名を確かめて、画像で添付する"), ("締め日", "毎月の締め日までに申請する"), ("承認", "上長の確認のあと、担当部署が承認する")],
          "lines": ["領収書は、日付、金額、宛名を確かめてから、画像で添付します。",
                    "申請は、毎月の締め日までに送りましょう。承認の流れは、ほかの申請と同じです。"]},
         {"kind": "check", "chapter": "まとめ", "heading": "まとめ",
          "items": ["対象の費用か確かめる", "領収書は画像で添付", "締め日までに申請"],
          "lines": ["対象の費用か確かめ、領収書を添付して、締め日までに申請する。この三つを押さえておきましょう。"]},
     ]},
    {"id": "sample-security", "theme": ("#3b0764", "#ede9fe"),
     "title": "情報セキュリティの基本（サンプル）", "subtitle": "毎日の業務で気をつけること", "audience": "すべての人",
     "summary": "パスワードの扱いとメールの注意点を、毎日の業務の場面から確認します。",
     "scenes": [
         {"kind": "title", "chapter": "はじめに", "lines": ["この動画では、毎日の業務で気をつけたい情報セキュリティの基本を確認します。"]},
         {"kind": "bullets", "chapter": "パスワード", "heading": "パスワードの扱い",
          "items": ["サービスごとに別のものを使う", "人に教えない、メモを貼らない", "多要素認証があれば有効にする"],
          "lines": ["パスワードは、サービスごとに別のものを使い、人に教えないようにします。",
                    "多要素認証が使えるサービスでは、有効にしておきましょう。"]},
         {"kind": "bullets", "chapter": "メール", "heading": "メールの注意点",
          "items": ["送る前に、宛先と添付をもう一度確かめる", "心当たりのない添付やリンクは開かない", "迷ったら、開く前に相談する"],
          "lines": ["メールを送る前には、宛先と添付をもう一度確かめます。",
                    "心当たりのない添付やリンクは開かず、迷ったら、開く前に相談しましょう。"]},
         {"kind": "check", "chapter": "まとめ", "heading": "まとめ",
          "items": ["パスワードは使い回さない", "送る前に宛先と添付を確認", "迷ったら相談"],
          "lines": ["パスワードを使い回さないこと、送る前に確かめること、迷ったら相談すること。今日から続けていきましょう。"]},
     ]},
]

CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 1280px; height: 720px; overflow: hidden; }
body { word-break: auto-phrase; font-family: "Noto Sans JP Variable", sans-serif; color: #1f2937; background: #f8fafc; }
.top { height: 64px; display: flex; align-items: center; padding: 0 64px; font-size: 18px; font-weight: 600;
  color: #fff; background: var(--c); letter-spacing: .04em; }
.top span { margin-left: auto; font-weight: 500; opacity: .85; }
.body { padding: 48px 64px 0; }
h2 { font-size: 42px; font-weight: 700; margin-bottom: 40px; }
ol.items { list-style: none; display: grid; gap: 20px; counter-reset: n; }
ol.items li { counter-increment: n; display: flex; align-items: center; gap: 22px; font-size: 30px; font-weight: 500;
  background: #fff; border: 2px solid #d5dde7; border-radius: 10px; padding: 22px 28px; }
ol.items li::before { content: counter(n); flex: none; width: 46px; height: 46px; display: grid; place-items: center;
  border-radius: 50%; background: var(--soft); color: var(--c); font-weight: 700; font-size: 24px; }
.check li::before { content: "✓"; }
.flow { display: flex; align-items: center; gap: 18px; margin-top: 70px; }
.flow div { flex: 1; text-align: center; font-size: 28px; font-weight: 700; background: #fff; border: 2px solid #d5dde7;
  border-radius: 10px; padding: 46px 10px; }
.flow div:last-child { background: var(--c); color: #fff; border-color: var(--c); }
.flow i { flex: none; width: 0; height: 0; border-left: 22px solid #94a3b8; border-top: 16px solid transparent; border-bottom: 16px solid transparent; }
.note { margin-top: 56px; font-size: 26px; color: #475569; text-align: center; }
.cards { display: grid; grid-template-columns: repeat(3, 1fr); gap: 24px; }
.cards div { background: #fff; border: 2px solid #d5dde7; border-radius: 10px; padding: 34px 28px; min-height: 230px; }
.cards b { display: block; font-size: 30px; color: var(--c); margin-bottom: 18px; }
.cards p { font-size: 24px; line-height: 1.6; color: #475569; }
.qa { display: grid; gap: 26px; }
.qa div { background: #fff; border: 2px solid #d5dde7; border-radius: 10px; padding: 26px 30px; }
.qa b { display: block; font-size: 30px; margin-bottom: 12px; }
.qa b::before { content: "Q. "; color: var(--c); }
.qa p { font-size: 25px; color: #475569; line-height: 1.6; }
.qa p::before { content: "A. "; font-weight: 700; color: var(--c); }
body.title { background: var(--c); color: #fff; }
.tw { position: absolute; left: 96px; right: 96px; top: 50%; transform: translateY(-50%); }
.tw .k { font-size: 24px; letter-spacing: .14em; color: var(--soft); margin-bottom: 26px; font-weight: 600; }
.tw h1 { font-size: 64px; font-weight: 800; line-height: 1.3; }
.tw p { font-size: 32px; margin-top: 26px; color: var(--soft); font-weight: 500; }
.tw .s { position: absolute; top: -160px; font-size: 18px; letter-spacing: .1em; opacity: .7; }
"""


def esc(s: str) -> str:
    return html.escape(s)


def slide(v: dict, sc: dict, font_css: str) -> str:
    color, soft = v["theme"]
    series = SERIES["title"] if v.get("series") else ""
    if sc["kind"] == "title":
        kicker = f"第{v['series']}回" if v.get("series") else "サンプル教材"
        name = series or v["title"]
        body = (f"<div class='tw'><div class='s'>{esc(PROJECT['title'])}</div><div class='k'>{esc(kicker)}</div>"
                f"<h1>{esc(v['subtitle'] if v.get('series') else name)}</h1>"
                f"<p>{esc(series if v.get('series') else v['subtitle'])}</p></div>")
        cls = "title"
    else:
        k, items = sc["kind"], sc["items"]
        if k in ("bullets", "check"):
            inner = f"<ol class='items {k}'>" + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ol>"
        elif k == "flow":
            inner = "<div class='flow'>" + "<i></i>".join(f"<div>{esc(i)}</div>" for i in items) + "</div>"
            if sc.get("note"):
                inner += f"<p class='note'>{esc(sc['note'])}</p>"
        elif k == "cards":
            inner = "<div class='cards'>" + "".join(f"<div><b>{esc(a)}</b><p>{esc(b)}</p></div>" for a, b in items) + "</div>"
        else:
            inner = "<div class='qa'>" + "".join(f"<div><b>{esc(a)}</b><p>{esc(b)}</p></div>" for a, b in items) + "</div>"
        head = series or v["title"]
        tail = f"第{v['series']}回 {v['subtitle']}" if v.get("series") else sc["chapter"]
        body = f"<div class='top'>{esc(head)}<span>{esc(tail)}</span></div><div class='body'><h2>{esc(sc['heading'])}</h2>{inner}</div>"
        cls = ""
    return (f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><style>{font_css}{CSS}"
            f":root{{--c:{color};--soft:{soft}}}</style></head><body class='{cls}'>{body}</body></html>")


def plan(v: dict):
    """Scene timing from the subtitle lengths (there is no narration): manifest scenes and the total."""
    t, scenes = 0.0, []
    for i, sc in enumerate(v["scenes"], 1):
        start, at, segs = t, 0.8, []
        for j, line in enumerate(sc["lines"], 1):
            d = max(2.6, len(line) * 0.17)
            segs.append({"id": f"s{i}-{j}", "startFrame": round(at * c.FPS), "durationFrames": round(d * c.FPS),
                         "subtitle": line, "narration": line, "transcript": line})
            at += d + 0.5
        dur = round((at + 0.7) * c.FPS) / c.FPS
        scenes.append({"id": f"s{i}", "chapter": sc["chapter"], "title": sc.get("heading") or sc["chapter"],
                       "startFrame": round(start * c.FPS), "durationFrames": round(dur * c.FPS), "segments": segs})
        t += dur
    return scenes, t


def render(v: dict, out: Path, pg, font_css: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    scenes, total = plan(v)
    lst = []
    for i, sc in enumerate(v["scenes"]):
        png = out / f"s{i + 1}.png"
        pg.set_content(slide(v, sc, font_css), wait_until="load")
        pg.evaluate("document.fonts.ready")
        pg.wait_for_timeout(100)
        pg.screenshot(path=str(png))
        if i == 0:
            pg.screenshot(path=str(out / "poster.jpg"), type="jpeg", quality=88)
        lst.append(f"file '{png.name}'\nduration {scenes[i]['durationFrames'] / c.FPS:.4f}")
    lst.append(f"file 's{len(v['scenes'])}.png'")
    (out / "list.txt").write_text("\n".join(lst) + "\n")
    subprocess.run([c.ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", f"{total:.3f}",
                    "-vf", f"fps={c.FPS},format=yuv420p", "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
                    "-crf", "24", "-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart", "video.mp4"],
                   cwd=out, check=True)
    manifest = {"generatedBy": "tools/videos/demo_content.py",
                "video": {"id": v["id"], "title": v["title"], "fps": c.FPS, "width": VW, "height": VH, "language": "ja-JP",
                          "durationFrames": round(total * c.FPS), "durationSeconds": round(total, 2)},
                "scenes": scenes}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = {"project": PROJECT, "title": v["title"], "subtitle": v["subtitle"], "audience": v["audience"],
            "summary": v["summary"], "authors": AUTHORS, "subtitle_kind": "speech", "notices": [NOTICE], "sources": [],
            "series": {"id": SERIES["id"], "title": SERIES["title"], "episode": v["series"],
                       "total": sum(1 for x in VIDEOS if x.get("series"))} if v.get("series") else None,
            "chapters": [{"id": f"ch{i}", "start_scene": s["id"], "title": s["chapter"]} for i, s in enumerate(scenes)]}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"total": total, "scenes": scenes}


def build(data: Path, work: Path) -> dict:
    """Fill the empty data folder `data` with the sample videos; returns the picks the guide records."""
    from playwright.sync_api import sync_playwright

    c.run_app(data, "init-db")
    css = c.font_css()
    info = {}
    with sync_playwright() as p:
        b = c.launch(p)
        pg = b.new_page(viewport={"width": VW, "height": VH})
        for v in VIDEOS:
            info[v["id"]] = render(v, work / v["id"], pg, css)
            print("  sample video:", v["id"], f"{info[v['id']]['total']:.0f}s", flush=True)
        b.close()
    for v in VIDEOS:
        w = work / v["id"]
        c.run_app(data, "make-bundle", "--out", str(work / "bundles" / v["id"]), "--video", str(w / "video.mp4"),
                  "--poster", str(w / "poster.jpg"), "--manifest", str(w / "manifest.json"), "--meta", str(w / "meta.json"))
    c.run_app(data, "ingest", str(work / "bundles"))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = sqlite3.connect(data / "app.db")
    with db:
        db.execute("UPDATE video SET is_published = 1")
        db.execute("UPDATE series SET is_published = 1, summary_ja = ? WHERE id = ?", (SERIES["summary"], SERIES["id"]))
        db.execute("INSERT INTO recommendation (target_type, target_id, audience_ja, reason_ja, sort_order, updated_at) "
                   "VALUES ('series', ?, ?, ?, 0, ?)",
                   (SERIES["id"], "新しく参画した人・最初の1週間に", "申請と承認の流れを、最初に押さえておきましょう。", now))
    db.close()

    ep2 = next(v for v in VIDEOS if v["id"] == "sample-basics-02")
    seek_scene = info[ep2["id"]]["scenes"][ep2["seek_scene"]]
    return {"series": SERIES["id"], "first": "sample-basics-01", "watch": ep2["id"], "single": "sample-expense",
            "seek": round(seek_scene["startFrame"] / c.FPS + 6, 1), "search": "承認",
            "feedback": "流れの図の前に、実際の申請画面の例があると分かりやすいです。"}
