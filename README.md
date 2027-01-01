# queria

English | [日本語](https://github.com/queria-io/queria-cli/blob/main/README.ja.md)

Query Japanese open data on [Queria](https://data.queria.io) from the terminal and Python.

Queria has data from e-Stat, National Land Numerical Information, EDINET, the Japan Meteorological Agency and other sources. You can also create and manage your own datasets. Datasets are in DuckLake or Iceberg format, and queries run on your machine in DuckDB.

## Installation

```bash
uvx queria list          # run without installing
pip install queria       # or install normally
```

Requires Python 3.11+.

## Usage

```bash
queria list                              # list datasets
queria search 人口                        # search datasets, tables and columns
queria search --col 町丁目 --col 人口       # tables holding both columns
queria info e_stat                       # metadata (license, source, etc.)
queria schema e_stat                     # list tables
queria columns zipcode postal_codes      # list columns
queria summarize zipcode.addresses.postal_codes  # per-column statistics (scans the whole table)
queria sql "SELECT * FROM zipcode.addresses.postal_codes LIMIT 10"
queria sql "SELECT * FROM zipcode.addresses.postal_codes" --out zipcodes.parquet
```

Tables are referenced as `<dataset>.<schema>.<table>`. Referenced datasets are attached automatically.

## Publishing a dataset

A dataset is a version made with [fdl](https://fdl.queria.io) (`fdl commit` and `fdl push`). Its description is written in `tabledoc.yml` and a `<table>.tabledoc.yml` per table, and put into the version with [tabledoc](https://tabledoc.queria.io):

```bash
queria dataset create my_dataset                             # register it (private unless you pass --public)
queria dataset clone my_dataset .fdl/work.sqlite             # make a working catalog, then write your tables into it
tabledoc load --ducklake .fdl/work.sqlite --out build/assets # check the description and write it into the _tabledoc schema
fdl commit .fdl/work.sqlite --assets build/assets -m "Build" && fdl push .fdl/work.sqlite
```

To publish with FDL v2, run it as `queria fdl`, which gives it your token. In `datapackage.json`, set `title` and `language`, which Queria requires, and point `fdl:publish` at the dataset:

```json
"title": "My dataset",
"language": "en",
"fdl:publish": {
  "default": {
    "store": "s3://datasets/<handle>/my_dataset/",
    "url": "https://data.queria.io/datasets/<handle>/my_dataset/"
  }
}
```

```bash
queria fdl commit -m "Build"
queria fdl push && queria fdl publish
```

`queria fdl` needs FDL 0.51 or later, which queria does not install yet: download it from the [releases](https://github.com/queria-io/fdl/releases) whose tag starts with `cli-v` and set `QUERIA_FDL` to its path.

See [Publish data](https://docs.queria.io/en/publish) for the whole procedure.

### Check the identifiers

An entity on a code column (`entity: jp.city`) lets others join your table with theirs. `queria dataset lint` lists the code columns without one:

```bash
queria dataset lint                              # read the descriptions here
queria dataset lint --ducklake .fdl/work.sqlite  # also check the values
```

The names and the form of each code come from [queria-io/ontology](https://github.com/queria-io/ontology). Add your own rules in `queria-lint.yml`, next to `tabledoc.yml`:

```yaml
rules:
  - columns: [mcd, "*_mcd"]
    entity: jp.city
    pattern: "[0-9]{5}"
ignore:
  - accidents.prefecture_code   # the police number prefectures differently
```

`columns` are column names and `titles` are the ends of column titles. Your rules are tried first. Besides the entities of the vocabulary, a dataset can publish entities of its own account, named `<handle>.<name>` (`acme.customer` for the handle `acme`). With FDL v2, define them under `entities` in `datapackage.json`: the command finds the columns that need one by the name of the `register` column and by titles and synonyms that name a code (`顧客番号`), and checks the values with `pattern`. With `--strict`, the command exits with 1 when it finds something.

## API token

You can use the client without a token, but the rate limit is lower. To raise it, log in from the browser, which gives you a token that lasts 90 days:

```bash
queria login                    # opens the browser for approval
queria login --no-browser       # for SSH etc.: paste the code shown on the page
queria logout                   # remove the saved token
```

For CI and other tools, create a token at [https://queria.io/profile/api-keys](https://queria.io/profile/api-keys) and save it with:

```bash
queria auth set-token <token>   # saved to ~/.config/queria/config.toml
queria auth status              # check
```

You can also pass a token via the `--token` option or the `QUERIA_TOKEN` environment variable (in that order of precedence).

Setting `QUERIA_TOKEN` to an **empty value** makes the client ignore any saved token and read the data anonymously. This is useful in CI, in containers and on shared machines.

## Python API

```python
import queria

# what is published, and what is in it
queria.list_datasets()
queria.search("population")
queria.search({"col": ["町丁目", "人口"], "has": ["location"]})
queria.tables("calendar")
queria.columns("calendar", "day")

# the data itself
with queria.connect() as conn:
    conn.sql("SELECT * FROM calendar.calendar.day LIMIT 10").show()
```

## Agent skills

Install the agent skill that ships with the CLI, which teaches a coding agent how to find and query the data with it:

```bash
queria skills list                   # the skills that ship with the CLI
queria skills install                # install them into this project
queria skills install --global       # or for every project on this machine
```

They go into `.agents/skills`, which Codex, Cursor, OpenCode and others read, and into `.claude/skills` wherever Claude Code is set up. A skill you have edited yourself is never replaced without `--force`. The skill matches the installed version of the CLI; run `skills install` again after updating it. Skills for analysis that do not depend on the CLI are published at [queria-io/skills](https://github.com/queria-io/skills).

## MCP server

Queria's MCP server runs at `https://mcp.queria.io/hub`; add that URL to your MCP client, with nothing to install. Setup: https://docs.queria.io/en/mcp

## Telemetry

The CLI sends anonymous usage data: the command name, whether it succeeded, the CLI version and the dataset name. We use it to improve the tool. It never sends file paths or personal information. It sends the SQL you run only if you agree when it asks, which it does once, at a terminal (`queria telemetry enable --sql` / `disable --sql` change it later). To turn all of it off, use any of these:

```bash
queria telemetry disable        # saved to the config file
export DO_NOT_TRACK=1           # standard environment variable
export QUERIA_NO_TELEMETRY=1
```

Details: https://docs.queria.io/telemetry

### Keeping your own traffic out of the usage figures

If you work on Queria itself, or on a dataset published to it, set the machine's
affiliation once, and every request from it will carry it:

```bash
export QUERIA_AFFILIATION=internal   # or `affiliation = "internal"` in the config file
```

It travels in the user agent (`queria-cli/0.21.0 (aff=internal)`), so builds,
CI and a contributor's laptop can be told apart from people using the data.
Dataset builds are named `queria-build` without anyone setting anything.

We only use this to count usage. It does not change what a request can do or
its rate limit.

## Documentation

You can read the documentation from the terminal, so an agent doesn't need a browser:

```bash
queria docs list                     # every page, with the name `docs show` takes
queria docs show reference/cli       # one page as Markdown
queria docs show reference/cli --lang ja
```

Pages come from docs.queria.io and are cached. If you are offline, you get the
last copy that was read.

The same pages in a browser: https://docs.queria.io/

For agents, they are also available as plain text:

- [llms.txt](https://docs.queria.io/llms.txt) — page index / [llms-full.txt](https://docs.queria.io/llms-full.txt) — all pages concatenated
- Append `.md` to any page path for raw Markdown (e.g. [/reference/cli.md](https://docs.queria.io/reference/cli.md))

## Source and issues

Every release on PyPI ships the source, so you can read and audit what runs on your machine. Development itself happens in a private repository: this repository holds the README, the changelog and the issue tracker, and does not accept pull requests.

Bug reports and feature requests are welcome as [issues](https://github.com/queria-io/queria-cli/issues).

## License

MIT
