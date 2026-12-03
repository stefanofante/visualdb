# dbvisual

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![UI: NiceGUI](https://img.shields.io/badge/UI-NiceGUI%203.x-0b7285.svg)](https://nicegui.io/)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-c72e49.svg)](https://www.sqlalchemy.org/)
[![Source tests](https://github.com/stefanofante/visualdb/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/stefanofante/visualdb/actions/workflows/tests.yml)

A **local**, self-contained application to build **forms, sheets (grids) and reports**
over existing databases, in the spirit of Visual DB. It runs entirely on the installation
machine: no cloud, no remote account, no multi-tenancy. The *target* databases may be local
or remote, but the app and its metadata always stay local.

[Online user guide](https://github.com/stefanofante/visualdb/wiki) · [Changelog](CHANGELOG.md) · [REST API](docs/rest-api.md)

The English user guide walks through opening a database, importing CSV, creating
sheets/forms/reports, inspecting chart data and running the discount notebook,
with real screenshots and downloadable example data. **Help → Online user guide**
opens the Wiki; the bundled Help remains available offline.

Use the query builder to choose the tables and fields for a form, sheet or report.
Reports also accept a read-only SQL query. The same NiceGUI application runs in
a native desktop window or in a browser on `127.0.0.1`. Python notebook cells
run in a separate local process.

![DBVisual illustration showing a form, a data grid and a bar chart on overlapping transparent sheets](docs/dbvisual.png)

---

## Install the desktop application

Open the [latest release](https://github.com/stefanofante/visualdb/releases/latest)
and choose the file for your operating system under **Assets**. Both packages
include Python and the application.

| System | File under Assets | Installation |
| --- | --- | --- |
| Windows 10 or 11, x64 | File ending in `Windows-x64-Setup.exe` | Double-click the installer, then open **DBVisual** from the Start menu. It installs for your Windows user and supplies the WebView2 runtime offline. |
| macOS, Apple Silicon (M-series) | File ending in `macOS-arm64.dmg` | Open the disk image, drag DBVisual into Applications and open it from there. |

The Windows installer for 1.2.2.0 is unsigned.
The Mac application has no Apple notarization. Upgrades retain the per-user
data directory shown in **Settings**.

**From a Git checkout in VS Code**, fetch the tags, select the published release
tag in the branch picker, then run the download helper from the repository root.
It writes both installers to `installers/<tag>/` in the Explorer sidebar.

```sh
git fetch origin --tags
```

After selecting the release tag:

```sh
python scripts/download_installers.py
```

Use `py` on Windows or `python3` on macOS if your interpreter uses that name.
The download helper uses Python 3.11 or newer. You can also save the two files
directly from the table above.

SQLite and DuckDB work locally. SQL Server needs a suitable system ODBC driver.
The standard packages omit optional SQLCipher. Paradox files require a separate
adapter and cannot currently be opened. [Package details](docs/packaging.md)

## Start with a local database

Open **Connections → Create database**, choose **SQLite** or **DuckDB**, enter
a file name and choose a folder. DBVisual creates the file and saves its
connection. To open an existing file, choose **New connection**, select **SQLite**
or **DuckDB**, and click **Browse…** beside **Database file**. Select the file
and click **Open**. Keep the suggested connection name or enter your own, then
click **Test** and **Save**. Desktop mode uses the system file dialog. Web mode
lets you browse local folders. You can also paste a path in either mode. The pencil
icon edits a saved connection.

The **Menu** button at the top left opens the side navigation on small screens.
Choose **Sheet** to work with records or **Database** to manage tables.

To load a CSV, open **Database**, select the destination connection and click
**Import CSV**. Enter a new table name and choose a UTF-8 file with a header
row. Say how the file is written: columns separated by commas, semicolons or
tabs; point or comma as decimal separator; dates as `2026-12-31`, `31/12/2026`
or `12/31/2026`; 24- or 12-hour times. Each column gets the type every one of
its values can be read as: whole number, decimal number (`12,50` is stored as
12.50), date, time, otherwise text. Codes with leading zeros such as `00123`
stay text, and any column can be kept as text. A preview shows the result
before the table is created. The primary key is chosen among the columns whose
stored values are all present and different.

DBVisual itself shows numbers, dates and times in one form (`1234.50`,
`2026-12-31`, `13:30:00`), whatever the regional settings of the computer. Other
conventions are chosen per file, in CSV import and in the CSV export of a table.

Under **Primary key**, choose a column with a distinct value on every row and
no missing values. This lets you edit the imported records in a sheet. Choose
**No key (browse only)** for a read-only preview. Click **Review DDL** to
inspect the proposed table, then **Execute** to create and load it.

## Running from Python

After installation (see below), start the app from the entrypoint:

```powershell
python main.py --mode desktop      # default preference: native window when pywebview is available
python main.py --mode web          # local web app at http://127.0.0.1:8080
```

Or via the installed command:

```powershell
dbvisual --mode desktop
dbvisual --mode web --host 127.0.0.1 --port 8080
```

Desktop mode chooses a free port unless `--port` is supplied. Web mode defaults to 8080.
Both modes accept only loopback bind addresses. If pywebview is absent, including a typical
Linux source installation, startup warns on stderr and falls back to web mode. Use
`127.0.0.1` or `localhost`; the current Host middleware rejects IPv6 loopback headers.

> **Note on NiceGUI and native mode.** NiceGUI is pinned to `>=3,<4` in `pyproject.toml`:
> with this series `ui.echart` (charts) and `ui.aggrid` (grids) also render correctly in
> native desktop mode. If, after an upgrade, the native window shows a blank page, pin a
> known-good NiceGUI 3.x version and update this note.

---

## Install from source (venv)

Requirements: **Python >= 3.11**.

```powershell
# from the project folder
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate         # Linux / macOS

# install the core + test tools (SQLite is built-in, no external driver required)
pip install -e ".[dev]"
```

For source installations, add the drivers required by your database:

```powershell
pip install -e ".[postgresql]"      # or mysql / mssql / oracle / duckdb
pip install -e ".[all-drivers]"     # all drivers at once
```

### Supported dialects and drivers

| DB | Driver | SQLAlchemy URL |
| --- | --- | --- |
| PostgreSQL | `psycopg` (v3) | `postgresql+psycopg://` |
| MySQL/MariaDB | `PyMySQL` | `mysql+pymysql://` |
| SQL Server | `pyodbc` | `mssql+pyodbc://` |
| Oracle | `oracledb` | `oracle+oracledb://` |
| SQLite | built-in | `sqlite:///path` |
| DuckDB | `duckdb_engine` | `duckdb:///path` , `duckdb:///:memory:` |

---

## Architecture

Monolithic NiceGUI app. Layers:

```mermaid
flowchart TD
    UI["dbvisual/app<br/>NiceGUI UI: shell, pages, components, services"]
    META["dbvisual/meta<br/>metadata store (SQLite) - secrets (keyring/Fernet) - attachments"]
    CORE["dbvisual/core<br/>connections - introspect - queryspec - compiler - crud - schema_ddl"]
    DB[("Target databases<br/>PostgreSQL - MySQL - SQL Server - Oracle - SQLite - DuckDB")]

    UI --> META
    UI --> CORE
    CORE --> DB
    UI <--> KERNEL["Local Python notebook kernel"]
```

- `dbvisual/core/` - DB-agnostic engine (SQLAlchemy Core 2.0):
  - `connections.py` - multi-dialect `Engine` creation + connection test; optional
    `session_settings` (Postgres RLS) and file `encryption_key` (SQLCipher / DuckDB).
    SQLite connections enforce foreign keys; DuckDB connections cannot reach other
    files or URLs from SQL.
  - `introspect.py` - schema reflection: tables, columns (type/nullable/pk), foreign keys.
  - `queryspec.py` - Pydantic v2 query-spec models (JSON serializable).
  - `compiler.py` - compiles a `QuerySpec` into a `sqlalchemy.select()` with bound parameters.
  - `crud.py` - generic insert/update/delete + transactional master-detail, optimistic
    locking, and an optional CRUD event dispatch (`events.py`) for webhooks.
  - `readonly.py` - accepts a single `SELECT` and runs it read-only where the
    database supports it.
  - `schema_ddl.py` - multi-dialect DDL composition and execution (Database page).
- `dbvisual/meta/` - local persistence: metadata store (SQLite via `platformdirs`),
  encrypted secrets (`keyring` + `cryptography.Fernet` fallback), local attachment storage.
- `dbvisual/app/` - NiceGUI UI (shell, pages, components) and app services,
  including the checks every saved definition must pass (`definitions.py`).
- `main.py` - entrypoint (`--mode desktop | web`).

The query builder binds filter values as parameters. A sheet or form can write
to its main table. Joined columns provide read-only lookup values.

DBVisual is a single-user desktop application without accounts. Whoever uses the
installation can read what it stores and do what its database logins allow, and a
report definition can read anything its connection can: review definitions you
receive from others before opening them. Attachments, snapshots and the metadata
store are ordinary files in the per-user data directory.

---

## Features

### Connections and schema
Create, edit, test and remove saved connections (type, host, port, database, user,
driver options such as the SQL Server ODBC driver, passphrase for encrypted files),
and browse their schema. A failed test says whether the driver is missing, the file
is not a database of that type or the server refused the connection. A saved
connection never creates a missing file. Existing SQLite UNC paths are preserved.
**Schemas** accepts one schema name per line; empty uses the default schema. Selected
schemas have qualified table names. Reflection includes read-only views, including on DuckDB.
Existing metadata stores are migrated automatically without losing profiles.

### Sheet (editable Excel-like grid)
`ui.aggrid` grid rendered from a saved sheet definition. Only `main_table` columns are
editable; related columns are read-only. Batch save in a single transaction with
**optimistic locking**; TSV copy/paste and a spreadsheet-safe CSV export. Cell
validation rules, computed (formula) columns, a totals row and **attachment** columns
(files on disk via the local attachment store, metadata JSON in the cell) are set in
the sheet's **Definition** editor. Totals are exact for integers and decimals.
Generated database columns are read-only, and names containing dots remain literal.
TSV copy follows filters and sorting; empty pasted cells become NULL. Boolean text accepts
TRUE/FALSE/1/0; invalid integer values are rejected. Formula inputs convert canonical decimal
text only, preserving codes such as `007`; Decimal formula inputs remain floating-point.
Optimistic guards cast floats to the column type and omit types without safe equality,
so a concurrent change confined to an omitted column cannot be detected.

### Forms and visual design
Prev/next record navigation with date, time and date-time pickers chosen from the
column type. Transactional save with optimistic locking. Input types, **available
values** (label != value), defaults, per-field validation, cross-field submit rules,
conditional form rules and attachment fields are set in the form's **Definition**
editor.

Open **Form → New form**, choose a connection and query fields, then select
**Record editor** or **Results and dashboard**. Save and open the form, then
choose **Edit layout**. The designer has available fields, a page canvas and
properties for the selected element. Drag fields onto the page, place them side
by side, drag the bottom-right handle to resize, and edit their labels. Add titled
sections to group fields. Arrow keys move the selected element; Shift+Left/Right
resizes it. Labelled movement and width buttons provide the same operations.

Result forms combine **Filter**, **Summary**, **Detail table** and **Chart** blocks.
Choose saved sheets/reports as sources and saved analyses for formulas and charts.
Link filters to particular blocks, or leave their targets empty to affect all.
Each block identifies its source, aggregation and filtered row count. **Show source
rows** and chart-point details explain the contributing records. Blocks use all
loaded source rows after the form's filters, independently of another editor's page
or selection. The designer exposes a source row limit (50,000 by default); a limit
reached is shown as a partial result. Date filters accept ISO `YYYY-MM-DD` text.

**Preview** uses the final renderer with writes disabled. **Save layout** stores
only the definition and checks for concurrent changes. **Cancel** retains the
previous definition. Existing record forms retain their field configuration,
validation, rules and optimistic record-save review. Narrow windows stack elements
in the author's reading order.

Try **Sample database → Sales, costs and margins → Open form: Sales and margins**.
Choose a period and sales area to compare revenue, production cost and gross margin,
margin by product and sales detail. These blocks reuse the existing commercial
formulas. The example is an ordinary saved form under **DBVisual Demo**: use
**Edit layout** to modify it. Reopening Sample database preserves personal changes.

### Editing and form layout

In a saved sheet or form, open **Query settings** to bind filters to field values.
Sheet and form prompts can offer dropdown choices that depend on an earlier
answer. Required prompts delay retrieval until filled. **Apply filters** starts at the
first page. Change the page size before applying. Sheets search, total, copy and
export the loaded page. A table without a primary key has a bounded preview.
**Save** previews the transaction. If a record changed, the editor shows the
original, local and database values and asks which to keep. On a form, **Edit
layout** opens the visual designer on a twelve-column grid. **Definition**
opens the complete definition as JSON, checked before it is saved; the in-app
Help lists the settings. **Back** and the menu ask before discarding unsaved edits.
Sheet, form and master-detail page reads, counts and saves run in worker threads with
controls disabled during the operation. Encrypted DuckDB readers use independent connections
and cannot interfere with an in-progress save.

### Report (read-only)
Build a query or supply read-only SQL. Custom SQL binds only declared parameters outside
quoted text; colons in JSON literals, PostgreSQL slices and casts need no manual escaping.
A trailing comment after a semicolon is accepted, as are VALUES and DuckDB's read-only
PIVOT, SUMMARIZE and DESCRIBE statements. Enter report parameters in text fields,
separating multiple values with commas. The report loads up to 50,000 rows by
default and indicates when the query returned more. Search those rows or group
them at several levels, with subtotals and groups sorted by caption or subtotal.
Integer and decimal sums retain their precision.

CSV export and HTML or Excel snapshots use the displayed rows. In the plain
grid this includes column filters and sort order. Grouped exports include
subtotals and preserve columns whose names match internal grouping fields. Excel
writes timezone-aware dates/times as ISO text with offsets, unsupported values as text,
and removes illegal text controls. **Analyze** opens charts and statistics of the loaded data.

### Analyze (live charts and statistics)
**Analyze** on a sheet or report opens charts, statistics and calculated columns
beside the grid, full-page or in another window. Choose **All filtered rows**,
**Current page** or **Selected rows**. On a sheet, the first option reads across
pages up to 50,000 rows. On a report it uses the rows loaded under the chosen
report limit. The chart and statistics follow parameters,
search, column filters, selection and, on a sheet, unsaved edits (marked
**Preview**), with no Generate or Reload step. A save in DBVisual updates every
open analysis; changes made by other programs are found by a timed reread.
Charts: columns, bars, line/time series, XY scatter, histogram, pie, with trend
lines, uncertainty bars whose meaning is stated, and data labels that stay on
their record. Analyses are saved with the sheet or report, together with the
search, column filters, sort order and selected rows with stable keys. The chart
exports as PNG or SVG, and **Chart data (CSV)** exports the points drawn.
**Export rows** captures the result on screen when the format is chosen. CSV
and clipboard text contain the table. HTML and Excel also record the scope,
filters, sort order, preview status and statistics.

### Sample database
**Sample database**, the last entry of the side menu, copies `DBVisual_Demo.sqlite` into your
data folder on first use, registers it and lists editable examples,
each with **Open analysis** or **Open notebook**, and **Open data**: measured T20 with replicate error bars,
predicted reverberation time of a room with editable formulas (the numbers of a
supplied workbook), optical transmittance and a calibration line, sales, costs,
gross margins and material purchases, a discount-impact notebook, and a notebook that screens third-octave
spectra for candidate tonal components. It works offline; the copy is yours to
edit and is kept.

### Notebooks (Python)
**Notebook** in the menu, or **Open in notebook** on an analysis, opens a local
Python notebook: ordered Python and Markdown cells with Run (Shift+Enter), Run
all, Interrupt, Restart kernel and Clear outputs. Cells run in a separate local
process with the current user's permissions. The desktop packages include the
Python runtime. A notebook reads the rows of a sheet or report through
`dbv.read()` with exact decimals, dates and empty values, shows tables and
charts with `dbv.publish()`, and proposes writes with `dbv.apply()`, which are
saved by choosing **Write to database** in **Review write**. Notebooks are Jupyter v4 `.ipynb` files:
import and export work with other tools, and opening one never runs its cells.
The packaged application offers the Python standard library.

### Saved views
Sheets and reports can save named **views** (search text and grouping) as `private`
(listed only for the current identity) or `shared` (listed for everyone), optionally
`locked` against changes and deletion. Stored in the local metadata store; load, lock
or delete them from the *Views* dialog.

### Master-detail
A master form plus one or more linked detail grids. The detail query has exactly one
parameter bound to the master PK. Master + all detail edits commit in a single transaction
(`crud.save_master_detail`); a new master PK is propagated to new detail FKs. Moving to
another master record asks before discarding unsaved edits.

### Database tab (schema / DDL)
Visual schema browser and editor. Every change composes DDL and shows the exact SQL in a
"Review and execute" dialog; execution only after explicit confirmation (double confirmation
for destructive operations). CSV import with typed columns, format options and an
optional primary key, CSV export (exact, or escaped for spreadsheets, in the format
chosen), FK relationship diagram (`ui.mermaid`), and an optional
AI-proposed `CREATE TABLE`. The DDL channel is separate from `ensure_readonly`.

### Applications
Lists every application with its sheets, forms, reports and master-detail definitions:
open, rename, edit as JSON, delete. Deleting asks first and names the saved views and
webhooks that go with it.

### Local REST API

Use **Settings → Local REST API** to issue a token for one application. A client
can list, export, create, replace or delete definitions. Conditional writes use
ETags so an update from another editor must be reviewed before retrying.
[Endpoints and PowerShell example](docs/rest-api.md)

### Automation / Webhooks
After a committed create/update/delete, an HTTP POST (JSON) is queued for the configured
`http(s)` URLs (Zapier/Slack/Discord/custom) and sent in order without delaying the save.
Delivery is best effort. Body placeholders `{{field}}` / `{{field:formatted}}` /
`{{field:bare}}`. Webhook URLs are stored as secrets; **Test** reports the endpoint's answer.

### Row-Level Security (PostgreSQL)
PostgreSQL enforces the configured policies. An RLS-enabled sheet or form requires a
local identity email. DBVisual passes it in the session setting `app.current_user_email`.
The email is self-declared and not verified: it separates the views of cooperating
users and does not authenticate a person. Configure a database role subject to the
applicable policies (not a superuser, `BYPASSRLS` role or table owner).
Reports and master-detail do not pass the local RLS identity. Policies that depend on
`app.current_user_email` can return no rows or fail there; use an RLS-enabled sheet or form
when the policy requires the declared identity. Configure it only in Settings.

### AI assistant (optional, off by default)
Natural-language to read-only SQL for Reports via a chosen LLM provider (Claude / OpenAI /
Gemini / DeepSeek) with a user API key stored as a secret. Generated SQL is always shown for
review and validated by `ensure_readonly`; it is never executed automatically. The request
text and schema names are sent to the provider, never row data. Anthropic defaults to
`claude-sonnet-5-5` and Google to `gemini-flash-latest`; OpenAI and DeepSeek defaults are unchanged.

### Settings page (`/settings`)

**Language** offers **System**, **English**, **Italiano**, **Français**, **Deutsch**,
**Español** and **Português**. Each language keeps its own name. System shows the
detected language and is the default for new and existing settings files without
a language choice. Desktop uses the primary Windows/macOS UI language, independently
of regional number/date formats. Web mode uses the browser's primary language.
Regional tags use their base language (`de-CH` → Deutsch, `pt-BR` → Português).
An unsupported or unavailable primary language uses English immediately; Japanese
followed by Italian therefore uses English. Explicit saved choices take precedence.

Changes apply immediately to mounted pages and detached charts. Open databases,
drafts, selection, filters and notebook kernels/outputs stay in place; changing
language alone reads no database rows and executes no cells. The local catalogs
and translated Help work offline. Real identifiers, data, formulas, Python/SQL and
user-authored content remain unchanged. Numbers and ISO dates/times retain DBVisual's
fixed conventions; CSV interpretation and export still follow the explicit options.
The installer and GitHub Wiki remain in English.

Validate catalogs with `python scripts/check_translations.py`. Run
`python scripts/browser_designer_localization.py` after installing Playwright and
Chromium to exercise design, sample calculations and live language changes.
Manage application REST tokens, the AI provider and API key, and the identity
email used for PostgreSQL row-level security. **General** sets the preferred
startup mode and shows the user data folder.

Use a decimal point in numeric query parameters, for example `12.50`. In a
form, enter dates as `2026-12-31`, times as `14:30:00` and date-times as
`2026-12-31T14:30:00`. DBVisual has no application-wide regional format setting.

### Help and About
In-app **Help** page (Help button in the header): a self-contained, navigable HTML manual
covering installation, per-dialect database configuration and every page button by button.
The **About** page (`/about`) includes the author, license and online manual.
Open **Diagnostics** there to copy or save the installed versions, database drivers
and data-folder paths when reporting a problem.

---

## Encrypted local file databases

Optional passphrase-encrypted local file DBs:

- **SQLite (SQLCipher)**: dialect `sqlcipher`; the key is applied with `PRAGMA key`. Requires
  a separate SQLCipher driver (`pysqlcipher3` or `sqlcipher3`); if missing, the option is
  disabled with a clear message (no crash).
- **DuckDB**: native encryption (DuckDB >= 1.4) via `ATTACH '<file>' (ENCRYPTION_KEY '<pass>')`
  applied over a single `StaticPool` connection.
- The passphrase is a **secret** (`enckey:<id>`), never in clear text in the metadata store.

> Packaging note: SQLCipher is not the standard SQLite; it must be installed separately and
> included explicitly in a custom PyInstaller build. DuckDB encryption needs no extra driver.

---

## Running the tests

Core tests use **in-memory SQLite/DuckDB**, so they require no external database or
credentials.

```powershell
pytest
```

Server dialect integration tests (PostgreSQL, MySQL/MariaDB, SQL Server, Oracle) are
**opt-in** and run only when the matching environment variables point at a real database;
otherwise they are skipped. CI supplies PostgreSQL and MySQL services on Ubuntu with
Python 3.11 and 3.13 and runs `ruff check dbvisual --select E9,F` as well as pytest.
Windows and macOS jobs retain Python 3.12. See "Integration tests" below.

---

## Integration tests (real servers, opt-in)

Set any of these environment variables to a SQLAlchemy URL to enable the corresponding
end-to-end test; unset variables are skipped:

```powershell
$env:DBVISUAL_TEST_POSTGRES_URL = "postgresql+psycopg://user:pass@localhost/dbname"
$env:DBVISUAL_TEST_MYSQL_URL    = "mysql+pymysql://user:pass@localhost/dbname"
$env:DBVISUAL_TEST_MSSQL_URL    = "mssql+pyodbc://user:pass@localhost/db?driver=ODBC+Driver+18+for+SQL+Server"
$env:DBVISUAL_TEST_ORACLE_URL   = "oracle+oracledb://user:pass@localhost/?service_name=XEPDB1"
python -m pytest -q tests/test_integration_dialects.py tests/test_server_types.py
```

Each test works on a randomly named table that it creates and is the only one it
drops. It exercises only existing APIs end-to-end: a create table via `schema_ddl`
(`compose_create_table` + `execute_ddl`), reflection (`reflect_schema` / `get_columns`), CRUD
with **optimistic locking** (`insert_record` / `update_record` / `delete_record`), a
`compile_select` read-back, and a final drop table.

---

## Packaging (standalone executable)

The [desktop build instructions](docs/packaging.md) cover the Windows x64 installer
and the macOS Apple Silicon disk image. Both package Python with the application.
Pushes to `master` run source tests for code and workflow changes. To build the
installers, push the commit to `release` or select `release` when running the
[Desktop candidates workflow](https://github.com/stefanofante/visualdb/actions/workflows/desktop.yml).

---

## Working with data

Settings → **Appearance** controls **Display density** (Compact, Standard, Large)
and **Theme** (System, Light, Dark). Compact is the default: 13 px cells and 28 px
rows at 100% zoom. Both preferences are saved immediately; System follows OS changes.
Hover or focus a side-menu entry to read its purpose in the bottom status bar.

From **Connections → Open database**, use **View data** on a table to read and edit
its rows without creating a saved sheet. The database stays selected when you return.
Tables without a primary key are read-only. Configure PostgreSQL identity in
**Settings → Identity / Row-Level Security**.

Charts show source columns, per-series formulas/aggregation, units, filters and
contributor counts. **Show chart data** displays the actual plotted values; click a
point, slice, bar or histogram bin to inspect its input rows and exclusions. **Series
settings** remains separate. Resize the divider to compare data and analysis; at
800 × 600 both stay visible, and phone layouts offer Data/Analysis controls.

**Sample database → Sales, costs and margins** opens editable sales, revenue by
sales area, gross margin by product, and purchases by supplier area. January starts
with EUR 300 North and EUR 200 South. Costs attributed to sales and purchase spending
are separate. The **Discount impact** Python notebook explores the extra units needed
to preserve gross margin after a discount; change discount, period or area in its
first code cell and Run all. It publishes the inputs, result table and a horizontal
bar chart, identifies impossible recovery, and keeps the revenue pie available.
Upgrades add the new examples without overwriting personal edits; retired personal
examples are kept under **Archived examples**.

CSV preview uses the destination's actual types for key candidates. SQLite proposes
text when numeric storage/readback would change a decimal; DuckDB keeps exact decimals.
A primary key is optional. Time fractions and scientific numeric notation survive
CSV export/reimport with the same format options.

## Full specification

The authoritative specification lives in [docs/spec.md](docs/spec.md).
[Live analysis, notebooks and the sample database](docs/live-analysis.md) lists
the requirements LA-01 to LA-14 delivered in 1.2.2.0 and the decisions taken
while implementing them, including the acceptance contracts. The checks still to be made on installed packages are listed
in [packaging](docs/packaging.md#installed-product-acceptance).

---

## License

Released under the [MIT License](LICENSE).
