# Queria SQL Recipes

Run with `uvx queria sql "<query>"`. Each is one statement per call.
Reference tables as `dataset.schema.table`. Referencing another dataset attaches it
automatically, so you can join across datasets directly.

Data values (place names, item names, categories) are in Japanese — filter and search
with Japanese strings as shown below.

## DuckDB dialect

Queries run on DuckDB. Most PostgreSQL habits carry over, but not all — `to_char`
does not exist here, for example; use `strftime(d, '%Y-%m')`.

Forms DuckDB has and PostgreSQL does not. Run them one at a time.

```sql
SELECT prefecture, count(*) AS c FROM lg_code.main.mart_lg_code GROUP BY ALL;

SELECT * EXCLUDE (geometry) FROM nlftp.boundary.prefectures;

SELECT arg_max(area_name, value) AS most_populous   -- one column's value at another column's max
FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual
WHERE item_name = 'A1101_総人口' AND area_name <> '全国';

SELECT 1 AS a UNION BY NAME SELECT 2 AS b;   -- union on column names rather than position
```

`QUALIFY` filters window results without wrapping the query in a subquery — e.g.
`QUALIFY ROW_NUMBER() OVER (PARTITION BY area_code ORDER BY year DESC) = 1` keeps the latest
row per area.

`PIVOT` turns a long table wide without spelling out a column per value, which suits
the long-format e-Stat tables below (`item_name`, `area_name`, `year`, `value`). Total
population by prefecture, one column per year:

```sql
PIVOT (SELECT area_name, year, value FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual
       WHERE item_name = 'A1101_総人口' AND area_name <> '全国' AND year >= 2021)
ON year USING max(value)
ORDER BY area_name
```

PIVOT requires an aggregate. Each cell here holds exactly one row, so `max` only
satisfies the syntax. On a source where a cell can hold several rows, choose the
aggregate to match how that cell should collapse.

## Discovery and schema inspection


```bash
uvx queria list                     # list datasets
uvx queria search 不動産             # search datasets/tables/columns ("real estate")
uvx queria info reinfolib           # metadata (license, source, schema)
uvx queria schema e_stat            # list tables
uvx queria columns reinfolib        # columns (types, descriptions)
uvx queria summarize zipcode.addresses.postal_codes   # column stats (full scan)
```

Inspect columns of any table directly:
```sql
SELECT column_name, column_type FROM (DESCRIBE e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual)
```

## Postal codes x municipality codes

```sql
SELECT g.prefecture, g.city, COUNT(*) AS zip_count
FROM zipcode.addresses.postal_codes z
JOIN lg_code.main.mart_lg_code g ON z.local_government_code = g.lg_code
GROUP BY 1, 2 ORDER BY zip_count DESC
```

## Corporations: gBizINFO x NTA corporate numbers (join on legal_entity_number)

Top companies by capital stock:
```sql
SELECT h.name, h.prefecture, c.capital_stock, c.employee_number
FROM gbizinfo.corporate_activities.companies c
JOIN houjin_bangou.legal_entities.legal_entity_numbers h
  ON c.legal_entity_number = h.legal_entity_number
WHERE c.capital_stock IS NOT NULL
ORDER BY c.capital_stock DESC LIMIT 20
```

Subsidy recipients (enrich location from houjin_bangou):
```sql
SELECT h.prefecture, COUNT(*) AS subsidies
FROM gbizinfo.corporate_activities.subsidies s
JOIN houjin_bangou.legal_entities.legal_entity_numbers h
  ON s.legal_entity_number = h.legal_entity_number
GROUP BY 1 ORDER BY subsidies DESC
```

## Statistics: e-Stat SSDS (System of Social and Demographic Statistics)

SSDS tables are long-format (`item_name`, `area_name`, `year`, `value`) and unique on
(`item_code`, `area_code`, `year`), so one indicator in one area and year is one row. `item_name`
embeds the `item_code` code (`A1101_総人口`) and the two are 1:1, so either column filters
the same rows and neither needs deduping.

Find available indicator names (総人口 = total population):
```sql
SELECT DISTINCT item_name FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual WHERE item_name LIKE '%総人口%'
```

