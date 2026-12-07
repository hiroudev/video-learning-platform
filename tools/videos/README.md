# 紹介動画・使い方ガイドの生成

サービスに載せる「紹介動画」と「使い方ガイド」を作るツールです。出力はすべて `build/videos/` に置かれ、リポジトリには入りません。

## 準備

- ナレーションには [AivisSpeech](https://aivis-project.com/) のエンジンを使います。起動しておき、別の場所で動かすときは `--tts http://ホスト:10101` を渡します。話者は環境変数 `VLP_TTS_SPEAKER` で変えられます。
- 合成した音声は `build/videos/audio-cache/` に保存されます。同じ文なら、次からはエンジンなしで作り直せます。
- 画面の撮影には Playwright を使います。Chrome があればそれを使い、なければ Playwright の Chromium を使います（`uv run --with playwright playwright install chromium`）。

## 使い方ガイド

```bash
# 架空のサンプル教材で撮る（公開リポジトリ用。実際の教材は映らない）
uv run --with playwright --with imageio-ffmpeg python tools/videos/make_guide.py --demo

# 実際の教材で撮る（社内の環境で）
uv run --with playwright --with imageio-ffmpeg python tools/videos/make_guide.py --live --data /srv/vlp/data
```

どちらの場合も、使い捨てのデータフォルダでサーバーを空いているポートに起動して撮影し、終わったら止めて消します。動いているサービスやそのデータは変更しません（`--live` はデータベースをコピーし、動画フォルダはリンクで参照します）。映る学習者「山田 花子（A10001）」は架空です。

`--live` は、公開中のシリーズで2回以上あるもの、単発の動画、検索の例の言葉を自動で選びます。紹介動画と使い方ガイドに設定した動画は選びません。選び直すときは JSON を渡します（書いたキーだけ置き換わります）。

```json
{
  "series": "シリーズのID",
  "first": "見終わった回として映す動画のID",
  "watch": "再生画面に映す動画のID（途中まで見た回）",
  "single": "途中まで見た単発の動画のID",
  "seek": 150,
  "search": "検索ボックスに入れる言葉",
  "feedback": "感想の例として入れる文"
}
```

```bash
uv run --with playwright --with imageio-ffmpeg python tools/videos/make_guide.py --live --data /srv/vlp/data --picks picks.json
```

データベースや動画フォルダが `DATA/app.db`、`DATA/media` 以外にあるときは `--db` と `--media` で指定します。

## 紹介動画

```bash
uv run --with playwright --with imageio-ffmpeg python tools/videos/make_intro.py
# 1場面だけ確認する: --only s3（音なし）、静止画で: --only s3 --stills 1,4.5
```

## サービスに載せる

どちらも `bundle/` まで作るので、そのまま取り込めます。

```bash
uv run python -m app ingest build/videos/guide/bundle
uv run python -m app ingest build/videos/intro/bundle
```

`bundle_rev` は既定で作成時刻（Unix 時間）なので、作り直すたびに公開中の版を置き換えます。取り込んだら、管理画面の「サイト設定」で紹介動画・使い方ガイドに選び、公開してください。
