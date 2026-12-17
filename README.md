# DBVisual

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![UI: NiceGUI](https://img.shields.io/badge/UI-NiceGUI%203.x-0b7285.svg)](https://nicegui.io/)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-c72e49.svg)](https://www.sqlalchemy.org/)
[![Source tests](https://github.com/stefanofante/visualdb/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/stefanofante/visualdb/actions/workflows/tests.yml)

[User guide](https://github.com/stefanofante/visualdb/wiki) · [Changelog](CHANGELOG.md) · [REST API](docs/rest-api.md)

DBVisual lets you build forms, edit rows in a sheet and run read-only reports over
local files or a database server. You can trace a chart value back to the rows
that produced it, run Python in a local notebook and link a saved result to a
report or dashboard. The desktop app and offline Help are available in six languages.

In 1.2.6.0, **Home → Open demo database** opens seven examples and the
**ACUSTICA** catalogue. Choose one of its ten workbooks to inspect the source
tabs, edit inputs, recalculate results or start a Python notebook. DBVisual
keeps your changes in a personal copy. Both desktop packages include Python.

The application runs locally. Access to external models, MCP clients and shared
forms is optional. Review [MCP access](#external-assistants-through-mcp)
before granting a client access to database values.

![DBVisual form, sheet and chart](docs/dbvisual.png)

## Install the desktop application

[DBVisual v1.2.5.0 · 15 December 2026](https://github.com/stefanofante/visualdb/releases/tag/v1.2.5.0) · [Checksums and installation details](docs/packaging.md)

The published 1.2.5.0 packages below have separate editions. Starting with
1.2.6.0, install DBVisual once for your platform. Its demo catalogue includes
ACUSTICA. An earlier ACUSTICA installation and its data stay in place.

| Edition | Download | Bytes |
| --- | --- | ---: |
| Standard | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-Windows-x64-Setup.exe) | 356660100 |
| Standard | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-macOS-arm64.dmg) | 84347752 |
| ACUSTICA | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe) | 357679711 |
| ACUSTICA | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg) | 85148201 |

On Windows 10 or 11 x64, run the installer and open the edition from Start.
It installs for the current user and supplies WebView2 offline when needed.
On Apple Silicon, open the disk image and drag the app into Applications.
The Windows packages are unsigned. The Mac apps have no Apple notarization.
Upgrades retain the per-user folder shown in **Settings**.

### Download from a checkout

Run the helper with Python 3.11 or later. It checks the byte count and SHA-256
of each file, including cached downloads, against the GitHub release metadata.
The first command downloads all four published packages to
`installers/v1.2.5.0/`. The other commands select a subset.

```sh
python scripts/download_installers.py --tag v1.2.5.0
python scripts/download_installers.py --tag v1.2.5.0 --edition standard
python scripts/download_installers.py --tag v1.2.5.0 --edition acustica --platform macos
```

For 1.2.6.0 and later the default is one installer per platform. Use
`--platform windows` or `--platform macos` to select one. Omit `--tag` to
request the version in `pyproject.toml` once it has been published.
[Package details](docs/packaging.md) cover filenames and `--print-name`.

SQLite and DuckDB work locally. SQL Server requires an installed ODBC driver.
SQLCipher requires a separate driver. Paradox files require an adapter and
cannot currently be opened.

## Start with a local database

Choose **Home → Open database** and select an existing SQLite or DuckDB file.
The desktop picker opens the file in place. The browser also accepts a path.
DBVisual checks the header, asks for an engine or passphrase if needed and
records the connection only after a successful open. Use **Create database**
to make a new file, or **Connect to server** for a remote database.

**Open** on a recent or saved connection opens **Data**. Press Enter or
double-click the row for the same action. The row menu lets you rename the
alias, edit a profile, locate or copy the path and remove a recent entry.
Removing a saved connection also removes its credentials. Its definitions stay
in the metadata store. For separate role or schema settings use **New connection**.

Check the header and the tab before editing. Files with the same name show the
shortest distinguishing folder. **Properties** shows the full location.
When a file moves, locate the original through **Edit connection**. Open a
replacement or restored copy separately to keep the original definitions apart.

Open a table or view from **Data** or the searchable explorer. Use **Structure**
for schema changes and **Relationships** for foreign keys. Tabs retain open
editors when you return Home. Closing a tab or database asks about pending
record changes. **Restore tabs at startup** in Settings remembers compatible
targets. Reopened tabs read current data. Save edits before exiting.

To import a CSV, select the connection in **Database**, choose **Import CSV** and
enter a new table name. Select a UTF-8 file with a header row. Match the column
delimiter, decimal separator, date order and time format to the file. For example,
`03/04/2026` means 3 April with day first and 4 March with month first.

Check the preview before creating the table. DBVisual infers a type from all
values in each column. With a decimal comma, `12,50` becomes `12.50`. Codes
such as `00123` keep their leading zeros. Select text for a column to preserve
the spelling of each value.

The file options apply to that import or export. In the application, enter
numbers, dates and times as `1234.50`, `2026-12-31` and `13:30:00`.

Under **Primary key**, choose a column with a distinct value on every row and
no missing values. This lets you edit the imported records in a sheet. Choose
**No key (browse only)** for a read-only preview. Click **Review DDL** to
inspect the proposed table, then **Execute** to create and load it.

## Running from Python

After [installing from source](#install-from-source-venv), run a command from the project folder.

```powershell
python main.py "C:\Data\Production.db"  # open an existing file
python main.py --mode desktop      # default preference: native window when pywebview is available
python main.py --mode web          # local web app at http://127.0.0.1:8080
```

If you installed the `dbvisual` command, use either of these forms.

```powershell
dbvisual --mode desktop
dbvisual --mode web --host 127.0.0.1 --port 8080
```

Drop a file onto the native window where the runtime supplies its full path.
To offer DBVisual in **Open With**, run `dbvisual --register-open-with` once.
This optional command adds a per-user Windows handler or creates an **Open with
DBVisual** droplet in the macOS user Applications folder. It leaves existing
file defaults unchanged.

Desktop mode chooses a free port unless `--port` is supplied. Web mode defaults to 8080.
Both modes accept only loopback bind addresses. If pywebview is absent, including a typical
Linux source installation, startup warns on stderr and falls back to web mode. Use
`127.0.0.1` or `localhost`. The server rejects IPv6 loopback addresses in the Host header.

The desktop and web interfaces use NiceGUI 3.x. The supported version range
for the chart and grid components is in `pyproject.toml`.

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

The NiceGUI interface and the database services run in one process. Python
notebooks run in a separate local kernel.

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

### Working from the development branch

The following tools are available in the **1.2.6.0** source on **master**.
The desktop downloads above contain version 1.2.5.0.

- **Import Excel** opens XLS, XLSX and XLSM workbooks locally. Check each range,
  key and proposed relationship before loading. A composite key identifies a
  combination of values. Every field of that key must be mapped.
- **Create application from Excel** uses the saved mapping to generate editable
  objects. In the worksheet map, follow ← to an input or → to a dependent sheet.
  Hidden worksheets participate in calculation. VBA and Excel 4.0 macros stay
  in the original file. DBVisual skips them and never runs them. Cells calling
  unsupported functions and their dependants remain unresolved.
- Use **Measures** to define a formula once and reuse it across the application.
  For a margin percentage, divide total margin by total revenue and multiply by
  100. If revenue is zero, the percentage stays blank. In a result form, select
  a chart point to filter linked blocks. **Explain change** shows which records
  contributed to the difference between periods.
- **Compare** matches records by key. To compare grams on the observed side
  with kilograms on the reference side, enter a factor of 0.001. Check the
  direction and preview each correction in the destination unit. A change to
  the reviewed data requires a new comparison.
- Export an application, map it to local connections on installation and
  launch it with `--runtime` and its installed application ID. Review access
  to each source before enabling edits. Local automation runs while DBVisual
  is open. Check the proposed actions before enabling a rule.
- The assistant can draft application objects from selected fields and check
  existing definitions. Review joins locally. A warning about uniqueness
  alone does not establish that a database contains repeated rows.

See the [functional specification](docs/spec.md) for calculation rules and
supported workflows.

### Connections and schema
Create, edit, test and remove saved connections (type, host, port, database, user,
driver options such as the SQL Server ODBC driver, passphrase for encrypted files),
and browse their schema. A failed test says whether the driver is missing, the file
is not a database of that type or the server refused the connection. A saved
connection never creates a missing file. Existing SQLite UNC paths are preserved.
**Schemas** accepts one schema name per line; empty uses the default schema. Selected
schemas have qualified table names. Reflection includes read-only views, including on DuckDB.
Existing metadata stores are migrated automatically without losing profiles.

### Edit rows in a sheet

A sheet displays the rows returned by its saved query. Edit values in the main
table. Related fields and generated database columns are read-only. A dot in a
column name is part of the name. Use **Definition** to set validation rules,
formulas, totals and file attachments. The cell stores a reference to the file
in the local attachment folder.

Copying rows preserves the current filters and sort order. When you paste
tab-separated values, empty cells become NULL. Use TRUE, FALSE, 1 or 0 for
Boolean columns. Invalid integers are rejected. Formula inputs retain text codes
such as `007`. Formulas use floating-point arithmetic for decimal inputs. Totals
over integer and decimal columns retain their precision.

**Save** applies the batch in one transaction. DBVisual checks for concurrent
changes and compares floats using the database column type. If the database
cannot compare a column reliably, a change to that column alone may go undetected.

### Forms and visual design
Use the previous and next controls to move between records. The column type
determines which date or time picker appears. Open **Definition** to set
defaults, choices, validation rules, conditional fields and attachments.
A choice can display a label while storing a different value. DBVisual checks
the record for concurrent changes before saving it in a transaction.

Open **Form → New form**, choose a connection and query fields, then select
**Record editor** or **Results and dashboard**. Save and open the form, then
choose **Edit layout**. Drag fields onto the page, place them side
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

**Preview** lets you try the form without changing records. **Save layout** stores
only the definition and checks for concurrent changes. **Cancel** retains the
previous definition. Existing record forms retain their field configuration,
validation, rules and optimistic record-save review. Narrow windows stack elements
in the author's reading order.

Try **Home → Open demo database → Sales, costs and margins → Open form: Sales and margins**.
Choose a period and sales area to compare revenue, production cost and gross margin,
margin by product and sales detail. These blocks reuse the existing commercial
formulas. The example is an ordinary saved form under **DBVisual Demo**: use
**Edit layout** to modify it. Reopening the demo preserves personal changes.

**Generate layout** previews a local layout from the selected fields.
Single-column foreign keys can supply lookup controls. Apply the preview,
adjust alignment and sizing, then save. Undo and redo apply to the current
design session. A dashboard summary can show a KPI, gauge, progress bar or
trend. Choose a reference, bands or previous period and inspect contributing
rows. Check the read time and any partial-result warning before comparing
two blocks. Different sources can finish refreshing at different times.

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
Help lists the settings. **Back** and Home keep the editor in its tab.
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
Integer and decimal sums retain their precision. For a margin percentage,
choose the percentage column under **Subtotal field** and select **Ratio of
sums (%)**. Set **Numerator** to margin and **Denominator** to revenue.
**Apply grouping** recomputes 100 × total margin / total revenue for every
group and the grand total. A zero denominator leaves the result blank.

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
**Home → Open demo database** copies `DBVisual_Demo.sqlite` into your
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

Use **Shift+Enter** to run a cell and move to the next one. **Ctrl+Enter**
runs the cell and keeps the cursor in place. On macOS, **Command+Enter** does
the same. **Alt+Enter** runs the cell and inserts a Python cell below it.
**Ctrl+Space** completes variable names and `dbv` calls. The toolbar runs through the active cell or from it,
shows variables and fields, and undoes structural changes. Recover unsaved
code from the local draft when you reopen the notebook.

After a change, run the affected cells in order or restart and execute all
cells. Results become available when the producing cell succeeds. A published
table stores up to 50,000 rows. Browse it in groups of 200. An ordinary table
preview shows the first 200. MCP signals partial delivery within the approved
limit. In the ACUSTICA demos, open a Python notebook from a saved sheet,
report or source tab to inspect rows and formulas.

To reuse a result, call `dbv.publish("Spectrum", rows, x="nm", y="pct",
kind="scatter", source=data)` or `dbv.publish_scalar("Mean", value, unit="%",
source=data)` with the table returned by `data = dbv.read()`. Save and link the
output to a report, then create a dashboard from that report. A sheet formula
can use the scalar picker. Save the notebook after the run. Open reports,
sheets and dashboards recheck linked files, including changes in another
window or process. A linked report checks its source again before export.
Use **Go to cell** next to an outdated result to find the first affected
input. Review the code and run the relevant cells in order. **Clear outputs**
keeps kernel variables alive. Restart the kernel to clear those variables.
If a save conflicts with another edit, export the current notebook before
reopening the saved copy.
Supply row keys for exact contributor links when transforming rows in Python.

On a fresh demo, open **Discount impact**. Set the period to April 2026,
area to `North` and discount to `0.10`. **Run all** gives EUR 900 revenue,
EUR 600 cost and EUR 300 margin. The margin rate is 33.33%. The South sale
has zero revenue, so its margin percentage is undefined. **Optical measurements**
shows the mean transmittance, the reference and the excluded measurement.
Existing demo copies retain their own sales, notebooks and saved definitions.

### Grouping and validation

Choose keys and a display label independently at each level. For example, group by
`product_id` and display `product` to distinguish two products called
Desk lamp. Add a second key for a composite identity. Expand a subtotal to
inspect the rows and save the grouping as a view. In an editable grid,
press F8 to move to the next invalid cell before saving.

### Saved views

Open **Views** to save a search and grouping under a name. A `private` view
appears only for the current identity. A `shared` view appears for everyone.
Lock a view to prevent edits and deletion. DBVisual saves views in its local
metadata database.

### Master-detail

A master form can have several detail grids. Each detail query uses one
parameter bound to the master record’s primary key. Saving a new master copies
its key to the new detail records. DBVisual saves all edits in one transaction
and asks before discarding changes when you switch records.

### Database tab (schema / DDL)

Use **Database** to inspect tables and relationships, import or export CSV
files and change the schema. Review the SQL before executing it, including
any `CREATE TABLE` statement proposed by the assistant. Destructive changes
require a second confirmation. For CSV export, choose the original values or
escape text that a spreadsheet might interpret as a formula.

### Applications

Open an application to find its sheets, forms, reports and master-detail
definitions. You can rename a definition or edit its JSON. Before deleting it,
review the list of saved views and webhooks that will also be removed.

### Local REST API

Use **Settings → Local REST API** to issue a token for one application. A client
can list, export, create, replace or delete definitions. Conditional writes use
ETags so an update from another editor must be reviewed before retrying.
[Endpoints and PowerShell example](docs/rest-api.md)

### Webhooks

After a record is inserted, updated or deleted, DBVisual queues a JSON POST
request for each configured webhook. It sends requests in order after the
transaction commits. Delivery can fail independently of the save. Use
`{{field}}`, `{{field:formatted}}` or `{{field:bare}}` in the request body.
DBVisual stores webhook URLs as secrets. **Test** shows the endpoint’s response.

### Row-Level Security (PostgreSQL)
PostgreSQL enforces the configured policies. An RLS-enabled sheet or form requires a
local identity email. DBVisual passes it in the session setting `app.current_user_email`.
The email is self-declared and not verified: it separates the views of cooperating
users and does not authenticate a person. Configure a database role subject to the
applicable policies (not a superuser, `BYPASSRLS` role or table owner).
Reports and master-detail do not pass the local RLS identity. Policies that depend on
`app.current_user_email` can return no rows or fail there; use an RLS-enabled sheet or form
when the policy requires the declared identity. Configure it only in Settings.

### AI assistant

Open **AI assistant** beside Help, even on Home with the assistant disabled.
**New report → Describe a report** and **Create table** open the same panel.
Write a request, choose the database and select the tables and columns to disclose.
For example, open **Filter spectra** and ask for the ratio of transmitted to
incident power, expressed as a percentage, with zero incident power excluded.
Review the fields and formula, then ask for a chart by wavelength.

**Enable and configure** lets you test a model and return to your draft. A
connection test uses a minimal request without database context. An API test
or query can incur charges. Choose one of these independent options.

- Use a provider key for Anthropic, OpenAI, Google or DeepSeek.
- Select Ollama on this machine or enter an OpenAI-compatible endpoint. An
  endpoint can be remote. Check the URL, model and provider before sending.
- With a compatible native [Codex App Server](https://developers.openai.com/codex/app-server/)
  on PATH (0.177 or later in the 0.x series), choose **Sign in with ChatGPT**.
  Complete the official login. Account and plan determine available models
  and limits. DBVisual uses a separate runtime profile. Conversations here
  have no access to ChatGPT history. Use the account controls to sign out.

The send preview shows the request, permitted schema, conversation context
and destination. Selected rows need an additional authorization for each
send, up to 20 saved rows and 8 KiB. Check the actual values and any code
you include. Start a new conversation when the question changes. Cancel
stops waiting for an answer. Content already delivered cannot be recalled.

Proposals can describe tables, relationships, sheets, forms, report queries,
charts, dashboard indicators, formulas and notebook cells. Review and edit
the proposal, inspect SQL or Python, then choose the destination. A saved
notebook is an unexecuted draft. Review each schema change before confirming.
A database can commit individual DDL statements immediately.

### External assistants through MCP

**Settings → AI & MCP** offers a separate server, off by default. Choose
stdio or Streamable HTTP on loopback. Grant a specific client the minimum
database, field and object access it needs. Review permission to send values
separately. Check the log, test the connection and revoke access in Settings.
The [MCP specification](docs/spec.md#1176-local-model-context-protocol-server)
describes the supported data sources, transports and access limits.

### Shared forms

**Settings → Shared forms** publishes selected SQLite record forms over a
separate HTTPS service. The owner supplies a certificate and private key,
chooses a private address, reviews the published revision and sets fields,
row restrictions, role and expiry. Treat the recipient token as a secret.
Viewers can read authorized rows. Editors can update permitted fields.
Designers can change published labels. CSV export needs its own permission.
Attachments and inserts are unavailable. Revoke a grant or stop the service
to block further requests. The desktop and the REST API stay on loopback.

### Settings page (`/settings`)

Choose **System** or select English, Italian, French, German, Spanish or
Portuguese. The menu shows each language in its own spelling. **System** uses
the primary language of Windows, macOS or the browser. Regional variants such as
`de-CH` use the base language. If the primary language is unavailable, DBVisual
uses English. A saved language choice overrides **System**.

Pages and detached charts change language immediately. Open databases, drafts,
filters, selections and notebook results stay in place. Switching language
does not run queries or notebook cells. Names, data, formulas, code and other
text you entered keep their original spelling. The interface and Help work
offline in all six languages. The Windows installer and GitHub Wiki use English.

In **Settings**, manage REST tokens, model access and the identity email for
PostgreSQL row policies. **General** shows the user data folder and lets you
choose the startup mode.

Use a decimal point in numeric query parameters, for example `12.50`. In a
form, enter dates as `2026-12-31`, times as `14:30:00` and date-times as
`2026-12-31T14:30:00`. DBVisual has no application-wide regional format setting.

### Help and About
Open **Help** in the header to read the offline manual without closing your
editor. The topic index links to connection settings, editing, analysis,
notebooks and troubleshooting. **Online user guide** opens the GitHub Wiki.

**About** shows the author, license and manual link. Open **Diagnostics** to
copy or save the application version, installed drivers and data folder paths.
Review these paths before sending a diagnostic report.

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

Each integration test creates a table with a random name, reads its schema
and exercises inserts, updates and deletions with optimistic locking. It
checks the stored values with `compile_select` and drops only its own table.

Run `python -m scripts.check_translations` to validate the catalogs. With
Playwright and Chromium installed, `python scripts/browser_designer_localization.py`
checks form design, sample calculations and language changes.

---

## Packaging (standalone executable)

The [desktop build instructions](docs/packaging.md) cover Windows x64 and
macOS ARM64. Pushes to `master` run source tests for code and workflow changes.
To build and test both installers without publishing, run the
[Desktop candidates workflow](https://github.com/stefanofante/visualdb/actions/workflows/desktop.yml)
on `master`.

---

## Working with data

Settings → **Appearance** controls **Display density** (Compact, Standard, Large)
and **Theme** (System, Light, Dark). Compact is the default: 13 px cells and 28 px
rows at 100% zoom. Both preferences are saved immediately; System follows OS changes.
Hover or focus a side-menu entry to read its purpose in the bottom status bar.

From **Home → Open database**, use **Open** on a table to read and edit
its rows without creating a saved sheet. The database stays selected when you return.
Tables without a primary key are read-only. Configure PostgreSQL identity in
**Settings → Identity / Row-Level Security**.

Charts show source columns, per-series formulas/aggregation, units, filters and
contributor counts. **Show chart data** displays the actual plotted values; click a
point, slice, bar or histogram bin to inspect its input rows and exclusions. **Series
settings** remains separate. Resize the divider to compare data and analysis; at
800 × 600 both stay visible, and phone layouts offer Data/Analysis controls.

**Home → Open demo database → Sales, costs and margins** opens editable sales, revenue by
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

See the [functional specification](docs/spec.md) for forms, sheets, reports,
analysis and notebooks. The [desktop package checks](docs/packaging.md#installed-product-acceptance)
cover installation, upgrades and startup.

---

## License

Released under the [MIT License](LICENSE).
