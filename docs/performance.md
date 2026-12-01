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
| Analyse the 56 MB CSV (types, key candidates) | 1.56 | 81 | 86 ms | n/a |
| Import the CSV (create table and load) | 4.57 | 5.2 | 34 ms | 23 ms |

## Reading the numbers

- **Reports.** Memory and time follow the row limit, not the table. Without a
  limit the same report needs half a gigabyte and stalls the window for a third
  of a second while Python builds a million row objects, which is why the
  viewer loads 50,000 rows by default and states when the query has more.
- **Master-detail** costs the same on a hundred rows or a million.
- **Export** keeps one batch of 5,000 rows in memory whatever the table size.
- **CSV import.** The uploaded text itself is in memory (56 MB here) and is
  not counted in the table. Finding key candidates keeps the distinct values of
  every column that is still unique, which is the 81 MB above for a file whose
  `id` is unique on all rows. The load then inserts 5,000 rows per batch inside
  the import's transaction and reuses that analysis.
- **Cancel** takes effect at the next batch. A statement that has not returned
  its first row yet is interrupted through the driver on SQLite, DuckDB,
  PostgreSQL and Oracle; PyMySQL and pyodbc offer no thread-safe interrupt, so
  there the operation stops when the server answers.

## Not measured

- Server databases. Network latency and server-side cursors change the timings;
  the batching and the limits are the same code.
- The browser. AG Grid receives the loaded rows as one JSON message; 50,000
  rows of this table are about 6 MB. The 200,000-row limit is offered for
  machines and reports that can take it.
- Detail grids of a master-detail editor load every detail row of the current
  master.
