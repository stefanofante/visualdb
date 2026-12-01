# Large tables: what was measured

DBVisual never loads a whole table into a screen. This page records how the
operations that touch many rows behave, and how to repeat the measurement.

```sh
python scripts/measure_large_data.py --rows 1000000
```

The script builds a SQLite table of one million orders (7 columns) and runs each
operation in a worker thread, as the application does.

- **seconds**: wall time of the operation.
- **peak MB**: peak Python heap during it (`tracemalloc`).
- **UI stall**: the longest the event loop was kept from running while the
  operation was in its worker thread. This is what a user would feel as a
  frozen window; under 100 ms is not noticeable.
- **cancel**: time from pressing Stop to the operation stopping.

## Results

Windows 11, Python 3.14.6, SQLite 3.50.4, one million rows, 1 December 2026.

| Operation | seconds | peak MB | UI stall | cancel |
| --- | ---: | ---: | ---: | ---: |
| Report, every row (limit removed, for comparison) | 3.25 | 527 | 299 ms | < 1 ms |
| Report, default limit of 50,000 rows | 0.12 | 27 | 13 ms | n/a |
| Master-detail: open (page of 200 masters and count) | 0.06 | 0.1 | 15 ms | n/a |
| Master-detail: last page | 0.05 | 0.1 | 15 ms | n/a |
| Export the table to a CSV file (56 MB) | 2.21 | 4.6 | 36 ms | 3 ms |

## Reading the numbers

- **Reports.** Memory and time follow the row limit, not the table. Without a
  limit the same report needs half a gigabyte and stalls the window for a third
  of a second while Python builds a million row objects, which is why the
  viewer loads 50,000 rows by default and states when the query has more.
- **Master-detail** costs the same on a hundred rows or a million.
- **Export** keeps one batch of 5,000 rows in memory whatever the table size.
- **Cancel** takes effect at the next batch. A statement that has not returned
  its first row yet is interrupted through the driver on SQLite, DuckDB,
  PostgreSQL and Oracle; PyMySQL and pyodbc offer no thread-safe interrupt, so
  there the operation stops when the server answers.

## Live analysis on 100,000 rows

```sh
python scripts/measure_live_analysis.py --rows 100000 --browser
```

A report of 100,000 readings (5 columns) with its analysis: one calculated
column, statistics per group and a column chart. Windows 11, 32 logical CPUs,
Python 3.14.6, SQLite 3.50.4, Chromium 159, 1 December 2026. The machine was
running other work, and repeated runs differed by up to a factor of two; the
lower figures are given, with the range where it matters.

| What | Result |
| --- | --- |
| Query: reread the whole result | 0.2 to 0.3 s |
| Build: filters, calculated column, statistics, chart | 1.4 to 2.2 s |
| Peak Python heap of a reread and build | 130 MB |
| Longest stall of the window during a build | 140 to 180 ms |
| Ten filter changes 20 ms apart | 1 result shown, after 1.7 to 3.0 s; stall 170 to 270 ms |
| A reread superseded while the database is still answering | cancelled after about 110 ms; it never replaced the newer result |
| Browser: load the report with the limit raised to 200,000 | 4.2 s (page, query, grid) |
| Browser: **Analyze** to the first chart | 3.6 s |
| Browser: last key of a search to the new row count on the panel | 1.2 to 2.1 s |

- Results above 5,000 rows are computed in a worker thread. While one is being
  computed, further changes lead to one more computation with the latest state;
  superseded results are not shown. Before this was done, the ten filter changes
  above started ten computations and took 11.8 s with a 1.3 s stall.
- The build is Python code evaluating the calculated column row by row and
  holds the interpreter lock, which is the stall of 0.15 to 0.3 s. With the
  default limit of 50,000 rows the figures are about half.
- The report search box waits 250 ms after the last key before it filters.
- The navigation menu opened while the panel was recomputing.

## Not measured

- CSV import of a very large file. The measurement on a million rows was
  removed from the script: it took long and told little. The import reads the
  file in two streaming passes (types, then key candidates on the converted
  values) and inserts 5,000 rows per batch inside its transaction; the tests
  check batching and cancellation on a few thousand rows. Since columns are
  typed as decimals, dates and times, an import does more work per value than
  when it knew only integers and text: the last run on a million rows of seven
  columns took about 5 s to analyse and 9 to 11 s to load, against 1.6 s and
  4.6 s before.
- Server databases. Network latency and server-side cursors change the timings;
  the batching and the limits are the same code.
- The browser. AG Grid receives the loaded rows as one JSON message; 50,000
  rows of this table are about 6 MB. The 200,000-row limit is offered for
  machines and reports that can take it.
- Detail grids of a master-detail editor load every detail row of the current
  master.