Total population by prefecture (latest year, excluding 全国 = nationwide):
```sql
SELECT area_name, value
FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual
WHERE item_name = 'A1101_総人口'
  AND year = (SELECT MAX(year) FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual
              WHERE item_name = 'A1101_総人口')
  AND area_name <> '全国'
ORDER BY value DESC
```

Search across statistical tables (what tables exist; 人口 = population):
```sql
SELECT statistics_name, table_title, collect_area
FROM e_stat.catalog.statistics_tables
WHERE lower(statistics_name || ' ' || table_title) LIKE '%人口%' LIMIT 20
```

## Statistics x municipality codes (municipality-level joins)

SSDS `_by_city_` tables have `area_code` (5-digit municipality code), which joins to
`lg_code_5` in lg_code. The latest year differs per indicator, so scope the year
subquery to the same `item_name`:
```sql
SELECT g.prefecture, g.city, p.value AS population
FROM e_stat.social_demographic_statistics.population_and_households_by_city_annual p
JOIN lg_code.main.mart_lg_code g ON p.area_code = g.lg_code_5
WHERE p.item_name = 'A1101_総人口'
  AND p.year = (SELECT MAX(year) FROM e_stat.social_demographic_statistics.population_and_households_by_city_annual
                WHERE item_name = 'A1101_総人口')
ORDER BY population DESC LIMIT 20
```
(Match code digit counts on both sides with `columns` before joining. e_stat `area_code` is
5 digits; lg_code has the 6-digit `lg_code` and the 5-digit `lg_code_5`.)

## Geography: national land numerical information (GIS)

Boundary polygons have a `geometry` column and the spatial extension is preloaded, so
`ST_*` functions work. Coordinates are longitude/latitude in degrees (`ST_X` is the
longitude), which means plain `ST_Area` and `ST_Distance` return degrees — usable for
relative comparison, meaningless as an area or a distance.

Real-world units come from the `_Spheroid` functions, and those read latitude first.
Queria accepts read-only statements only, so `SET geometry_always_xy = true` is
not available; flip the axes per call with `ST_FlipCoordinates` instead. Skipping the
flip yields `nan` rather than an error, and `nan` sorts to the top under
`ORDER BY ... DESC`.

Prefecture areas in km² (北海道 comes out at 83,417.9, slightly under the 国土地理院
面積調):
```sql
SELECT prefecture, round(ST_Area_Spheroid(ST_FlipCoordinates(geometry)) / 1e6, 1) AS km2
FROM nlftp.boundary.prefectures ORDER BY km2 DESC LIMIT 10
```

Distance between two stations in metres:
```sql
WITH t AS (SELECT geometry AS g FROM nlftp.railway.stations
           WHERE station_name = '東京' AND operator = '東日本旅客鉄道'
           ORDER BY station_code LIMIT 1),
     s AS (SELECT geometry AS g FROM nlftp.railway.stations
           WHERE station_name = '新宿' AND operator = '東日本旅客鉄道'
           ORDER BY station_code LIMIT 1)
SELECT ST_Distance_Spheroid(ST_FlipCoordinates(t.g)::POINT_2D,
                            ST_FlipCoordinates(s.g)::POINT_2D) AS metres
FROM t, s
```
(A station name matches one row per line served, so pick a row deterministically —
without the `ORDER BY` the distance changes between runs. Check column names with
`uvx queria columns nlftp`.)

## Real estate

```sql
SELECT prefecture, COUNT(*) AS deals, AVG(trade_price) AS avg_price
FROM reinfolib.real_estate.trade_prices
GROUP BY 1 ORDER BY deals DESC
```
(Check actual columns with `uvx queria columns reinfolib`.)

## Showing or handing off the result

Write the result to a file and pass it to a charting or analysis skill:
```bash
uvx queria sql "
  SELECT area_name, value FROM e_stat.social_demographic_statistics.population_and_households_by_prefecture_annual
  WHERE item_name='A1101_総人口' AND year=2024 AND area_name<>'全国'
" --out /tmp/pref_population.parquet
```
