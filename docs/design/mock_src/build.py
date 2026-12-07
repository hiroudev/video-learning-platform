"""Render the static design mock (fictional sample content) into ../mock/."""
from pathlib import Path
from jinja2 import Environment, FileSystemLoader

here = Path(__file__).parent
out = here.parent / "mock"
out.mkdir(exist_ok=True)
env = Environment(loader=FileSystemLoader(here))

T = {
    "sec": dict(bg="#134e4a", fg="#ffffff", l1="セキュリティ基礎", l2="第3回 パスワードと多要素認証"),
    "secdark": dict(bg="#0b1220", fg="#e2e8f0", l1="パスワードと多要素認証の考え方", l2="セキュリティ基礎 第3回"),
    "cloud": dict(bg="#e0f2fe", fg="#0c4a6e", l1="クラウド入門", l2="全6回"),
    "ai": dict(bg="#fef3c7", fg="#78350f", l1="AI活用ハンドブック", l2="全10回"),
    "sys": dict(bg="#ede9fe", fg="#3b0764", l1="社内システムの全体像", l2="2026年版"),
    "sysdark": dict(bg="#1e1b4b", fg="#e0e7ff", l1="社内システムの全体像", l2="2026年版"),
    "design": dict(bg="#fce7f3", fg="#831843", l1="画面設計の基本", l2="全5回"),
    "data": dict(bg="#ecfccb", fg="#365314", l1="データの読み方", l2="単発"),
}
cards = [
    dict(t=T["sec"], count="全8回", dur="62分", title="セキュリティ基礎 ― 毎日の業務で気をつけること", aud="全社員", p=25, ptext="2 / 8回 完了", href="series.html"),
    dict(t=T["cloud"], count="全6回", dur="48分", title="クラウド入門 ― オンプレミスとの違いから", aud="開発・運用担当", state="done", href="series.html"),
    dict(t=T["ai"], count="全10回", dur="75分", title="AI活用ハンドブック 業務での使いどころと注意点", aud="全社員", upd=True, p=60, ptext="6 / 10回 完了", href="series.html"),
    dict(t=T["sys"], dur="9:28", title="社内システムの全体像（2026年版）", aud="新入社員・異動者", total="9分28秒", href="watch-anon.html"),
    dict(t=T["design"], count="全5回", dur="40分", title="画面設計の基本 ― 使われるシステムにするために", aud="SE・PM", total="全5回 · 40分", href="series.html"),
    dict(t=T["data"], dur="7:12", title="データの読み方 ― グラフで誤解しないために", aud="全社員", p=35, ptext="02:31 まで視聴", href="watch.html"),
]
eps = [
    dict(t="なぜセキュリティを学ぶのか", s="事故の多くは日常業務の中で起きる", d="7:40", st="done"),
    dict(t="メールの添付と誤送信", s="宛先・添付・転送で起きること", d="8:05", st="done"),
    dict(t="パスワードと多要素認証の考え方", s="強いパスワードの条件と多要素認証の効き目", d="8:12", st="prog"),
    dict(t="持ち出しとクラウド共有", s="共有リンクの範囲と期限", d="7:55", st="upd"),
    dict(t="不審なメールの見分け方", s="", d="8:30", st=""),
    dict(t="端末の紛失と盗難", s="", d="7:20", st=""),
    dict(t="ソーシャルエンジニアリング", s="", d="7:48", st=""),
    dict(t="まとめと振り返り", s="", d="6:30", st=""),
]
chapters = [("00:00", "オープニング"), ("00:42", "パスワードが破られる3つの経路"), ("02:15", "強いパスワードの条件"), ("04:10", "使い回しが危ない理由"), ("05:30", "多要素認証はなぜ効くのか"), ("07:20", "まとめ")]
lines = [("02:15", "では、強いパスワードとはどういうものでしょうか。"), ("02:19", "よく言われるのは、記号や数字を混ぜることです。"), ("02:24", "ただ、それ以上に効くのは、長さです。"), ("02:28", "12文字を超えると、総当たりで破るのは現実的ではなくなります。"), ("02:34", "そして、もう一つ大事なのが、使い回さないことです。")]
results = [
    dict(t=T["sec"], d="8:12", series="セキュリティ基礎 第3回", title="パスワードと<mark>多要素認証</mark>の考え方", sum="強いパスワードの条件と、<mark>多要素認証</mark>が「なぜ」効くのかを…", n=5, hits=[("05:30", "では、<mark>多要素認証</mark>はなぜ効くのでしょうか。"), ("05:48", "<mark>多要素認証</mark>では、知っているもの、持っているもの…"), ("06:20", "スマートフォンを使った<mark>多要素認証</mark>が一般的です。")]),
    dict(t=T["cloud"], d="7:55", series="クラウド入門 第4回", title="アカウントと権限の管理", sum="クラウドのアカウントを安全に運用するための基本を…", n=1, hits=[("03:02", "管理者アカウントには必ず<mark>多要素認証</mark>を設定します。")]),
]
mine = [
    dict(t=T["sec"], d="8:12", series="セキュリティ基礎 · 第3回", title="パスワードと多要素認証の考え方", p=42, ptext="03:24 まで視聴", last="今日 10:05"),
    dict(t=T["data"], d="7:12", series="単発", title="データの読み方 ― グラフで誤解しないために", p=35, ptext="02:31 まで視聴", last="12/03"),
]
avids = [
    dict(t="パスワードと多要素認証の考え方", id="sec-03", b="20261128-1", s="セキュリティ基礎 / 3", d="8:12", cc='日 · <span class="badge badge-update">中 要確認</span>', pub=False, u="12/01 佐藤"),
    dict(t="メールの添付と誤送信", id="sec-02", b="20261120-1", s="セキュリティ基礎 / 2", d="8:05", cc="日 · 中", pub=True, u="11/21 佐藤"),
    dict(t="なぜセキュリティを学ぶのか", id="sec-01", b="20261120-1", s="セキュリティ基礎 / 1", d="7:40", cc="日 · 中", pub=True, u="11/21 佐藤"),
    dict(t="社内システムの全体像（2026年版）", id="system-overview", b="20261102-3", s="（単発）", d="9:28", cc="日", pub=True, u="11/02 鈴木"),
]
ctx = dict(T=T, cards=cards, eps=eps, chapters=chapters, lines=lines, results=results, mine=mine, avids=avids)
pages = {
    "index.html": dict(title="学習一覧", nav="home"), "series.html": dict(title="セキュリティ基礎", nav="home"),
    "watch.html": dict(title="視聴", nav="home"), "watch-anon.html": dict(title="視聴（IDなし）", nav="home", anon=True),
    "search.html": dict(title="検索", q="多要素認証"), "my.html": dict(title="自分の学習", nav="my"),
    "id.html": dict(title="学習者ID", anon=True), "admin-videos.html": dict(title="動画", nav="videos"),
    "admin-edit.html": dict(title="動画の編集", nav="videos"), "admin-ingest.html": dict(title="取り込み結果", nav="ingest"),
    "fb-watch.html": dict(title="視聴（声を送る）", nav="home"), "fb-done.html": dict(title="視聴完了", nav="home"),
    "index-reco.html": dict(title="学習一覧（おすすめ）", nav="home"), "admin-voices.html": dict(title="学習者の声", nav="voices"),
    "admin-issue.html": dict(title="改善案件", nav="voices"), "admin-thanks.html": dict(title="届いた声", nav="voices"),
    "admin-reco.html": dict(title="おすすめ", nav="reco"),
}
for name, extra in pages.items():
    (out / name).write_text(env.get_template(name).render(**ctx, **extra), encoding="utf-8")
print("rendered", len(pages), "pages to", out)
