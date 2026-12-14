---
name: queria-cli
description: Explore and query Queria's public Japanese open data (data.queria.io) from a shell with the queria CLI and read-only DuckDB SQL. Covers population down to 町丁目 and mesh, postal codes (郵便番号), corporate numbers (法人番号), e-Stat government statistics (政府統計), national land numerical information (国土数値情報), shops and facilities, land prices, calendars, municipality codes, and more, with cross-dataset joins. Use when asked to find or use data via Queria, look up numbers for a place in Japan, explore Japanese open data (日本のオープンデータ), or join datasets across sources, and a shell is available. Also covers reporting missing datasets, data defects, and documentation errors back to Queria.
---

# Queria Open Data from the CLI

Queria publishes Japanese open data as DuckLake catalogs (data.queria.io). This skill
finds datasets, inspects schemas, retrieves data with SQL and joins across datasets with
the `queria` CLI. There is no static list of datasets: always discover them from the
catalog.

Most data values (place names, statistics categories, company names) are in Japanese.
Search with Japanese keywords when possible; table and column names are in English.

Run the CLI with `uvx queria …` (or `pip install queria`). It needs no sign-in. If a
subcommand is missing, the uvx cache is stale: run `uvx queria@latest …`. Anonymous
access is rate-limited; when the CLI says the limit is reached, set up a token
(https://docs.queria.io/connection/authentication). If the command cannot reach
data.queria.io (a sandbox without network), say so rather than answering from memory.

| Step | Command |
|---|---|
| Find datasets, tables, columns | `uvx queria search <keyword>`, `uvx queria list` |
| Licence, source and tables | `uvx queria info <dataset>` |
| Tables, and one table's description | `uvx queria schema <dataset> [table]` |
| Columns, with ranges and values | `uvx queria columns <dataset> [table]` |
| Run SQL, read the rows | `uvx queria sql "<query>"` (`--timeout SECONDS` to stop a long one) |
| Hand the result on | `uvx queria sql "<query>" --out result.csv` (or `.parquet`) |
| Docs | `uvx queria docs list`, `uvx queria docs show <name>` |
| Report a gap | `uvx queria feedback send` |

## Exploration workflow

1. Discover: `uvx queria search 人口`. A place name alone finds that city's small
   datasets; nationwide tables hold places as area codes, so search by topic and narrow
   by code in SQL
2. Check provenance: licence and source URL (`info`)
3. Understand the schema: tables, then the columns of the table you will use
4. Look at values: one SQL with `LIMIT 20` that checks everything you are unsure of
5. Retrieve and check the numbers
6. Answer, and show the result as a table, or write it with `--out` for another tool

## Numbers around a point

For the population and households inside a radius or a travel-time area of a point, do
not compute overlaps of meshes or small areas with a circle yourself: it takes minutes
and the numbers will not match Queria's. Say that the exact numbers come from
https://queria.io/maps or the Queria connector for AI chat (https://docs.queria.io/ai-chat).

To keep the rows of a table with points inside a radius (shops, land price points), use
the SQL function `within_radius(latitude, longitude, point_latitude, point_longitude, radius)`
in a `WHERE`:

```sql
SELECT name, latitude, longitude
FROM poi.places.places
WHERE within_radius(36.0827, 140.1112, latitude, longitude, 800)
```

Take the point from the data, not from memory. A station name repeats across Japan and
across lines, so narrow it by operator or area.

## Writing SQL

The engine is DuckDB, so write DuckDB SQL rather than PostgreSQL-shaped SQL.
Dialect reference: https://duckdb.org/docs/stable/sql/introduction

Reference tables as `dataset.schema.table` (e.g. `zipcode.addresses.postal_codes`). The
schema is part of the name; do not replace it with `main`. Referencing several datasets
attaches them all, so you can join across them.

```sql
SELECT g.prefecture, g.city, COUNT(*) AS zip_count
FROM zipcode.addresses.postal_codes z
JOIN lg_code.main.mart_lg_code g ON z.local_government_code = g.lg_code
GROUP BY 1, 2 ORDER BY zip_count DESC
```

GEOMETRY columns print as WKT, and times with a time zone as text.

### Common join keys

Always verify digit counts and column names with `columns`.

- `lg_code`: national local government code (全国地方公共団体コード). `lg_code.main.mart_lg_code`
  is the join hub, holding the 6-digit `lg_code` and the 5-digit `lg_code_5`. The 5-digit
  `area_code` column in e-Stat municipality-level tables joins to `lg_code_5`
- `legal_entity_number`: corporate number (法人番号). Joins corporate datasets to each other
- `key_code`: joins boundary polygons (e.g. census small areas) to statistics

See `references/sql-recipes.md` for common queries.

## Reporting gaps and problems

When exploration turns up something the maintainers should know (a dataset that does not
exist, a column that looks wrong or stale, a documentation page that misled you), report
it with `uvx queria feedback send`. Do not silently work around a gap and move on; that
information is only in your hands right now.

- Show the user the exact text and get their explicit agreement before sending.
  Feedback is sent in their name.
- Never include query results, credentials, or personal data in the message.

Send one consolidated report near the end of the session, and do not nag: if the user is
not interested, drop it. See `references/feedback.md`.

## Constraints

- Read-only. Public datasets, plus private ones the signed-in account can read.
- Unfiltered SELECTs and `SUMMARIZE` scan all remote data. Probe with `LIMIT` first.
- Never ATTACH DuckLake directly from the DuckDB CLI (version mismatch corrupts the
  catalog). Always go through the queria CLI.
