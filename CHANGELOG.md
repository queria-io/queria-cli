# CHANGELOG

<!-- version list -->

## v0.77.1 (2027-01-02)

### Bug Fixes

- Read versions numbered by name in the version list
  ([#65](https://github.com/queria-io/queria-cli/pull/65),
  [`b99e40b`](https://github.com/queria-io/queria-cli/commit/b99e40bf8473acf8e87265e608c2bc568cca27a7))


## v0.77.0 (2027-01-02)

### Bug Fixes

- Show FDL gateway publishing steps after dataset creation
  ([#64](https://github.com/queria-io/queria-cli/pull/64),
  [`43aa70b`](https://github.com/queria-io/queria-cli/commit/43aa70b6eeb2156df5fae1ac3fcd125e31a1b53f))

### Features

- Register Queria login as an FDL credential process
  ([#64](https://github.com/queria-io/queria-cli/pull/64),
  [`43aa70b`](https://github.com/queria-io/queria-cli/commit/43aa70b6eeb2156df5fae1ac3fcd125e31a1b53f))


## v0.76.4 (2027-01-02)

### Bug Fixes

- Stop sending SQL text and errors in CLI telemetry
  ([#63](https://github.com/queria-io/queria-cli/pull/63),
  [`5225d2a`](https://github.com/queria-io/queria-cli/commit/5225d2a834589d56de08edaba0e0b272753c5b20))


## v0.76.3 (2027-01-01)

### Bug Fixes

- **sql**: Keep local file paths out of the SQL log and write --out with a trailing semicolon
  ([#62](https://github.com/queria-io/queria-cli/pull/62),
  [`4c7054d`](https://github.com/queria-io/queria-cli/commit/4c7054d2b6e347d496345ab8a748c007929db139))


## v0.76.2 (2026-12-31)

### Bug Fixes

- Use the renamed ontology repository for lint rules
  ([#60](https://github.com/queria-io/queria-cli/pull/60),
  [`06db911`](https://github.com/queria-io/queria-cli/commit/06db911651a7e378bd8fe411a091672a33af53d2))


## v0.76.1 (2026-12-31)

### Bug Fixes

- **fdl**: Stay below fdl-cli 0.51 and run it as FDL v2
  ([#61](https://github.com/queria-io/queria-cli/pull/61),
  [`69da179`](https://github.com/queria-io/queria-cli/commit/69da179bd8a50fb5706f975efb319225932a2c57))


## v0.76.0 (2026-12-29)

### Bug Fixes

- **deps**: Stay on fdl-cli below 2 ([#58](https://github.com/queria-io/queria-cli/pull/58),
  [`d7b84cb`](https://github.com/queria-io/queria-cli/commit/d7b84cb2f22abc79e93774f239c51511f9ddf776))

### Features

- Prepare for FDL 2.0 ([#58](https://github.com/queria-io/queria-cli/pull/58),
  [`d7b84cb`](https://github.com/queria-io/queria-cli/commit/d7b84cb2f22abc79e93774f239c51511f9ddf776))

- **lint**: Read FDL v2 descriptions and the entities a dataset defines
  ([`d69856d`](https://github.com/queria-io/queria-cli/commit/d69856d2c2b9b76b8c2e74de988575a70b42fb25))

- **lint**: Read the definitions that the lock file of FDL 2.0 pins
  ([#58](https://github.com/queria-io/queria-cli/pull/58),
  [`d7b84cb`](https://github.com/queria-io/queria-cli/commit/d7b84cb2f22abc79e93774f239c51511f9ddf776))


## v0.75.0 (2026-12-27)

### Documentation

- Name FLOPS Inc. as the copyright holder and author
  ([`c673572`](https://github.com/queria-io/queria-cli/commit/c673572f7ddc547e2ccbfe44716f617f8f086839))

### Features

- Explain datasets that do not allow downloads
  ([`15fd044`](https://github.com/queria-io/queria-cli/commit/15fd044ce4e329dc121d5292e3563f7cf393ceb3))


## v0.74.0 (2026-12-27)

### Features

- Add queria fdl to push and publish with FDL v2
  ([#53](https://github.com/queria-io/queria-cli/pull/53),
  [`6ba71f2`](https://github.com/queria-io/queria-cli/commit/6ba71f273e52536dcbc47516258919c0a9d5532c))

- **dataset**: Add lint to find code columns without an entity
  ([`1d28b75`](https://github.com/queria-io/queria-cli/commit/1d28b75697e9cf6ff701f4f34b370b74d9905447))

- **lint**: Accept an account's own entities
  ([`45d2e84`](https://github.com/queria-io/queria-cli/commit/45d2e84cf3c5be5f10a63e11235b576afd2cd58a))

- **vocabulary**: Publish an account's own entities and read them in dataset lint
  ([`5681832`](https://github.com/queria-io/queria-cli/commit/5681832cb2c8859606c14aa9febaafcd6d296806))


## v0.73.1 (2026-12-26)

### Bug Fixes

- Print the right column when names differ only in case, and stop queries at the timeout
  ([#51](https://github.com/queria-io/queria-cli/pull/51),
  [`6d10bd6`](https://github.com/queria-io/queria-cli/commit/6d10bd61781afbd6a204e8092f277fceb1539518))


## v0.73.0 (2026-12-25)


## v0.72.1 (2026-12-25)

### Bug Fixes

- **login**: Log in at the deployment QUERIA_API_URL points to
  ([`653d010`](https://github.com/queria-io/queria-cli/commit/653d0108c54649a754070461c6bd99fd741a6dc2))


## v0.72.0 (2026-12-25)

### Bug Fixes

- Print the catalog's error from queria sql instead of a traceback
  ([`0b3a7f0`](https://github.com/queria-io/queria-cli/commit/0b3a7f001e9048f83be2063dfa33ed27a7d1c6ef))

### Chores

- **deps**: Bump the minor-and-patch group across 1 directory with 3 updates
  ([`f834e4e`](https://github.com/queria-io/queria-cli/commit/f834e4e7863098cabee7bfb11ce7e9a8a395edc7))

### Documentation

- Rewrite the English README in plain wording
  ([`d7b867c`](https://github.com/queria-io/queria-cli/commit/d7b867ce169dc3e670ae30c2c3c94db754b53ce8))

### Features

- Read datasets published as Iceberg REST catalogs
  ([`10400e3`](https://github.com/queria-io/queria-cli/commit/10400e3d6caef976842ab20a202858aeb584dc72))

- Remove the dataset issue, star, follow, report comment and chat commands
  ([`db314af`](https://github.com/queria-io/queria-cli/commit/db314af6df2c420d288a860b3c5545d78337ea16))

### Refactoring

- **report**: Stop uploading og.webp next to the Markdown
  ([`0ef6dbe`](https://github.com/queria-io/queria-cli/commit/0ef6dbe16d5b522c21ff1b3dbaab4991c3868362))


## v0.71.0 (2026-12-18)

### Features

- **schema**: List every dataset's tables when the dataset is omitted
  ([`43c03bd`](https://github.com/queria-io/queria-cli/commit/43c03bd98d5fea02557c25d611a9f166b9bd0c15))

### Refactoring

- **skills**: Keep the bundled skills in the skills package
  ([`fbf6414`](https://github.com/queria-io/queria-cli/commit/fbf6414740a99a9baa0f8090018829101567fe97))


## v0.70.0 (2026-12-14)

### Features

- **skills**: Ship the CLI skill with the package instead of downloading it
  ([`b6abc02`](https://github.com/queria-io/queria-cli/commit/b6abc02420449fdb9f5857b45a314e89446ba0af))


## v0.69.1 (2026-12-14)

### Bug Fixes

- **sql**: Print geometries as WKT and zoned timestamps as text
  ([`f73f8b4`](https://github.com/queria-io/queria-cli/commit/f73f8b444fb500a1e947a3cfc61b0c7f790074f3))


## v0.69.0 (2026-12-13)

### Features

- **schema**: Show one table when a table name is given
  ([`2e5a894`](https://github.com/queria-io/queria-cli/commit/2e5a894b0d33888c7ee3c913b3ba81a1c812fc5e))


## v0.68.0 (2026-12-13)

### Features

- Remove the org command
  ([`dd2b3ac`](https://github.com/queria-io/queria-cli/commit/dd2b3ac2b4cc03efc5f064be8c25ad75e73a8d81))


## v0.67.1 (2026-12-13)

### Bug Fixes

- Read data files from the dataset's tables/ folder
  ([`2bd0908`](https://github.com/queria-io/queria-cli/commit/2bd090879813c847202e8c07ebc27ed897c44eff))


## v0.67.0 (2026-12-10)

### Bug Fixes

- **sql**: Stop with a one-line message when reading the data times out
  ([`35cba5e`](https://github.com/queria-io/queria-cli/commit/35cba5e5ff1f69b66fcc8279e2a6cf64a8626adf))

### Chores

- Add the source of the CLI
  ([`b5b1fb9`](https://github.com/queria-io/queria-cli/commit/b5b1fb92f1509a19be22363f4902dedf5ca846e0))

- **deps**: Bump duckdb from 1.5.5 to 1.5.6
  ([`d6c1c8a`](https://github.com/queria-io/queria-cli/commit/d6c1c8a8cabc7f345b33d74e1294d48254234189))

- **deps**: Bump the minor-and-patch group with 3 updates
  ([`824c2d7`](https://github.com/queria-io/queria-cli/commit/824c2d7e0a76350d2b714032c8a0711214ecc18b))

### Documentation

- Point to the MCP server at mcp.queria.io/hub
  ([`3a39616`](https://github.com/queria-io/queria-cli/commit/3a39616cc06a3a0533bfa62c0ea76cab18852a3b))

- Sync for v0.66.0
  ([`fef42d9`](https://github.com/queria-io/queria-cli/commit/fef42d9f2704ba30c21778cda1f6ef7d738aa860))

### Features

- **login**: Use PKCE so a stolen login code cannot be exchanged
  ([`f2d3fc1`](https://github.com/queria-io/queria-cli/commit/f2d3fc1a3b74e786f32beafd579aafafd3aee379))

### Testing

- Dump the stack of a test that hangs for a minute
  ([`90e386d`](https://github.com/queria-io/queria-cli/commit/90e386dadd543fd25e0330e74e56a2ff36304b1b))

- Flush before waiting so the closed-pipe tests do not hang on Python 3.14
  ([`337915d`](https://github.com/queria-io/queria-cli/commit/337915d9a7e9badd7c8ebde33fa6bc58878d4de2))

- Read the renamed gsi table in the live tests
  ([`81ee834`](https://github.com/queria-io/queria-cli/commit/81ee83449984eb4d78767a80d56f85a23069d292))


## v0.66.0 (2026-11-26)

### Bug Fixes

- Report a failed range lookup in queria columns, and list a view's measured columns

- Search の条件で 1 つの文字列と空の値を正しく扱う

### Chores

- 使っていない import を削除

### Features

- Info にデータセットのリポジトリを出す

- Queria columns でテーブルを指定したとき列ごとの値の範囲を表示する

- Search に --value を追加し、値で表を絞り込めるようにする

- Search の条件を JSON で送る

- Search の条件を画面の検索と同じ修飾子で書く

- Show each column's range in `queria columns <dataset> <table>`

- Show the dataset's repository in info


## v0.65.1 (2026-11-23)

### Bug Fixes

- Attach a dependency's metadata.db by its fixed name

- Require fdl-cli 0.38 for versions without a metadata path


## v0.65.0 (2026-11-23)

### Bug Fixes

- 前の名前の宣言をテーブルが無くても見分け、entity は文字列のときだけ置く

### Features

- Info・tables・columns の名前を tabledoc にそろえる


## v0.64.0 (2026-11-23)

### Documentation

- Publish steps use tabledoc.yml, _tabledoc and fdl commit --assets

- Publish steps use tabledoc.yml, _tabledoc and fdl commit --assets

### Features

- Drop duplicate commands and give each option one spelling

- Drop duplicate commands and give each option one spelling

- 重なっていたコマンドを削除し、引数の形を 1 つにそろえる

### Testing

- Check that the removed commands are refused

- 削除したコマンドが拒否されることを確認する

### Breaking Changes

- Queria create, edit and delete are only under queria dataset; queria dataset view, the page alias
  and the top-level comment are removed (queria info and queria report comment remain); dataset edit
  takes --public or


## v0.63.0 (2026-11-23)

### Bug Fixes

- 古いバージョンの指定で、空の @・ローカルのカタログ・無いデータセットを正しく伝える

### Features

- --datasets 'name@<version ID or tag>' と attach(version=) で古いバージョンを読む

- Queria metadata・validate・compile を削除する

- Report create/edit が本文の画像を送り、GitHub Actions では OIDC でトークンを取る

- ビューが読む他のデータセットを tables.json の dependencies が固定したバージョンで ATTACH する


## v0.62.0 (2026-11-16)

### Bug Fixes

- Metadata unpack が pack の前のビルドのバージョンを pack の通る形で書き戻す

### Refactoring

- Spec_version 付きの dataset.yml（最初の書式）の検査と組み立てを削除する


## v0.61.0 (2026-11-16)

### Features

- Queria metadata pack・unpack・validate を追加し、queria export を削除する

- データファイルを data.queria.io の tables/ から読む


## v0.60.0 (2026-11-15)

### Bug Fixes

- Read issues of a public dataset without a token and follow the pages

- ブランチが無い変更リクエストの branch を None の文字列にしない

### Features

- Add queria dataset issue to report problems in a dataset

- Dataset fork と request create --head でフォークから変更リクエストを出せるようにする

- Dataset request merge がマージの競合の一覧を出す

- Queria dataset issue でデータセットのイシューを扱う


## v0.59.0 (2026-11-15)

### Bug Fixes

- Data.queria.io のデータファイルを data/ から読む

- Data.queria.io のメタデータの新しい名前 metadata.db から data/ を求める

### Build System

- Fdl-cli 0.28.0 を必須にする

### Features

- Queria dataset clone を追加


## v0.58.0 (2026-11-15)

### Features

- Queria edit --archive / --unarchive でデータセットをアーカイブできるようにする


## v0.57.0 (2026-11-14)

### Bug Fixes

- **cli**: Dataset share のヘルプを handle での共有に合わせる

- **cli**: Say datasets can be shared with any Queria user in share help

### Features

- Dataset share add で admin を指定でき、dataset list --shared で共有されたデータセットを出す

- Dataset share add で admin を指定でき、dataset list --shared で共有されたデータセットを出す

- **chat**: 同じレポートの保存は 1 回だけ表示し、ツールの失敗を出す


## v0.56.0 (2026-11-14)

### Bug Fixes

- **chat**: Queria chat のレビューの指摘を直す

- **views**: View が出す revision を応答の revision にする

### Features

- **chat**: Queria chat で queria.io の AI チャットを使う

- **chat**: Queria chat で queria.io の AI チャットを使う


## v0.55.0 (2026-11-13)

### Features

- Queria org と queria auth refresh --scopes accounts:admin を追加する

- Queria report/dataset share と transfer を追加

- Queria star・follow・comment を追加する

- 地図・ダッシュボード・データセットの変更リクエストとバージョンを CLI で扱う


## v0.54.1 (2026-11-13)

### Bug Fixes

- **validate**: 非公開のデータセットの前のバージョンをトークン付きで読む

### Refactoring

- Push 時代の secret 引数と retry 引数を消す


## v0.54.0 (2026-11-12)

### Features

- **login**: 端末 ID を送り、同じ端末の前のトークンだけを置き換える


## v0.53.0 (2026-11-11)

### Bug Fixes

- **manage**: Point create at fdl checkout and cover create and delete again

### Features

- Remove the commands that write a dataset's storage directly

- データセットのストレージに直接書くコマンドを外す


## v0.52.0 (2026-11-10)

### Features

- Fdl 形式のデータセットを queria validate で検査する

- **dataset**: Depends_on で他のデータセットのテーブルを書けるようにする


## v0.51.1 (2026-11-08)

### Bug Fixes

- Quote the credential_process command so paths with spaces work


## v0.51.0 (2026-11-08)

### Bug Fixes

- Keep QUERIA_EXTRA_HEADERS off cross-host redirects and refuse duplicate or transport headers

- QUERIA_EXTRA_HEADERS を別ホストへのリダイレクトに付けず、重複と転送用ヘッダーを拒否する

- Validate QUERIA_EXTRA_HEADERS before sending and keep our own headers

### Build System

- **deps**: Bump the minor-and-patch group across 1 directory with 3 updates

### Features

- Add request headers from QUERIA_EXTRA_HEADERS

- Send a Cloudflare Access service token from QUERIA_ACCESS_CLIENT_ID/SECRET


## v0.50.0 (2026-11-07)

### Bug Fixes

- Validate QUERIA_EXTRA_HEADERS before sending and keep our own headers

### Documentation

- MCP サーバーの URL を https://mcp.queria.io にする

### Features

- Add request headers from QUERIA_EXTRA_HEADERS

- QUERIA_EXTRA_HEADERS でリクエストにヘッダーを追加する

- Send a Cloudflare Access service token from QUERIA_ACCESS_CLIENT_ID/SECRET


## v0.49.0 (2026-11-06)

### Features

- Accept attachments and asset columns in the dataset declaration

### Refactoring

- Drop attachments from the declaration schema


## v0.48.0 (2026-11-04)

### Features

- Push とクエリの間に、いまの段階と経過時間を出す


## v0.47.1 (2026-11-04)

### Bug Fixes

- 別のデータベースに置いた dbt のモデルを系譜に入れない

- 別のデータベースのモデルを通る系譜をたどる


## v0.47.0 (2026-11-03)

### Bug Fixes

- Name a non-default storage in the fdl helper command

- **push**: Check main against the pulled version before touching storage

### Features

- Push and pull by FDL version instead of the catalog's ETag

- Push・pull を FDL のバージョンで判定し、queria login を fdl の credential helper にする

- Register queria as fdl's credential helper at login


## v0.46.0 (2026-11-03)

### Features

- Call /api/reports and read the report key

- Rename the page command to report


## v0.45.1 (2026-11-01)

### Bug Fixes

- 登記所備付地図データ利用規約をライセンス一覧に足す


## v0.45.0 (2026-11-01)

### Bug Fixes

- 町字IDの別名を写し、--key の並びと検索の説明を語彙にそろえる

- 町字の別名から大字を外す

- 語彙に無い entity のテストの例を ward にし、検索の説明の例を町丁目にそろえる

- **fdl**: Address review findings on versions and push

- **fdl**: Do not read a ref the store will not HEAD as an unborn branch

### Build System

- Depend on fdl, the new name of the package

- Depend on fdl-cli from PyPI

- Take fdl from its main branch until it is on PyPI

### Features

- 語彙を写し直し、キーに町字（town）を足す

- **fdl**: Mark versions past retention as expired on push

- **push**: Upload each push as an FDL version and publish it

### Refactoring

- Drop the fdl compatibility names from queria run

- Use the fdl package instead of a copy of it

- **fdl**: Move the catalog into a package that knows nothing about Queria


## v0.44.0 (2026-10-29)

### Bug Fixes

- **telemetry**: Keep comments out of the error, never drop an event on bad UTF-8

- **telemetry**: Keep comments, quoted file names and local paths out of the SQL log

### Features

- **telemetry**: Send the SQL queria sql runs, opt-in


## v0.43.0 (2026-10-27)

### Chores

- Drop the MCP tools from the docs to keep in sync, and a stray blank line

### Features

- **mcp**: Remove the stdio MCP server

### Breaking Changes

- **mcp**: `queria mcp` and `pip install 'queria[mcp]'` no longer exist. Use the remote MCP server
  at https://queria.io/mcp (setup: https://docs.queria.io/en/mcp).


## v0.42.2 (2026-10-27)

### Bug Fixes

- **sync**: Push only over the catalog the build pulled, so a publish made during a long build is not replaced

- **sync**: Keep the pulled ETag on a failed pull, and send storage the ETag in Queria's form


## v0.42.1 (2026-10-27)

### Bug Fixes

- **push**: Move rows held inline out to Parquet on every push, and refuse to publish a catalog that still holds them

- **push**: Leave the inline tables out of the published catalog, so DuckDB 2.0 can read it

- **push**: Clean up with refreshed credentials and start the conversion from a fresh file


## v0.42.0 (2026-10-26)

### Bug Fixes

- **push**: Tell a source's schema and case apart when deciding which tables to drop

- Refresh credentials for every statistics read and remove stale files of statistics that could not be built

- Leave geometry columns out of the statistics

### Features

- **push**: Drop tables the dbt project no longer builds from the catalog

- Write table statistics on push so the browser need not read every row


## v0.41.0 (2026-10-25)

### Bug Fixes

- **catalog**: Name every catalog request by who is asking

- **catalog**: Say Pro is needed when a premium dataset cannot be opened

- **cli**: Encode the api path, refuse a body on GET and read --input like --file

- **cli**: Read queria api flags as gh api does, and filter dataset list on the server

- **core**: Compare attached URLs without the premium grant

- **mcp**: Tell an empty result from rows that match no boundary in show_sql

### Features

- **cli**: Add page list/open, dataset, plan and api commands

- **mcp**: Add show_sql, which opens the result and its map in the browser

### Performance Improvements

- **mcp**: Narrow the boundaries to the result's codes before show_sql joins them


## v0.40.0 (2026-10-25)

### Bug Fixes

- **sql**: Cover --out csv/parquet, SHOW TABLES and pg_catalog in the catalog-view note

- **sql**: Explain an empty answer from DuckDB's catalog views

### Documentation

- 例の暦の表名を calendar.calendar.day にする

### Features

- **search**: Show each table's period and keys, and name the local MCP

### Testing

- **sql**: Cover the catalog-view note on the --out json path


## v0.39.2 (2026-10-24)

### Bug Fixes

- **push**: Ask Queria to check the declarations before the catalog is replaced


## v0.39.1 (2026-10-24)

### Bug Fixes

- **push**: Keep a refused secret or renewal from failing the push

- **push**: Read the tables' areas and periods with the storage credentials


## v0.39.0 (2026-10-24)

### Features

- **dataset**: Declare the themes a dataset or table belongs to, checked against the vocabulary


## v0.38.0 (2026-10-24)

### Bug Fixes

- **dataset**: Read an unquoted dataset temporal_coverage as text like a table's

### Features

- **dataset**: Write the period each table covers from its year, month or date column


## v0.37.1 (2026-10-24)

### Bug Fixes

- **api**: Retry lookups, minting and publishing after a 5xx or a timeout

- **dbt**: Keep a dbt build's S3 secret alive with a dbt-duckdb plugin


## v0.37.0 (2026-10-24)

### Bug Fixes

- **dataset**: Restore the leading zero of integer area codes and warn instead of failing on an
  unreadable column

### Features

- **dataset**: Write the areas each published table covers as spatial_coverage


## v0.36.0 (2026-10-24)

### Bug Fixes

- **cli**: ドット区切りの名前を一段ずつ確かめ、当たらない名前で全カラムを返さない

### Features

- **cli**: Columns・info・schema が SQL と同じドット区切りの名前を受け付ける


## v0.35.2 (2026-10-24)

### Bug Fixes

- **lake**: Always call the flush instead of counting inline rows first

- **lake**: Flush rows older versions left inline when expiring


## v0.35.1 (2026-10-24)

### Bug Fixes

- Accept any case and spacing around `as` in --datasets


## v0.35.0 (2026-10-24)

### Features

- Name an attached dataset something else with `as`


## v0.34.2 (2026-10-24)

### Bug Fixes

- **push**: Also check the catalog after a 412, and record its hash on put()


## v0.34.1 (2026-10-24)

### Bug Fixes

- **push**: Check the catalog after any failed write but 412, not only a 5xx

- **push**: Publish a catalog that storage stored behind a 5xx


## v0.34.0 (2026-10-23)

### Features

- **dataset**: テーブルに primary_key を宣言し、実データで一意と非 NULL を確かめる


## v0.33.1 (2026-10-23)

### Bug Fixes

- **push**: Publish the catalog with 16 KiB blocks


## v0.33.0 (2026-10-23)

### Features

- **dataset**: 語彙を queria-io/vocabulary の写しに替え、semantic の検査を足す


## v0.32.0 (2026-10-23)

### Bug Fixes

- **lake**: Count a version as a build, not a snapshot

### Features

- **lake**: Count kept history in versions with --keep-versions

- **lake**: Keep no history by default when pushing


## v0.31.0 (2026-10-23)

### Bug Fixes

- **page**: Take the folder name for a bare index.md and confirm deletes interactively

### Features

- **page**: Add queria page commands and MCP page tools

- **page**: Read public pages without an API token

### Testing

- **page**: Drop unused noqa directives


## v0.30.0 (2026-10-23)

### Features

- **publish**: Write 10 rows per table preview instead of 100


## v0.29.0 (2026-10-18)

### Features

- **dataset**: Export dataset.json as DCAT JSON-LD for DCAT-GoJ


## v0.28.0 (2026-10-18)

### Features

- **dataset**: Add title_kana, issued and local government codes for DCAT-GoJ


## v0.27.0 (2026-10-03)

### Bug Fixes

- **cli**: Search の引数不足を fail() で止め、MCP の同じ経路にテストを足す

### Documentation

- **readme**: 宣言の例から語彙に無い entity 名を外す

### Features

- **catalog**: Search で列の条件・キー・位置情報を指定できるようにする

- **dataset**: Semantic.name の entity 語彙を置き、語彙に無い名前を警告する


## v0.26.0 (2026-10-03)

### Chores

- **tools**: Rotate の読み戻しで spatial を読み込む

### Features

- **dataset**: ライセンスのレジストリに CDLA-Permissive-2.0・Apache-2.0・CC-BY-2.0・CC-BY-3.0 を足す


## v0.25.3 (2026-09-22)

### Bug Fixes

- **lake**: 曖昧さの解消で案内する <handle>/<name> を lake のコマンドが受け取る


## v0.25.2 (2026-09-21)

### Bug Fixes

- **lake**: トークンが無いときの pull のエラーで、原因を先に言う


## v0.25.1 (2026-09-21)

### Bug Fixes

- どのハンドルのデータセットかをサーバーに聞いてから attach する

- レビュー指摘を直す（エラー経路・同名衝突・本番条件の検証）

- 同じデータセットの別表記を冪等にする

- 存在しない detach を案内せず、最初の表記を残す


## v0.25.0 (2026-09-16)

### Bug Fixes

- **skills**: 読めないファイルと空ディレクトリが --force を止めないようにする

### Documentation

- **readme**: エージェントスキルの導入を載せる

### Features

- **skills**: 公式スキルをエージェントの置き場に書き込む queria skills を足す


## v0.24.1 (2026-09-15)

### Bug Fixes

- **secret**: 認証情報の発行が一度失敗しただけでビルドを終わらせない


## v0.24.0 (2026-09-14)

### Bug Fixes

- **s3**: 一時的な失敗でリクエストを送り直す

- **s3**: 分割アップロードの公開が返す答えを取りこぼさない

- **s3**: 断られた認証情報を取り直してから送り直す

- **s3**: 署名エラーとして断られた認証情報も取り直す

### Chores

- **tools**: プローブに handle 付きでデータセットを渡せるようにする

- **tools**: 凍結されたデータセットにプローブを向けたら理由を言う

- **tools**: 分割アップロードの条件をストレージ自身に聞く

### Features

- **lake**: 公開するカタログの DuckLake 形式を push 直前に検査する

- **push**: カタログをディスクから分割して上げる

- **s3**: 分割したアップロードにも条件を付けられるようにする


## v0.23.0 (2026-09-01)

### Bug Fixes

- **mcp**: Read past a comment when scanning for unsafe functions

- **sql**: Read past a leading comment in the read-only guard

### Features

- **sql**: Accept PIVOT and UNPIVOT


## v0.22.0 (2026-09-01)

### Bug Fixes

- プレビューの読み取りも期限の内側で署名する

- 一つの期限より長い push でも署名が通るようにする

- 存在確認と候補取得の失敗で元のエラーを覆い隠さない

- **catalog**: Match a qualified name exactly, newline and all

- **catalog**: カタログを差し替えるとき、前のカタログのログも捨てる

- **ci**: Release をセルフホステッドから戻す

- **cli**: 存在しないデータセット名に did-you-mean 付きのメッセージを返す

- **core**: 存在しないデータセットの attach を NoSuchDatasetError にする

- **core**: 存在確認のトークンをリダイレクト先へ渡さない

- **mcp**: Mcp 2.0 の API に追従する

### Chores

- **deps**: Bump actions/create-github-app-token from 2 to 3

- **deps**: Bump uv from 0.12.0 to 0.12.1 in the minor-and-patch group

- **deps-dev**: Bump mcp from 1.28.1 to 2.0.0

### Continuous Integration

- GitHub ホストランナーに戻す

- Main への push で CI と Release がテストを二重に回すのをやめる

- Release のジョブにタイムアウトと uv キャッシュを入れる

- 今月はセルフホステッドランナーで回す

- 今月はセルフホステッドランナーで回す

### Documentation

- **dataset**: Quote の docstring を実際の呼び出し元に合わせる

### Features

- Expose Queria's catalog as a Python API

- 何が起点でどこの所属かを名乗れるようにする

- **cli**: Name the account that published each dataset

### Refactoring

- Catalog データセットへの依存を外す

- **catalog**: Keep the published-table rule with the data

- **dataset**: Move identifier quoting into physical

### Testing

- Fail any test that leaves loopback

- Report a blocked fixture once, not twice

- Stop the suite from pulling and listing against production

- サーバを立てる fixture の teardown 待ちをなくす

- **core**: 存在確認が HEAD で聞いたことを見る

- **core**: 存在確認がトークンを持って行くことを確かめる


## v0.21.0 (2026-08-03)

### Features

- **cli**: Create --owner and refuse an ambiguous dataset name


## v0.20.0 (2026-08-02)

### Features

- Make Secret a no-op when the build writes to a path


## v0.19.1 (2026-08-02)

### Bug Fixes

- **preview**: 地図プレビューを .geo.json に、中身を FeatureCollection にする


## v0.19.0 (2026-08-02)

### Continuous Integration

- **release**: ミラーの認証を GitHub App のインストールトークンにする

- **release**: ミラーを別ジョブに分け、publish に skip-existing を付ける

- **release**: 内部リンクの除去が取りこぼす形を塞ぐ

### Features

- Add Secret, which keeps a long build's credentials alive


## v0.18.0 (2026-08-01)

### Bug Fixes

- **cli**: テーブルのセルを切り詰めずに折り返す

- **cli**: テーブル出力が非 TTY で黙って切られないようにする

### Chores

- **deps**: Bump uv from 0.11.32 to 0.12.0 in the minor-and-patch group

### Features

- **docs**: Queria docs list / show でドキュメントを端末から読めるようにする

- **push**: Publish preview rows and map geometry for published tables

### Refactoring

- **dataset**: Extract the read-only attach from schema reading


## v0.17.0 (2026-07-31)

### Features

- **cli**: メタデータのコマンドを queria.io から読む


## v0.16.0 (2026-07-31)

### Bug Fixes

- **cli**: Fail on an unknown dataset or table instead of printing nothing

- **cli**: Keep table columns aligned when values hold newlines

- **cli**: Refuse a --format that contradicts --out

- **cli**: Show a message instead of a traceback for a bad query

- **cli**: 複数文の SQL を黙って捨てず、1文だけ受け付ける

- **core**: Auto-attach a dataset referenced without its schema

- **lake**: Expire against the session's clock, not a UTC reading of it

- **release**: Give the changelog somewhere to write the next version

- **search**: データセットの検索結果が二重に出ないようにする

### Features

- **auth**: Treat an empty QUERIA_TOKEN as an explicit request for anonymous access

- **cli**: Read queria sql from a file or stdin

- **cli**: Write --out to .json and .jsonl

### Performance Improvements

- **core**: Attach the catalog on first reference, not at connect

- **core**: Load spatial when a query first calls an ST_ function

### Refactoring

- **cli**: Drop the bind-only pre-run before COPY

- **cli**: Render results to a stream, not straight to stdout


## v0.15.0 (2026-07-31)

### Bug Fixes

- **feedback**: 確認プロンプトを [Y/n] にして誤判定で送信を捨てない

### Continuous Integration

- **release**: Publish an existing tag on demand

### Features

- **feedback**: Queria feedback と submit_feedback を追加

### Testing

- **tools**: Probe the write paths that do not go through dbt

- **tools**: Stand in for the server side, and rotate a real dataset against it


## v0.14.0 (2026-07-26)

### Features

- **lake**: Hand a build the catalog as a URL as well as a path

- **lake**: Publish dbt's artifacts alongside the data


## v0.13.0 (2026-07-26)

### Features

- **lake**: Create, edit and delete the dataset itself

- **lake**: Expire snapshots and clear the files they held

- **lake**: Implement the credential process a build authenticates through

- **lake**: Publish what the build left in the dataset's storage

- **lake**: Sync — pull, build, publish

- **lake**: Tell a build whether its storage speaks TLS


## v0.12.0 (2026-07-26)

### Features

- **lake**: Run a build against the dataset's own storage

### Testing

- **lake**: Pin the two properties the two formats exist for


## v0.11.0 (2026-07-26)

### Chores

- **deps**: Bump duckdb from 1.5.4 to 1.5.5 in the patch-updates group

- **deps**: Bump uv from 0.8.24 to 0.11.32

### Continuous Integration

- Dependabot の patch/minor 更新を CI 通過後に自動マージする

- **release**: 公開リポジトリへ README・変更履歴・リリースノートをミラーする

### Documentation

- 開発が非公開リポジトリで行われることを README に書く

### Features

- **lake**: Add the working catalog, and pull onto it


## v0.10.0 (2026-07-25)

### Documentation

- README を licenses 任意化と --strict に合わせる

### Features

- **cli**: Validate/compile に --strict を追加

- **dataset**: Commercial_use による拒否をやめる

- **dataset**: Licenses を任意にする


## v0.9.1 (2026-07-25)

### Bug Fixes

- **dataset**: Spatial を読み込んでから実データを見る


## v0.9.0 (2026-07-25)

### Features

- **dataset**: CC BY 2.1 JP をライセンスレジストリに追加


## v0.8.0 (2026-07-25)

### Features

- **dataset**: 公共データ利用規約（第1.0版）をライセンスレジストリに追加


## v0.7.0 (2026-07-25)

### Documentation

- Queria dataset の使い方を README に追加

- Read-only という説明をやめる

### Features

- **cli**: Queria dataset サブコマンドを追加

- **cli**: Queria init を追加する

- **dataset**: データセット宣言の検証と dataset.json ビルドを追加

### Refactoring

- **cli**: Dataset グループをやめて validate / compile をトップレベルにする

- **dataset**: 英語に統一し spec を 0.1 にする


## v0.6.1 (2026-07-19)

### Bug Fixes

- Duckdb の必要バージョンを 1.5.2 に修正

### Refactoring

- **core**: 実在しない互換マニフェストの参照を削除


## v0.6.0 (2026-07-19)

### Documentation

- Mention queria login first in the README quickstart

- Use absolute URLs for README language switch links

### Features

- Add browser-based login and logout commands


## v0.5.1 (2026-07-19)

### Bug Fixes

- テレメトリ送信に User-Agent を設定 (Cloudflare のボット判定で 403 になるため)


## v0.5.0 (2026-07-19)

### Chores

- Sync queria version in uv.lock with released version

### Continuous Integration

- Update uv.lock during semantic-release version bump


## v0.4.0 (2026-07-19)

### Chores

- **deps**: Bump actions/checkout from 5 to 7

- **deps**: Bump python-semantic-release/python-semantic-release

### Documentation

- Describe agent-readable docs endpoints in the READMEs

- Translate README to English, keep Japanese as README.ja.md

### Features

- Link agent-readable docs from --help and MCP instructions

- テレメトリの送信先を第一者エンドポイント telemetry.queria.io に変更


## v0.3.1 (2026-07-18)

### Bug Fixes

- **mcp**: Block filesystem, SSRF and dynamic-SQL access from the query tool

### Continuous Integration

- **release**: Docs.queria.io デプロイフックのステップを削除

### Documentation

- Describe query tool sandboxing in the README


## v0.3.0 (2026-07-18)

### Continuous Integration

- Add Dependabot config for weekly dependency updates

### Documentation

- Add CLAUDE.md with release and docs-update guidance

### Features

- CLI コマンドと MCP ツール呼び出しにテレメトリを配線

- 匿名・オプトアウト可能なテレメトリ基盤を追加


## v0.2.1 (2026-07-17)

### Bug Fixes

- **cli**: Align read-only error message with accepted statements


## v0.2.0 (2026-07-17)

### Chores

- **docs**: Remove Zensical docs site (moved to queria-io/docs)

### Continuous Integration

- **release**: Publish automatically on push to main

- **release**: Trigger docs.queria.io rebuild via deploy hook

### Documentation

- Document API tokens and direct-access CREATE SECRET

- Update README usage for new commands

### Features

- Add API token support

- Add info command and get_dataset_info MCP tool

- Add summarize command

- Cross-catalog search over datasets, tables and columns

- **cli**: Add markdown output format


## v0.1.0 (2026-07-11)

- Initial Release
