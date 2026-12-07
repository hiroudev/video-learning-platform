# video-learning-platform

社内向けの動画学習サービスの基盤です。AI で制作した解説動画を中心に、補足の HTML 教材を添えて配信します。

- Python 3.12 / Flask + Jinja2（サーバー描画、ビルド工程なし）/ SQLite（WAL）
- nginx + gunicorn + systemd の1台構成。nginx なしの簡易起動もできます（127.0.0.1 のみ）
- 画面は日本語と簡体字中国語に対応
- 学習者は社員番号などの「学習者ID」を入力して名乗ります（パスワードなし、端末をまたいで進捗を共有）
- 動画は制作パイプラインが書き出す「公開用バンドル」を取り込みます（`publish.json` + `video.mp4` + `poster.jpg` + `manifest.json` [+ `zh-CN.json`]）

このリポジトリには動画・台本・字幕などの実データを含めません。実データ、DB、設定はすべてリポジトリの外のデータフォルダに置きます。

## はじめかた（開発）

```bash
uv sync                      # または: python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env         # VLP_DATA_DIR などをリポジトリの外に向ける
uv run python -m app init-db
uv run python -m app ingest <受け入れフォルダ>
uv run python -m app serve   # http://127.0.0.1:8000
uv run pytest
```

Windows（PowerShell）でも同じ手順で動きます（`cp` は `copy`）。本番の gunicorn と nginx は Linux 用です。

`serve` は 127.0.0.1 でだけ待ち受けます。管理画面は `/admin/`（`.env` の `VLP_ADMIN_PASSWORD`）。

## コマンド

| コマンド | 内容 |
|---|---|
| `python -m app init-db` | DB の作成とマイグレーション（`app/migrations/*.sql`） |
| `python -m app ingest PATH` | バンドル1つ、または PATH 直下のバンドル（`<dir>/publish.json` か `<dir>/out/publish/publish.json`）をすべて取り込む |
| `python -m app make-bundle --out DIR --video ... --poster ... --manifest ... --meta meta.json [--zh zh-CN.json]` | 手元のファイルからバンドルを作る（パイプラインを通っていない動画用） |
| `python -m app backup DEST` | SQLite のバックアップ API で整合したコピーを取る |
| `python -m app export FILE` / `import FILE` | 管理画面で入力したデータ（シリーズ、手入力の項目、並び順、公開状態、HTML 教材）の書き出し・読み込み。進捗は含まない |

## 取り込み（公開用バンドル）

仕様は `schemas/publish.schema.json` と `schemas/zh-CN.schema.json` です。取り込み時に次を検証し、1つでも外れたら登録しません（結果は管理画面の「取り込み結果」に出ます）。

- スキーマ、ファイルの過不足、全ファイルのサイズと sha256（コピー後のファイルで照合）
- `video.mp4` が H.264 + AAC、faststart、解像度、尺（publish.json・manifest と 0.5 秒以内）
- 字幕の最後が尺を超えないこと、章の開始シーンが manifest にあり順番どおりであること
- `zh-CN.json` の `source_build_id`、ID の過不足、`ja` が元の日本語と一致、かな・繁体字が残っていないこと

取り込み済みの `bundle_rev` 以下は何もしません。新規は「下書き」で登録し、管理画面で公開します。更新では公開状態と管理画面で手入力した項目（「手入力」表示）を保ちます。動画の尺が変わったときは学習者の再生位置を先頭に戻し、完了は残して「更新あり」を表示します。

日本語の字幕・文字起こし・検索は `transcript` から作ります。`transcript` のない古い manifest は、`subtitle_kind` が `speech` のときだけ `subtitle` で代用します。

## 紹介動画・使い方ガイド

学習者向けの紹介動画と使い方ガイドは `tools/videos/` のスクリプトで作ります。使い方ガイドは、架空のサンプル教材（`--demo`）でも、社内の実際の教材（`--live`）でも撮れます。手順は [tools/videos/README.md](tools/videos/README.md) を見てください。

## 配信と保護

- 動画・字幕・サムネイルの URL はアプリが公開状態を確かめ、本番では nginx の `X-Accel-Redirect`（`internal` の location）で配信します（`VLP_USE_X_ACCEL=1`）。メディアフォルダは直接公開しません。
- 管理画面は共通パスワード + `VLP_ADMIN_ALLOWED_NETWORKS` + CSRF。さらに HTTPS か、127.0.0.1 からの接続（SSH ポート転送）でだけ開けます。信頼できる LAN での試用に限り、`VLP_ADMIN_ALLOW_PLAIN_HTTP=1` で HTTP のままでも開けます（パスワードが暗号化されずに流れるため、本番では使わないでください）。
- 補足 HTML 教材は専用のホスト名（`VLP_MATERIAL_ORIGIN`）から、署名つき・期限つきの URL で配信し、`sandbox="allow-scripts"`（allow-same-origin なし）の iframe で表示します。専用ホスト名がない間は、同じホストから JavaScript を無効にして配信します。
- 学習者の識別は本人確認ではありません。進捗は自己学習の目安にだけ使ってください。

本番構成の例は `deploy/`（nginx、systemd）にあります。

## 画面デザイン

`docs/design/mock/` に架空の内容で作ったモックがあります（`docs/design/mock_src/build.py` で生成）。

### 改行の確認

ボタン・バッジ・アイコン付きラベルは途中で改行させず、日本語は文節で折り返します（`app.css` の冒頭）。
中国語 UI の中の日本語（動画タイトルなど）はテンプレートの `|ja` フィルタで `lang="ja"` を付けます。
画面を変えたら、起動中のサイトに対して次を実行し、何も出力されないことを確認してください。

```bash
VLP_ADMIN_PASSWORD=... uv run --with playwright python tools/check_layout.py http://localhost:8000
```

## ライセンス

MIT License（[LICENSE](LICENSE)）。同梱の Noto Sans JP / SC フォントは SIL Open Font License 1.1 です（各フォントフォルダの `OFL.txt`）。
