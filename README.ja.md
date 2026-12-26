# queria

[English](https://github.com/queria-io/queria-cli/blob/main/README.md) | 日本語

Query Japanese open data on [Queria](https://data.queria.io) from the terminal and Python.

[Queria](https://data.queria.io) が公開する日本のオープンデータ（e-Stat、国土数値情報、EDINET、気象庁ほか）のクライアントです。ターミナルと Python から探索でき、自分のデータセットを作成・管理することもできます。データは DuckLake 形式か Iceberg 形式で公開されており、計算はすべて手元の DuckDB で行われます。

## インストール

```bash
uvx queria list          # インストール不要で実行
pip install queria       # または通常インストール
```

Python 3.11+ が必要です。

## 使い方

```bash
queria list                              # データセット一覧
queria search 人口                        # データセット・テーブル・カラムの横断検索
queria search --col 町丁目 --col 人口       # 両方の列を持つテーブル
queria info e_stat                       # メタデータ（ライセンス・出典など）
queria schema e_stat                     # テーブル一覧
queria columns e_stat mart_population    # カラム一覧
queria summarize zipcode.main.zipcodes   # カラム統計（全件スキャン）
queria sql "SELECT * FROM zipcode.main.zipcodes LIMIT 10"
queria sql "SELECT * FROM zipcode.main.zipcodes" --out zipcodes.parquet
```

テーブルは `<dataset>.<schema>.<table>` で参照します。参照したデータセットは自動的に ATTACH されます。

## データセットを公開する

データセットは [fdl](https://fdl.queria.io) で作るバージョンです（`fdl commit` と `fdl push`）。説明は `tabledoc.yml` とテーブルごとの `<テーブル>.tabledoc.yml` に書き、[tabledoc](https://tabledoc.queria.io) でバージョンに入れます。

```bash
queria dataset create my-dataset                             # 登録する（--public を付けないと非公開）
queria dataset clone my-dataset .fdl/work.sqlite             # 作業用カタログを作り、テーブルを書き込む
tabledoc load --ducklake .fdl/work.sqlite --out build/assets # 説明を検査して _tabledoc スキーマに書く
fdl commit .fdl/work.sqlite --assets build/assets -m "Build" && fdl push .fdl/work.sqlite
```

手順の全体は[データを公開する](https://docs.queria.io/publish)を参照してください。

### 識別子を点検する

コードの列に識別子（`entity: jp.city`）を付けると、ほかの人が自分のテーブルと結合できます。`queria dataset lint` は、識別子の無いコードの列を一覧にします。

```bash
queria dataset lint                              # ここにある *.tabledoc.yml を読む
queria dataset lint --ducklake .fdl/work.sqlite  # 値の形も調べる
```

コードの名前と形は [queria-io/vocabulary](https://github.com/queria-io/vocabulary) から読みます。独自のルールは、`tabledoc.yml` の隣の `queria-lint.yml` に書きます。

```yaml
rules:
  - columns: [mcd, "*_mcd"]
    entity: jp.city
    pattern: "[0-9]{5}"
ignore:
  - accidents.prefecture_code   # 警察の番号は都道府県コードと違う
```

`columns` は列の名前、`titles` は列の題の末尾です。独自のルールを先に当てます。データセットを Queria に公開するときは、語彙にある識別子のほかに、アカウント独自の識別子を `<アカウント名>.<名前>`（アカウント名が `acme` なら `acme.customer`）の形で使えます。`--strict` を付けると、見つかったときに終了コード 1 で終わります。

同じ意味とルールをアカウントのどのリポジトリでも使うには、`entities.yml` に 1 回だけ書きます。書き方は [entities/jp.yml](https://github.com/queria-io/vocabulary/blob/main/entities/jp.yml) と同じで、列の名前を書く `columns` が加わります。

```yaml
- name: acme.customer
  title: { ja: 顧客, en: Customer }
  aliases: [顧客番号]
  columns: [customer_id, "*_customer_id"]
  forms:
    - pattern: "C[0-9]{6}"
- name: jp.city        # 共通の語彙の識別子に書けるのは columns だけ
  columns: [mcd]
```

```bash
queria vocabulary push   # データセット acme/vocabulary として公開する。初めて作るときは非公開
```

各リポジトリの `queria-lint.yml` には `vocabulary: acme` と書きます。`queria-lint.yml` にあるルールは、これより先に使います。

## API トークン

トークンなしでも使えますが、レートリミットがあります。ブラウザでログインするとトークン（有効期限 90 日）が発行され、上限が上がります:

```bash
queria login                    # ブラウザが開いて承認するだけ
queria login --no-browser       # SSH などでは表示されたコードを貼り付け
queria logout                   # 保存済みトークンを削除
```

CI など向けには [https://queria.io/profile/api-keys](https://queria.io/profile/api-keys) で手動発行したトークンも登録できます:

```bash
queria auth set-token <token>   # ~/.config/queria/config.toml に保存
queria auth status              # 確認
```

`--token` オプションや環境変数 `QUERIA_TOKEN` でも指定できます（この順で優先）。

`QUERIA_TOKEN` を**空の値**にすると、保存済みトークンを無視して匿名でアクセスします。CI やコンテナ、共有マシンで「この実行はトークンを使わない」と明示したいときに使います。

## Python API

```python
import queria

# 何が公開されていて、何が入っているか
queria.list_datasets()
queria.search("人口")
queria.search({"col": ["町丁目", "人口"], "has": ["location"]})
queria.tables("calendar")
queria.columns("calendar", "day")

# データそのもの
with queria.connect() as conn:
    conn.sql("SELECT * FROM calendar.calendar.day LIMIT 10").show()
```

## エージェントスキル

CLI に同梱のエージェントスキルをインストールします。コーディングエージェントに、CLI でのデータの探し方と引き方を教えます:

```bash
queria skills list                   # CLI に同梱のスキルの一覧
queria skills install                # このプロジェクトに導入
queria skills install --global       # このマシンの全プロジェクトに導入
```

書き込み先は Codex・Cursor・OpenCode などが読む `.agents/skills` と、Claude Code が設定されている環境では `.claude/skills` です。自分で書き換えたスキルは `--force` なしには置き換えません。スキルはインストール中の CLI のバージョンに合わせてあるので、CLI を更新したら `skills install` をもう一度実行します。CLI によらない分析のスキルは [queria-io/skills](https://github.com/queria-io/skills) で配布しています。

## MCP サーバー

Queria の MCP サーバーは `https://mcp.queria.io/hub` で動いています。MCP クライアントにこの URL を登録すれば、インストールは要りません。設定のしかた: https://docs.queria.io/mcp

## テレメトリ

改善のため、匿名の利用データ(コマンド名・成否・バージョン・対象データセット名)を収集します。ファイルパス・個人情報は送信しません。実行した SQL は、端末で一度だけ聞かれたときに送ると答えた場合だけ送ります（あとから `queria telemetry enable --sql` / `disable --sql` で変えられます）。すべて止めるには次のいずれかでオプトアウトできます:

```bash
queria telemetry disable        # 設定ファイルに保存
export DO_NOT_TRACK=1           # 標準の環境変数
export QUERIA_NO_TELEMETRY=1
```

詳細: https://docs.queria.io/telemetry

### 自分のトラフィックを利用実績から外す

Queria 本体や、Queria に公開しているデータセットの開発をしているなら、そのマシンの
所属を一度設定しておくと、以降のリクエストがすべてそれを名乗ります:

```bash
export QUERIA_AFFILIATION=internal   # 設定ファイルなら affiliation = "internal"
```

User-Agent に載る (`queria-cli/0.21.0 (aff=internal)`) ので、ビルド・CI・開発機を
データの利用者と区別できます。データセットのビルドは、誰も何も設定しなくても
`queria-build` として名乗ります。

これは計測にのみ使います。リクエストで何ができるかも、レート制限も変わりません。

## ドキュメント

ドキュメントは端末から読めるので、エージェントにブラウザは要りません:

```bash
queria docs list                     # 全ページと、`docs show` に渡す名前
queria docs show reference/cli       # 1 ページを Markdown で表示
queria docs show reference/cli --lang ja
```

ページは docs.queria.io から取得してキャッシュするため、接続を失った実行でも最後に読んだ内容は表示できます。

同じ内容をブラウザで: https://docs.queria.io/

エージェント向けに機械可読な形式でも配信しています:

- [llms.txt](https://docs.queria.io/llms.txt) — ページ索引 / [llms-full.txt](https://docs.queria.io/llms-full.txt) — 全ページ連結
- 任意のページパスに `.md` を付けると生 Markdown を取得できます（例: [/reference/cli.md](https://docs.queria.io/reference/cli.md)）

## ソースと issue

PyPI で配布する各リリースにはソースがそのまま含まれているので、手元で動くものを読んで監査できます。開発自体は非公開リポジトリで行っており、このリポジトリは README・変更履歴・issue トラッカーを置く場所で、プルリクエストは受け付けていません。

バグ報告・機能要望は [issue](https://github.com/queria-io/queria-cli/issues) でお寄せください。

## License

MIT
