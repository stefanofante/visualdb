# Verification of 1.2.2.0

What was checked, where, and what is still open. A check that did not run on a
platform is listed as not run, never as passed. Installed-product checks are
Stefano's and are listed in [packaging](packaging.md#installed-product-acceptance).

## Source, on the developer machine

Windows 11 x64, Python 3.14.6, SQLite 3.50.4, DuckDB 1.5.4, NiceGUI 3.14,
Chromium 159. Run on 1 December 2026 on commit `5545feb`.

| Evidence | Result |
| --- | --- |
| `python -m pytest -q -rs` | 475 passed, 5 skipped |
| `python scripts/browser_acceptance.py` (Chromium) | 16 of 16 passed |
| `python scripts/measure_live_analysis.py --browser` | recorded in [performance](performance.md#live-analysis-on-100000-rows) |
| `python scripts/measure_large_data.py` | recorded in [performance](performance.md) on an earlier commit of the same day |

Skipped, so **not verified**: PostgreSQL, MySQL, SQL Server and Oracle
integration tests (no test database configured) and SQLCipher (driver not
installed). Row-level security, which exists only on PostgreSQL, was therefore
not exercised against a server.

The notebook tests start a real kernel process. The browser checks run the
application from source in web mode; none of them opens the native window.

## Source, on GitHub runners

The **Source tests** workflow runs `pytest` and the browser checks on
`windows-2022` and `macos-15` with Python 3.12 at every push to `master`.

| Commit | windows-2022 | macos-15 |
| --- | --- | --- |
| `5545feb` | 475 tests passed, 5 skipped; 16 of 16 browser checks | 475 tests passed, 5 skipped; 16 of 16 browser checks |
| `ae93191` (acceptance checks) | 2 tests failed | 1 test failed |
| `3ac071a` (sample database) | tests and browser checks passed | 473 tests passed, 1 failed; browser checks not reached |
| `091e360`, `0349bb5` (notebooks) | passed | the same single test failed |
| `4f6b616`, `23f13f4` (live analysis, exports) | passed | tests passed; 2 browser checks failed |

- The failing macOS test imported a notebook whose file name contained a
  Windows path; the name was not reduced to its last part there. Fixed in the
  commit that adds this file.
- The failing macOS browser checks pressed Ctrl+A to select a cell's text,
  which is Cmd+A on a Mac, so the typed value was appended. The script now
  uses the platform's key. No defect of the application was involved.
- On macOS the kernel tests passed: start over a Unix socket, interrupt of a
  loop, a sleep and a bridge call, restart, a kernel that dies.
- One Windows run on an earlier commit failed the date and time picker check,
  and one local run did too: two calendar popups were on the page at once
  while the first was closing. The script now waits for a popup to close.

- The tests that failed on `ae93191` depended on timing: a recomputation
  started one turn of the event loop late, and a new test counted computations
  by the speed of the machine. Both were corrected in `5545feb`.

`5545feb` is the first commit on which every test and every browser check
passed on both runners. The five skipped tests are the same as above.

## What each requirement was checked with

| Requirement | Automated evidence |
| --- | --- |
| LA-01 open and use | panel, full page and separate tab at 360, 785 and 1366 px; keyboard through **Chart elements**; no Generate step (browser) |
| LA-02 which records | 120 rows on three pages: grid, statistics, chart, CSV, HTML, Excel and notebook input for the three scopes (browser); pipeline tests |
| LA-03 live updates | draft, discard, save, conflict, refused save, change from another connection, database unavailable and back (browser); generations, cancellation, timed rereads (tests) |
| LA-04 to LA-09 charts, statistics, formulas, trends, uncertainty, labels | numeric tests against reference values; a label pinned by clicking a bar survives sort and filter (browser) |
| LA-10 save, reopen, export | saved view restored on a new page and from the analysis address; files read back with `csv` and `openpyxl`; a filter changed during an export (tests and browser) |
| LA-11 sample database | rebuilt and compared with the shipped file; setup repeated, concurrent, interrupted, in a folder with spaces and non-ASCII characters; chooser and examples (browser); every reference value of the room case within 1e-8 |
| LA-12 delivery | package data and freeze script checked by a test; see "Still open" |
| LA-13 notebook | real kernel: run, interrupt, restart, death, typed values, stale cells, reviewed write with conflict and rollback; pages (simulated user and browser); import and export |
| LA-14 tonal component | the notebook run from a clean kernel on both sides of the 5 dB threshold and with a missing neighbour |

## Still open

- **Packaged builds** on Windows x64 and macOS ARM64: not built and not run in
  this work. In particular: the kernel started by the frozen executable with
  `--notebook-kernel`, the sample database found as a resource, the smoke test
  `scripts/smoke_desktop.py` on these pages.
- **Native window**: **Open in another window** starts a second native window
  from a separate process. Not exercised by any automated check on either
  system. On macOS, whether a notebook kernel shows a second Dock icon.
- **Installed-product checks** 1 to 11 in [packaging](packaging.md).
- **Server databases and SQLCipher**: see the skipped tests above. Live
  analysis, exports and notebooks use the same query and write code as sheets
  and reports, but they were run on SQLite only.
- **Safari and WebKit**: the browser checks ran in Chromium on both systems.
  The macOS desktop application displays pages with WebKit, which only the
  smoke test of a packaged build exercises.
- **Real second monitor**: the separate view was checked as a second browser
  page, not on a second physical screen.
- **Numpy, pandas, matplotlib in a notebook**: displayed when present in a
  source environment by code that was not run, because none of them is
  installed here. They are not in the installers.
