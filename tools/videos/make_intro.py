"""Intro video for learners (about 2 minutes), animated frame by frame.

    uv run --with playwright --with imageio-ffmpeg python tools/videos/make_intro.py [--tts http://127.0.0.1:10101] [--only s2]

Each scene is an HTML page whose elements are animated with the Web Animations API. Their start times
come from the narration: data-seg="N" starts with sentence N of the scene (0 = scene start),
data-delay adds seconds. Every frame is taken by seeking all animations to that time, so the result does
not depend on how fast the machine is. Writes build/videos/intro/: video.mp4, poster.jpg, manifest.json,
meta.json and bundle/, ready for `python -m app ingest build/videos/intro/bundle`.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

OUT = c.BUILD / "intro"
FPS, W, H = 30, 1920, 1080
LEAD, PAUSE, TAIL = 0.6, 0.35, 0.9

# ---- icons (24px grid, stroked) -----------------------------------------------------------------
ICON = {
    "doc": '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/>',
    "code": '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M14 5l-4 14"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
    "tool": '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z"/>',
    "route": '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M8 18h5a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h5"/>',
    "star": '<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/>',
    "question": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17.4v.2"/>',
    "book": '<path d="M4 5h6a2 2 0 0 1 2 2v12a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v12a2 2 0 0 1 2-2h6z"/>',
    "repeat": '<path d="M17 2l3 3-3 3M4 11V9a4 4 0 0 1 4-4h12M7 22l-3-3 3-3M20 13v2a4 4 0 0 1-4 4H4"/>',
    "film": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9l5 3-5 3z"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    "message": '<path d="M4 5h16v11H9l-5 4z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.8"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
}


def icon(name: str, cls: str = "ic") -> str:
    return (f'<svg class="{cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round">{ICON[name]}</svg>')


def person(cls: str = "") -> str:
    # a bust silhouette: the neck joins the head and the shoulders, so it reads as one figure
    return (f'<svg class="person {cls}" viewBox="0 0 48 60"><circle cx="24" cy="13.5" r="10.5"/>'
            '<path d="M19.6 21V26.6C19.6 28.6 17 29.7 13 30.9C7.6 32.5 4 36.6 4 43V57Q4 60 7 60H41Q44 60 44 57V43'
            'C44 36.6 40.4 32.5 35 30.9C31 29.7 28.4 28.6 28.4 26.6V21Z"/></svg>')


def tasks_html() -> str:
    out = []
    for i, (ic, label) in enumerate((("doc", "資料の下書き"), ("code", "コード"), ("search", "調べもの"))):
        d = i * 0.9
        out.append(f"""<div class="task" data-seg="2" data-delay="{d}">
          <div class="t-label">{icon(ic)}<span>{label}</span></div>
          <div class="t-track"><i class="t-old" data-seg="2" data-delay="{d + 0.2}" data-anim="growx" data-dur="1.6" data-ease="linear"></i>
            <span class="t-old-l" data-seg="2" data-delay="{d + 1.7}" data-anim="fade">数時間</span>
            <i class="t-new" data-seg="2" data-delay="{d + 1.9}" data-anim="growx" data-dur="0.25"></i>
            <span class="t-new-l" data-seg="2" data-delay="{d + 2.1}" data-anim="pop">数分</span></div></div>""")
    return "".join(out)


def timeline_html() -> str:
    dots = ((60, .3), (520, .9), (860, 1.35), (1100, 1.7), (1270, 1.95), (1385, 2.15), (1465, 2.3), (1520, 2.42), (1558, 2.52), (1586, 2.6))
    out = [f'<i class="tl-dot{" old" if k < 4 else ""}" style="left:{x}px" data-seg="1" data-delay="{d}" data-anim="pop" data-dur="0.25"></i>'
           for k, (x, d) in enumerate(dots)]
    # older changes turn grey when the narration says ways of working go out of date
    out += [f'<i class="tl-dot grey" style="left:{x}px" data-seg="3" data-delay="{0.3 + k * 0.1}" data-anim="fade"></i>'
            for k, (x, _) in enumerate(dots[:4])]
    return "".join(out)


def cols_html() -> str:
    items = (("tool", "新しいツール"), ("route", "新しい進め方"), ("star", "新しく求められるスキル"))
    return "".join(f'<div class="col" data-seg="2" data-delay="{i * 0.7 + 0.2}">{icon(ic)}<b>{t}</b></div>' for i, (ic, t) in enumerate(items))


def cycle_html() -> str:
    cx, cy, r = 960, 640, 250

    def pt(a, rr=r):
        return cx + rr * math.sin(math.radians(a)), cy - rr * math.cos(math.radians(a))

    # node: angle (0 = top, clockwise), label, icon, sentence, delay, label side
    nodes = [(0, "AIで動画をつくる", "edit", 1, 0.2, "r"), (90, "動画で学ぶ", "film", 2, 0.2, "r"),
             (180, "感想・気づきを送る", "message", 2, 2.0, "r"), (270, "すぐに作り直す", "repeat", 3, 0.8, "l")]
    # each arc is drawn once, just before the node it points to, and then stays
    arc_at = [(2, 0.0), (2, 1.6), (3, 0.3), (4, 0.2)]
    arcs = []
    for i, (seg, d) in enumerate(arc_at):
        a0, a1 = i * 90 + 24, i * 90 + 62
        (x0, y0), (x1, y1) = pt(a0), pt(a1)
        arcs.append(f'<path class="arc" pathLength="100" d="M{x0:.1f} {y0:.1f} A{r} {r} 0 0 1 {x1:.1f} {y1:.1f}" '
                    f'data-seg="{seg}" data-delay="{d}" data-anim="draw" data-dur="0.5"/>')
        # the arrowhead appears when the line reaches it, then stays
        arcs.append(f'<g transform="translate({x1:.1f} {y1:.1f}) rotate({a1})"><path class="ah" d="M-6 -11L10 0L-6 11z" '
                    f'data-seg="{seg}" data-delay="{d + 0.42}" data-anim="fade" data-dur="0.12"/></g>')
    html = [f'<svg class="cyc" viewBox="0 0 {W} {H}">' + "".join(arcs) + "</svg>"]
    for a, label, ic, seg, d, side in nodes:
        x, y = pt(a)
        html.append(f'<div class="node" style="left:{x - 70:.0f}px;top:{y - 70:.0f}px" data-seg="{seg}" data-delay="{d}" data-anim="pop">'
                    f'{icon(ic)}<span class="n-l {side}">{label}</span></div>')
    html.append(f'<div class="c-center" style="left:{cx - 210}px;top:{cy - 70}px" data-seg="4" data-delay="0.6" data-anim="pop">'
                '<b>学びの循環</b><span>声が届くほど、<br>分かりやすくなる</span></div>')
    # after the circle is complete, one dot travels around it: the cycle keeps turning
    html.append(f'<div class="dot" data-seg="4" data-delay="1.2" data-anim="orbit" '
                f'style="offset-path: path(\'M{cx} {cy - r} A{r} {r} 0 1 1 {cx - 0.01:.2f} {cy - r}\')"></div>')
    return "".join(html)


# ---- scenes -------------------------------------------------------------------------------------
# segments: (subtitle, narration override or None). A scene without segments lasts `duration` seconds.
SCENES = [
    {"id": "s0", "chapter": "はじめに", "dark": True,
     "segments": [("学びも、速くなる時代へ。", None),
                  ("動画で学ぶ、新しい社内学習のかたちを、2分で紹介します。", "動画で学ぶ、新しい社内学習のかたちを、にふんで紹介します。")],
     "body": """
      <div class="title-wrap">
        <div class="kicker" data-seg="0" data-delay="0.1">利用者向けガイド</div>
        <h1 data-seg="0" data-delay="0.25" data-anim="left">学びも、<span class="hl">速くなる<i class="motion-rule" data-seg="1" data-delay="0.5" data-anim="reveal"></i></span>時代へ</h1>
        <p class="lead" data-seg="2" data-delay="0">動画で学ぶ、新しい社内学習のかたち</p></div>"""},

    {"id": "s1", "chapter": "はじめに", "tag": "AIと仕事のスピード", "heading": "AIで、仕事のスピードが変わった",
     "segments": [("生成AIの登場で、私たちの仕事のスピードは大きく変わりました。", None),
                  ("資料の下書きも、コードも、調べものも。数時間かかっていた作業が、数分で終わることも珍しくありません。", None)],
     "body": """
      <div class="gauge" data-seg="0" data-delay="0.2">
        <svg viewBox="0 0 520 300"><path class="g-track" d="M40 270 A220 220 0 0 1 480 270"/>
          <path class="g-fill" pathLength="100" d="M40 270 A220 220 0 0 1 480 270" data-seg="1" data-delay="0.3" data-anim="gauge"/>
          <g class="g-needle" data-seg="1" data-delay="0.3" data-anim="needle"><line x1="260" y1="270" x2="260" y2="70"/><circle cx="260" cy="270" r="14"/></g>
          <text x="40" y="310" class="g-l" text-anchor="middle">遅い</text><text x="480" y="310" class="g-l" text-anchor="middle">速い</text></svg>
        <div class="g-cap">仕事のスピード</div></div>
      <div class="tasks">""" + tasks_html() + "</div>"},

    {"id": "s2", "chapter": "速くなる仕事", "tag": "変化のスピード", "heading": "仕事が速くなると、変化も速くなる",
     "segments": [("仕事が速くなると、変化のスピードも上がります。", None),
                  ("新しいツール、新しい進め方、新しく求められるスキルが、次々に現れます。", None),
                  ("一度覚えたやり方が、数か月で古くなることも、珍しくありません。", None),
                  ("そのとき問われるのが、人の側の、学ぶスピードです。", None)],
     "hide_head_at": 4,
     "body": """
      <div class="fade-all" data-seg="4" data-anim="out" data-dur="0.4">
        <div class="tl"><i class="tl-line" data-seg="1" data-anim="growx" data-dur="0.9"></i>""" + timeline_html() + """
          <span class="tl-l tl-a" data-seg="1" data-delay="0.2" data-anim="fade">これまで</span>
          <span class="tl-l tl-b" data-seg="1" data-delay="2.6" data-anim="fade">いま</span>
          <span class="tl-cap" data-seg="1" data-delay="1.4" data-anim="fade">変化の間隔が、どんどん短くなる</span></div>
        <div class="cols">""" + cols_html() + f"""</div>
        <p class="aging" data-seg="3" data-delay="0.2">{icon("clock", "ic-s")}覚えたやり方も、数か月で古くなる</p>
      </div>
      <div class="message">
        <div class="m-fig" data-seg="4" data-delay="0.5">""" + person("teal") + """</div>
        <p class="m-pre" data-seg="4" data-delay="0.9">問われるのは、</p>
        <p class="m-main" data-seg="4" data-delay="1.2">人が学ぶスピード<i class="m-line" data-seg="4" data-delay="1.8" data-anim="reveal"></i></p>
      </div>"""},

    {"id": "s3", "chapter": "これまでの学び方", "tag": "これまでの学び方", "heading": "これまでの学び方の、よさと難しさ",
     "segments": [("これまでの導入教育や勉強会は、ExcelやPowerPointの資料が中心でした。", None),
                  ("導入資料を使って、人がフォローしながら教えることや、勉強会で教え合い、質問し合うことは、これからも大切です。資料をまとめる人にとっても、学びになります。", None),
                  ("ただ、新しく参画する人向けの資料を、詳しい人が一から作るのは、負担が大きく、", None),
                  ("細かなところまで作り込んだり、業務や制度の変化をすぐに反映したりするのも、難しいのが実情でした。", None)],
     "body": f"""
      <div class="split">
        <div class="files">
          <div class="file pp" data-seg="1" data-delay="0.1" data-anim="drop">新規参画者向け_導入資料.pptx</div>
          <div class="file xl" data-seg="1" data-delay="0.45" data-anim="drop">新規参画者向け_業務概要.xlsx</div>
          <div class="file pp" data-seg="1" data-delay="0.8" data-anim="drop">勉強会_システム構成.pptx</div>
          <div class="file xl" data-seg="1" data-delay="1.15" data-anim="drop">勉強会_AI活用事例.xlsx</div>
          <div class="group" data-seg="2" data-delay="0.2">{person("grey")}{person("teal")}{person("grey")}<span class="who-l">人が教え、フォローする</span></div>
        </div>
        <ul class="points mixed">
          <li class="good" data-seg="2" data-delay="0.4">{icon("message")}<div><b>人が教え、フォローする</b><span>導入資料での説明や、勉強会での質問が理解を深める</span></div></li>
          <li class="good" data-seg="2" data-delay="6.5">{icon("star")}<div><b>まとめる人の学びにもなる</b><span>資料を作る過程で、理解が整理される</span></div></li>
          <li data-seg="3" data-delay="0.5">{icon("clock")}<div><b>作る負担が大きい</b><span>詳しい人が、一から作る必要がある</span></div></li>
          <li data-seg="4" data-delay="0.3">{icon("book")}<div><b>細部まで作り込みにくい</b><span>すべてを資料にするのは現実的でない</span></div></li>
          <li data-seg="4" data-delay="2.6">{icon("repeat")}<div><b>最新に保ちにくい</b><span>業務や制度の変化に、追いつきにくい</span></div></li>
        </ul></div>"""},

    {"id": "s4", "chapter": "動画で学ぶ", "tag": "これからの学び方", "heading": "学び方に、動画という選択肢を",
     "segments": [("そこで、学び方の一つとして、短い動画を加えます。", None),
                  ("AIで作った動画を、チャプターと字幕つきで、自分のペースで、何度でも見られます。", None),
                  ("動画で全体像をつかみ、細かな手順や資料は、HTML教材で確かめます。", None),
                  ("そのうえで、人によるフォローや勉強会、詳しい人に聞く場と組み合わせて、理解を深めていきます。", None)],
     "body": f"""
      <div class="split">
        <div class="player" data-seg="1" data-delay="0.1" data-anim="pop">
          <div class="screen"><div class="sc-title">経費精算の流れ</div><div class="sc-sub">第2章　仕組み</div>
            <div class="sc-flow">
              <div class="sf" data-seg="1" data-delay="1.0">{icon("doc")}<b>申請</b><span>領収書を添付</span></div><i class="sf-arr" data-seg="1" data-delay="1.2" data-anim="fade"></i>
              <div class="sf on" data-seg="1" data-delay="1.4">{icon("search")}<b>確認</b><span>上長がチェック</span></div><i class="sf-arr" data-seg="1" data-delay="1.6" data-anim="fade"></i>
              <div class="sf" data-seg="1" data-delay="1.8">{icon("check")}<b>承認</b><span>経理が処理</span></div></div>
            <div class="cap" data-seg="2" data-delay="0.6" data-anim="fade">チャプターと字幕で、必要なところから</div>
            <div class="speedtag" data-seg="2" data-delay="3.2" data-anim="pop">1.5×</div></div>
          <div class="pbar"><i data-seg="1" data-delay="0.6" data-anim="progress" data-dur="end" data-ease="linear"></i></div>
          <div class="chap"><b class="chap-on" data-seg="1" data-delay="0.6" data-anim="chap" data-dur="end"></b><span>はじめに</span><span>仕組み</span><span>手順</span><span>まとめ</span></div></div>
        <ul class="points good">
          <li data-seg="1" data-delay="0.8">{icon("film")}<div><b>AIで作った短い動画</b><span>要点をしぼって、すき間時間に</span></div></li>
          <li data-seg="2" data-delay="0.4">{icon("list")}<div><b>チャプター・字幕・倍速</b><span>自分のペースで、何度でも</span></div></li>
          <li data-seg="3" data-delay="0.2">{icon("doc")}<div><b>HTML教材で補足</b><span>細かな手順や資料は、教材で確認</span></div></li>
          <li data-seg="4" data-delay="0.5">{icon("message")}<div><b>人のフォローと組み合わせる</b><span>勉強会や、詳しい人への質問で深める</span></div></li>
        </ul></div>"""},

    {"id": "s4b", "chapter": "つくる側も速くなる", "tag": "つくる側も速くなる", "heading": "学びの循環が、速く回る",
     "segments": [("AIは、学ぶ側だけでなく、教材をつくる側も速くします。", None),
                  ("動画で学んだ人が、分かりにくかった点や気づきを送ると、", None),
                  ("その声や、業務・制度の変更をもとに、すぐに作り直して、新しい版を届けられます。", None),
                  ("この循環が、これからの学びのスピードを支えます。", None)],
     "body": cycle_html()},

    {"id": "s5", "chapter": "使い方", "tag": "使い方", "heading": "使い方は、3ステップ",
     "segments": [("使い方は簡単です。まず、学習者IDと名前を設定します。", None),
                  ("次に、学習一覧から動画を選びます。字幕の中の言葉からも検索できます。", None),
                  ("見終わったら、感想や分かりにくかったところを送ってください。動画は、その声をもとに改善されていきます。", None)],
     "body": f"""
      <div class="steps">
        <div class="step" data-seg="1" data-delay="0.1"><span class="no">1</span><b>学習者IDを設定</b>
          <div class="mock"><span class="m-k">学習者ID</span><span class="m-in"><span class="type" data-seg="1" data-delay="1.4" data-anim="type6" data-dur="0.9">A10001</span></span></div>
          <p>IDと名前を入れると、<br>進み具合が記録されます</p></div>
        <div class="step" data-seg="2" data-delay="0.1"><span class="no">2</span><b>動画を選ぶ・探す</b>
          <div class="mock">{icon("search", "ic-s")}<span class="m-in"><span class="type" data-seg="2" data-delay="2.4" data-anim="type4" data-dur="0.7">経費精算</span></span></div>
          <p>学習一覧から選ぶか、<br>字幕の言葉で検索</p></div>
        <div class="step" data-seg="3" data-delay="0.1"><span class="no">3</span><b>感想を送る</b>
          <div class="mock bubbles"><span data-seg="3" data-delay="1.6" data-anim="pop">わかりやすい</span><span data-seg="3" data-delay="2.0" data-anim="pop">具体例がほしい</span></div>
          <p>分かりにくかった点が、<br>次の改善につながります</p></div>
      </div>"""},

    {"id": "s6", "chapter": "おわりに", "dark": True,
     "segments": [("AIで仕事が速くなるなら、学びも、速く、深く。", None),
                  ("さっそく、最初の一本から始めましょう。", None)],
     "body": f"""
      <div class="title-wrap">
        <h1 class="closing"><span data-seg="1" data-delay="0">仕事が速くなるなら、</span><br>
          <span data-seg="1" data-delay="1.4">学びも、</span><span class="hl" data-seg="1" data-delay="2.1" data-anim="left">速く、</span><span class="hl" data-seg="1" data-delay="2.8">深く。</span></h1>
        <p class="lead" data-seg="2" data-delay="0.2">{icon("film", "ic-s")}まずは、最初の一本から。</p></div>"""},
]

CSS = """
:root { --ink:#1f2937; --sub:#64748b; --faint:#94a3b8; --line:#e2e8f0; --accent:#0f766e; --accent-soft:#ccfbf1; --amber:#f59e0b; --warn:#b45309; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 1920px; height: 1080px; overflow: hidden; }
body { font-family: "Noto Sans JP Variable", sans-serif; color: var(--ink); background: #f8fafc; word-break: auto-phrase; }
body.dark { background: radial-gradient(1200px 700px at 80% 20%, #134e4a 0%, #0b2e2b 55%, #071f1d 100%); color: #fff; }
.stage { position: absolute; inset: 0; }
.tag { position: absolute; top: 64px; left: 140px; font-size: 26px; font-weight: 600; color: var(--accent); letter-spacing: .08em;
  display: flex; align-items: center; gap: 14px; }
.tag::before { content: ""; width: 36px; height: 4px; background: var(--accent); }
h2 { position: absolute; top: 112px; left: 140px; font-size: 64px; font-weight: 700; }
.ic { width: 56px; height: 56px; flex: none; }
.ic-s { width: 34px; height: 34px; flex: none; }
.person { width: 120px; height: 150px; fill: #94a3b8; }
.person.teal { fill: var(--accent); }

.title-wrap { position: absolute; left: 160px; right: 160px; top: 50%; transform: translateY(-50%); }
.kicker { font-size: 32px; letter-spacing: .2em; color: #99f6e4; margin-bottom: 36px; font-weight: 600; }
h1 { font-size: 112px; font-weight: 800; line-height: 1.25; letter-spacing: .02em; }
h1.closing { font-size: 96px; }
h1 span { display: inline-block; }
.hl { color: #fcd34d; }
.lead { font-size: 44px; margin-top: 44px; color: #ccfbf1; font-weight: 500; display: flex; align-items: center; gap: 16px; }
.hl { position: relative; }
.motion-rule { position: absolute; left: 0; right: 0; bottom: -4px; height: 8px; background: var(--amber); transform: scaleX(0); transform-origin: left; }
.deep { position: relative; }
.deep-line { position: absolute; left: 50%; top: 100%; width: 4px; height: 110px; background: linear-gradient(#fcd34d, transparent); transform-origin: top; }

.gauge { position: absolute; left: 140px; top: 340px; width: 640px; }
.gauge svg { width: 640px; height: 370px; overflow: visible; }
.g-track, .g-fill { fill: none; stroke-width: 34; }
.g-track { stroke: #e2e8f0; }
.g-fill { stroke: var(--accent); stroke-dasharray: 100; stroke-dashoffset: 100; }
.g-needle line { stroke: var(--ink); stroke-width: 8; stroke-linecap: round; }
.g-needle circle { fill: var(--ink); }
.g-needle { transform-box: view-box; transform-origin: 260px 270px; transform: rotate(-90deg); }
.g-l { font-size: 24px; fill: var(--sub); }
.g-cap { text-align: center; font-size: 34px; font-weight: 700; margin-top: 20px; }
.tasks { position: absolute; left: 920px; top: 320px; width: 860px; display: grid; gap: 40px; }
.t-label { display: flex; align-items: center; gap: 16px; font-size: 36px; font-weight: 700; margin-bottom: 16px; }
.t-label .ic { color: var(--accent); width: 44px; height: 44px; }
.t-track { position: relative; height: 76px; }
.t-old { position: absolute; left: 0; top: 16px; width: 680px; height: 0; border-top: 4px dashed #cbd5e1; transform-origin: left; }
.t-old-l { position: absolute; left: 696px; top: -2px; font-size: 28px; color: var(--faint); }
.t-new { position: absolute; left: 0; top: 56px; width: 84px; height: 12px; background: var(--accent); transform-origin: left; }
.t-new-l { position: absolute; left: 100px; top: 40px; font-size: 32px; font-weight: 800; color: var(--warn); }

.tl { position: absolute; left: 140px; top: 330px; width: 1640px; height: 130px; }
.tl-line { position: absolute; left: 0; right: 0; top: 60px; height: 4px; background: #cbd5e1; transform-origin: left; }
.tl-dot { position: absolute; top: 50px; width: 24px; height: 24px; margin-left: -12px; border-radius: 50%; background: var(--accent); }
.tl-dot.grey { background: #cbd5e1; }
.tl-l { position: absolute; top: 96px; font-size: 26px; color: var(--sub); }
.tl-a { left: 0; } .tl-b { right: 0; }
.tl-cap { position: absolute; top: 0; right: 0; font-size: 30px; font-weight: 700; color: var(--accent); }
.cols { position: absolute; left: 118px; right: 118px; top: 540px; display: grid; grid-template-columns: repeat(3, 1fr); }
.col { display: flex; flex-direction: column; align-items: center; gap: 22px; padding: 30px 0 10px; border-top: 3px solid var(--ink); margin: 0 22px; }
.col .ic { width: 84px; height: 84px; color: var(--accent); }
.col b { font-size: 40px; text-align: center; }
.aging { position: absolute; left: 0; right: 0; top: 860px; text-align: center; font-size: 34px; color: var(--sub);
  display: flex; justify-content: center; align-items: center; gap: 12px; }
.message { position: absolute; left: 0; right: 0; top: 300px; display: flex; flex-direction: column; align-items: center; text-align: center; }
.m-fig { position: relative; width: 200px; height: 160px; display: flex; justify-content: center; }
.m-fig .person { width: 120px; height: 150px; }
.m-pre { font-size: 44px; color: var(--sub); margin-top: 30px; }
.m-main { position: relative; font-size: 104px; font-weight: 800; margin-top: 6px; }
.m-line { position: absolute; left: 0; right: 0; bottom: -6px; height: 10px; background: var(--amber); transform-origin: left; }

.split { position: absolute; left: 140px; right: 140px; top: 290px; display: grid; grid-template-columns: 1fr 1fr; gap: 90px; align-items: start; }
.files { position: relative; height: 760px; }
.file { position: absolute; width: 600px; padding: 32px 32px 32px 116px; background: #fff; border: 2px solid #b6c2d1;
  border-radius: 14px; font-size: 30px; font-weight: 600; box-shadow: 0 14px 30px rgba(15,23,42,.10); }
.file::before { content: "XLS"; position: absolute; left: 26px; top: 50%; transform: translateY(-50%); width: 66px; height: 66px;
  border-radius: 10px; display: grid; place-items: center; color: #fff; font-size: 21px; font-weight: 800; background: #15803d; }
.file.pp::before { content: "PPT"; background: #c2410c; }
.files .file:nth-child(1) { top: 0; left: 0; rotate: -3deg; }
.files .file:nth-child(2) { top: 125px; left: 40px; rotate: 2deg; }
.files .file:nth-child(3) { top: 250px; left: 6px; rotate: -1.5deg; }
.files .file:nth-child(4) { top: 375px; left: 56px; rotate: 2.5deg; }
.who { position: absolute; left: 680px; top: 470px; }
.who .person { width: 100px; height: 125px; }
.who-l { display: block; text-align: center; font-size: 26px; font-weight: 700; color: var(--accent); margin-top: 8px; }
.points { list-style: none; }
.points li { display: flex; gap: 28px; align-items: flex-start; padding: 30px 0; border-bottom: 2px solid var(--line); }
.points li:first-child { border-top: 2px solid var(--line); }
.points .ic { width: 60px; height: 60px; margin-top: 4px; }
.points.warn .ic, .points.mixed .ic { color: var(--warn); }
.points.mixed li.good .ic { color: var(--accent); }
.points.mixed li { padding: 18px 0; }
.points.mixed b { font-size: 38px; margin-bottom: 4px; }
.points.mixed span { font-size: 27px; }
.group { position: absolute; left: 150px; top: 560px; display: flex; align-items: flex-end; gap: 14px; flex-wrap: wrap; width: 400px; justify-content: center; }
.group .person { width: 88px; height: 110px; }
.group .person.teal { width: 104px; height: 130px; }
.group .who-l { flex-basis: 100%; }
.points.good .ic { color: var(--accent); }
.points b { display: block; font-size: 42px; margin-bottom: 8px; }
.points span { font-size: 29px; color: var(--sub); }
.player { position: relative; background: #0f172a; border-radius: 18px; overflow: hidden; box-shadow: 0 20px 50px rgba(15,23,42,.25); }
.screen { aspect-ratio: 16/9; position: relative; background: #f1f5f9; }
.sc-title { position: absolute; left: 40px; top: 34px; font-size: 34px; font-weight: 800; color: var(--ink); }
.sc-sub { position: absolute; left: 40px; top: 84px; font-size: 22px; color: var(--sub); }
.sc-flow { position: absolute; left: 40px; right: 40px; top: 136px; display: flex; align-items: center; gap: 10px; }
.sf { flex: 1; height: 150px; border: 3px solid #94a3b8; background: #fff; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; color: var(--sub); }
.sf .ic { width: 40px; height: 40px; }
.sf b { font-size: 28px; color: var(--ink); }
.sf span { font-size: 18px; }
.sf.on { border-color: var(--accent); color: var(--accent); }
.sf-arr { flex: none; width: 0; height: 0; border-left: 14px solid #94a3b8; border-top: 10px solid transparent; border-bottom: 10px solid transparent; }
.cap { position: absolute; left: 50%; bottom: 24px; transform: translateX(-50%); white-space: nowrap; background: rgba(0,0,0,.75);
  color: #fff; font-size: 26px; padding: 6px 18px; }
.speedtag { position: absolute; right: 24px; top: 24px; background: var(--ink); color: #fff; font-size: 28px; font-weight: 800; padding: 6px 14px; }
.pbar { height: 10px; background: #334155; }
.pbar i { display: block; height: 100%; width: 100%; background: var(--amber); transform-origin: left; transform: scaleX(.05); }
.chap { position: relative; display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; padding: 20px; }
.chap span { position: relative; color: #cbd5e1; font-size: 24px; padding: 8px 0; text-align: center; }
.chap-on { position: absolute; left: 20px; top: 20px; width: calc((100% - 70px) / 4); height: 52px; border-bottom: 4px solid var(--amber); }

.cyc { position: absolute; inset: 0; width: 1920px; height: 1080px; }
.ah { fill: #64748b; }
.arc { fill: none; stroke: #64748b; stroke-width: 5; stroke-dasharray: 100; stroke-dashoffset: 100; }
.node { position: absolute; width: 140px; height: 140px; border-radius: 50%; background: #fff; border: 5px solid var(--accent);
  display: grid; place-items: center; color: var(--accent); }
.node .ic { width: 62px; height: 62px; }
.n-l { position: absolute; top: 50%; transform: translateY(-50%); white-space: nowrap; font-size: 38px; font-weight: 700; color: var(--ink); }
.n-l.r { left: 166px; } .n-l.l { right: 166px; }
.dot { position: absolute; left: 0; top: 0; width: 28px; height: 28px; margin: -14px 0 0 -14px; border-radius: 50%; background: var(--amber);
  offset-rotate: 0deg; offset-distance: 0%; opacity: 0; }
.c-center { position: absolute; width: 420px; text-align: center; display: flex; flex-direction: column; gap: 10px; }
.c-center b { font-size: 50px; }
.c-center span { font-size: 28px; color: var(--sub); }

.steps { position: absolute; left: 140px; right: 140px; top: 290px; display: grid; grid-template-columns: repeat(3, 1fr); gap: 48px; }
.step { background: #fff; border: 2px solid #b6c2d1; border-radius: 16px; padding: 48px 44px; min-height: 560px; }
.step .no { font-size: 72px; font-weight: 800; color: var(--accent); line-height: 1; }
.step b { display: block; font-size: 44px; margin: 18px 0 30px; }
.step p { font-size: 30px; color: var(--sub); line-height: 1.6; margin-top: 30px; }
.mock { display: flex; align-items: center; gap: 14px; height: 76px; padding: 0 20px; border: 2px solid #94a3b8; border-radius: 10px; font-size: 30px; color: var(--sub); }
.m-k { font-size: 24px; flex: none; }
.m-in { color: var(--ink); font-weight: 600; white-space: nowrap; overflow: hidden; }
.type { display: inline-block; clip-path: inset(0 100% 0 0); }
.mock.bubbles { border: 0; padding: 0; gap: 12px; }
.bubbles span { white-space: nowrap; font-size: 24px; padding: 10px 14px; border: 2px solid #94a3b8; border-radius: 6px; color: var(--ink); background: #fff; }
"""

ANIM_JS = """
(() => {
  const SEG = window.SEG, E = 'cubic-bezier(.2,.7,.2,1)';
  const K = {
    up: [{opacity: 0, transform: 'translateY(28px)'}, {opacity: 1, transform: 'none'}],
    fade: [{opacity: 0}, {opacity: 1}],
    pop: [{opacity: 0, transform: 'scale(.8)'}, {opacity: 1, transform: 'scale(1)'}],
    left: [{opacity: 0, transform: 'translateX(-60px)'}, {opacity: 1, transform: 'none'}],
    drop: [{opacity: 0, transform: 'translateY(-70px)'}, {opacity: 1, transform: 'none'}],
    out: [{opacity: 1}, {opacity: 0}],
    growx: [{transform: 'scaleX(0)'}, {transform: 'scaleX(1)'}],
    growy: [{transform: 'scaleY(0)'}, {transform: 'scaleY(1)'}],
    gauge: [{strokeDashoffset: 100}, {strokeDashoffset: 8}],
    // the fill covers (100 - offset)% of a half circle, so the needle sits at 90 - 1.8 * offset degrees
    needle: [{transform: 'rotate(-90deg)'}, {transform: 'rotate(75.6deg)'}],
    reveal: [{transform: 'scaleX(0)'}, {transform: 'scaleX(1)'}],
    draw: [{strokeDashoffset: 100}, {strokeDashoffset: 0}],
    progress: [{transform: 'scaleX(.02)'}, {transform: 'scaleX(1)'}],
    // the chapter mark moves on as the progress bar passes each quarter
    chap: [0, 0, 1, 1, 2, 2, 3, 3].map((k, i) => ({transform: `translateX(calc(${k * 100}% + ${k * 10}px))`,
                                                   offset: [0, .24, .26, .49, .51, .74, .76, 1][i]})),
    type6: [{clipPath: 'inset(0 100% 0 0)'}, {clipPath: 'inset(0 0 0 0)'}],
    type4: [{clipPath: 'inset(0 100% 0 0)'}, {clipPath: 'inset(0 0 0 0)'}],
    streak: [{transform: 'translateX(600px)', opacity: 0}, {opacity: 1, offset: .3}, {transform: 'translateX(-1400px)', opacity: 0}],
    streak2: [{transform: 'translateX(60px)', opacity: 0}, {opacity: 1, offset: .4}, {transform: 'translateX(-120px)', opacity: 0}],
    orbit: [{offsetDistance: '0%', opacity: 1}, {offsetDistance: '100%', opacity: 1}],
  };
  const DUR = {gauge: 3.8, needle: 3.8, reveal: 0.95, streak: 0.9, streak2: 0.8, chap: 8, orbit: 2.6};
  const ITER = {streak: 4, streak2: 5, orbit: 2};
  const EASE = {type6: 'steps(6, end)', type4: 'steps(4, end)', reveal: 'cubic-bezier(.65,0,.35,1)',
                streak: 'linear', streak2: 'linear', orbit: 'cubic-bezier(.45,0,.55,1)', chap: 'linear', progress: 'linear'};
  document.querySelectorAll('[data-seg]').forEach(el => {
    const kind = el.dataset.anim || 'up';
    const at = SEG[+el.dataset.seg] + (+el.dataset.delay || 0);
    // 'end': run until the scene fades out (a playing video that reaches its end)
    const dur = el.dataset.dur === 'end' ? window.DUR - at - 0.4 : +(el.dataset.dur || DUR[kind] || 0.6);
    // looping effects end invisible; everything else keeps its end state
    el.animate(K[kind], {delay: at * 1000, duration: dur * 1000, fill: kind.startsWith('streak') ? 'backwards' : kind === 'orbit' ? 'none' : 'both',
      iterations: ITER[kind] || 1, easing: el.dataset.ease || EASE[kind] || E});
  });
  const st = document.querySelector('.stage');
  st.animate([{opacity: 0}, {opacity: 1}], {duration: 300, fill: 'backwards'});
  st.animate([{opacity: 1}, {opacity: 0}], {delay: (window.DUR - 0.35) * 1000, duration: 350, fill: 'forwards'});
  const head = window.HIDE_HEAD;
  if (head != null) document.querySelectorAll('.tag, h2').forEach(el =>
    el.animate([{opacity: 1}, {opacity: 0}], {delay: SEG[head] * 1000, duration: 400, fill: 'forwards'}));
  window.seek = t => document.getAnimations().forEach(a => { a.pause(); a.currentTime = t * 1000; });
})();
"""


def page_html(sc: dict, seg_starts: list[float], dur: float, font_css: str) -> str:
    head = "" if sc.get("dark") else f'<div class="tag">{sc["tag"]}</div><h2 data-seg="0" data-delay="0.1" data-anim="left">{sc["heading"]}</h2>'
    hide = json.dumps(sc.get("hide_head_at"))
    return (f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><style>{font_css}{CSS}</style></head>"
            f"<body class='{'dark' if sc.get('dark') else ''}'><div class='stage'>{head}{sc['body']}</div>"
            f"<script>window.SEG = {json.dumps(seg_starts)}; window.DUR = {dur:.3f}; window.HIDE_HEAD = {hide};</script>"
            f"<script>{ANIM_JS}</script></body></html>")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tts", default="http://127.0.0.1:10101")
    ap.add_argument("--only", help="render one scene (no sound) to out/<id>.mp4 for a quick look")
    ap.add_argument("--stills", help="comma separated seconds: save frames of --only as PNG instead of a video")
    ap.add_argument("--rev", type=int, default=int(time.time()),
                    help="bundle_rev; must be higher than the published one (default: the current Unix time)")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    # 1. narration and timing
    rate, clips, plan, manifest_scenes = None, [], [], []
    t = 0.0
    for sc in SCENES:
        s_start, segs, starts = t, [], [0.0]
        if not sc["segments"]:
            t += sc["duration"]
        else:
            t += LEAD
            for i, (text, say) in enumerate(sc["segments"], 1):
                say = say or c.reading(text)
                sr, ch, pcm = c.read_wav(c.tts(args.tts, say))
                rate = rate or sr
                assert ch == 1 and sr == rate
                dur = len(pcm) / 2 / sr
                starts.append(round(t - s_start, 3))
                clips.append((t, pcm))
                segs.append({"id": f"{sc['id']}-{i}", "startFrame": round((t - s_start) * FPS), "durationFrames": round(dur * FPS),
                             "audioSeconds": round(dur, 3), "subtitle": text, "narration": say})
                t += dur + PAUSE
            t += TAIL - PAUSE
        # whole frames per scene, so the picture never drifts from the narration
        t = s_start + round((t - s_start) * FPS) / FPS
        plan.append((sc, starts, t - s_start))
        manifest_scenes.append({"id": sc["id"], "chapter": sc["chapter"], "title": sc.get("heading") or sc["chapter"],
                                "startFrame": round(s_start * FPS), "durationFrames": round((t - s_start) * FPS), "segments": segs})
    total = t
    print(f"duration {total:.1f}s")

    buf = array.array("h", bytes(round(total * rate) * 2))
    for start, pcm in clips:
        a = array.array("h", pcm)
        off = round(start * rate)
        buf[off:off + len(a)] = a
    with wave.open(str(OUT / "narration.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(buf.tobytes())

    # 2. frames -> ffmpeg
    import imageio_ffmpeg
    from playwright.sync_api import sync_playwright

    font_css = c.font_css()
    with sync_playwright() as p:
        b = c.launch(p)
        pg = b.new_page(viewport={"width": W, "height": H})

        def load(sc, starts, dur):
            pg.set_content(page_html(sc, starts, dur, font_css), wait_until="load")
            pg.evaluate("document.fonts.ready")
            pg.wait_for_timeout(200)

        if args.stills:
            sc, starts, dur = next(x for x in plan if x[0]["id"] == args.only)
            load(sc, starts, dur)
            print("segment starts:", starts, "duration:", round(dur, 2))
            for s in args.stills.split(","):
                pg.evaluate(f"seek({float(s):.4f})")
                pg.screenshot(path=str(OUT / f"{args.only}-{s}.png"))
            b.close()
            return

        target = OUT / (f"{args.only}.mp4" if args.only else "video.mp4")
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-"]
        if not args.only:
            cmd += ["-i", str(OUT / "narration.wav")]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS)]
        if not args.only:
            cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-shortest"]
        cmd += ["-movflags", "+faststart", str(target)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for sc, starts, dur in plan:
            if args.only and sc["id"] != args.only:
                continue
            load(sc, starts, dur)
            frames = round(dur * FPS)
            for f in range(frames):
                pg.evaluate(f"seek({f / FPS:.4f})")
                proc.stdin.write(pg.screenshot(type="jpeg", quality=92))
            if sc["id"] == "s0" and not args.only:
                pg.set_viewport_size({"width": 1280, "height": 720})
                pg.evaluate("document.body.style.zoom = .6667; seek(3.0)")
                pg.screenshot(path=str(OUT / "poster.jpg"), type="jpeg", quality=88)
                pg.set_viewport_size({"width": W, "height": H})
            print(f"  {sc['id']}: {frames} frames", flush=True)
        b.close()
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("ffmpeg failed")
    if args.only:
        print("done:", target)
        return

    manifest = {
        "generatedBy": "tools/videos/make_intro.py",
        "video": {"id": "intro-learning", "title": "学びも、速くなる時代へ", "fps": FPS, "width": W, "height": H,
                  "language": "ja-JP", "durationFrames": round(total * FPS), "durationSeconds": round(total, 2)},
        "voice": {"engine": "aivisspeech", "speaker": c.SPEAKER},
        "scenes": manifest_scenes,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = {
        "project": {"id": "guide", "title": "利用者向けガイド"},
        "series": None,
        "title": "学びも、速くなる時代へ",
        "subtitle": "このサービスの紹介",
        "audience": "このサービスを使うすべての人",
        "summary": "AIで仕事が速くなるいま、学び方に動画を加える理由。資料と勉強会のよさと難しさ、AIで変わる教材づくり、使い方の3ステップを2分あまりで紹介します。",
        "authors": [{"name": "学習サービス運営", "role": "制作"}],
        "subtitle_kind": "speech",
        "notices": ["ナレーションは音声合成（AivisSpeech）です。"],
        "sources": [],
        "bundle_rev": args.rev,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    from app.ingest import make_bundle
    shutil.rmtree(OUT / "bundle", ignore_errors=True)
    make_bundle(OUT / "bundle", video=target, poster=OUT / "poster.jpg", manifest_path=OUT / "manifest.json", meta=meta)
    print("done:", target)
    print("publish with: python -m app ingest", OUT.relative_to(c.REPO) / "bundle")


if __name__ == "__main__":
    sys.path.insert(1, str(c.REPO))
    main()
