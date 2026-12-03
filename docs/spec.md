# DB Visual Builder - Specification

A **local** Python application to build *data-entry forms, sheets (grids) and reports*
over existing databases, in the spirit of Visual DB, but **self-contained**: it installs and
runs on the user's machine. No cloud, no remote account, no multi-tenancy.

> Unless marked *planned* or attributed to the next release, this document describes
> the application as implemented. Release history lives in `CHANGELOG.md`.

---

## 1. Goals

- Software installable and **run locally** on a single machine (Windows / Linux / macOS).
- **BYOD (Bring Your Own Database)**: connects to the user's *existing* databases.
- Covers the three pillars of Visual DB: **Form**, **Sheet**, **Report**.
- **Open, multi-DB architecture**: PostgreSQL, MySQL/MariaDB, SQL Server, Oracle, SQLite, DuckDB.
- Central concept: everything is generated from a **query-spec** (JSON). Form/Sheet/Report are
  just different *renders* of the same spec.
- Provide Excel-like grids and live analysis of sheet and report data, with an embedded
  panel, a full-page view and a linked second window. The
  [live analysis specification](live-analysis.md) defines the next release requirements.
  Every chart exposes its source columns, per-series formula/aggregation, displayed
  scope and exclusions, and opens contributing rows through Show chart data or a
  click. Chart, context, detail and shared exports use the same displayed revision.
- A local Python notebook can operate on scoped database records and publish
  analytical results. Its worked example screens for tonal components. The
  [room-treatment case](examples/reverberation-room.md) uses SQLite data, Sheet
  formulas and a Report and is accessible through the graphical editor.

## 2. Non-goals (explicit)

- Cloud / SaaS product.
- Multi-tenant, billing, remote accounts.
- Cloud sync or cloud storage of user data.
- Replacing the DB administration tool.

> Note: the *target databases* may be remote (e.g. a Postgres on another server), but **the
> application** and its metadata always stay local.

## 3. Conceptual model

There are no distinct "form" and "report" data entities. There is a **query-spec**:

- `main_table` - the main table (the only one updatable in form/sheet)
- `related[]` - related tables via foreign key (read-only)
- `columns[]` - selected columns with aliases
- `filters[]` - parametrized conditions
- `params[]` - parameters (with multi-value and cascade support)

A single compiler turns structured query specifications into `sqlalchemy.select()`.
Reports also support validated read-only custom SQL. A saved analysis belongs to a
sheet or report and describes how to filter, calculate and display its results.

## 4. Architecture & modules

The application ships one desktop entry point. The UI and database services share
the main application. User-authored notebook code runs in a separate local kernel.
The application includes a [local REST API for definitions](rest-api.md). The UI is written in
**NiceGUI** (pure Python) and the same code runs both as a **native desktop window**
(`ui.run(native=True)`) and as a local **web app** (`ui.run()`, bound to `127.0.0.1`).

```
dbvisual/
  core/                  # database layer, no UI and no local state
    connections.py       # SQLAlchemy Engine per dialect; SQLite FK enforcement;
                         #   DuckDB external-access lock; connection test
    introspect.py        # reflection of tables/columns/types; FK detection
    duckdb_catalog.py    # DuckDB reflection through its native catalog
    queryspec.py         # Pydantic query-spec models (JSON serializable)
    compiler.py          # query-spec -> sqlalchemy.select()
    crud.py              # insert/update/delete with optimistic locking; batches
    readonly.py          # single-SELECT check and read-only execution
    schema_ddl.py        # DDL composition and reviewed execution
    events.py            # post-commit CRUD events (consumed by webhooks)
  meta/                  # local persistence
    store.py, models.py  # metadata store (SQLite): connections, applications,
                         #   definitions, saved views, webhooks
    secrets.py           # keyring, or a Fernet-encrypted vault as fallback
    attachments.py       # attachment files on disk, one folder per record
    local_files.py       # atomic file replacement
  app/                   # NiceGUI application
    main.py, cli.py      # app assembly, `dbvisual` command
    shell.py             # header, navigation, unsaved-changes guard
    pages/               # one module per page
    components/          # grid, form field, dialogs shared by the pages
    definitions.py       # checks shared by UI, JSON editor and REST API
    *_service.py         # UI-agnostic logic of sheets, forms, reports, ...
    numeric.py, exports.py, formula.py, validation.py
    rest_api.py          # local REST API for definitions
    webhooks.py          # queued HTTP notifications
    ai/                  # optional LLM assistant
main.py                  # entrypoint (--mode desktop | web)
```

## 5. Technical stack (decided)

- **Python** >= 3.11
- **DB abstraction**: SQLAlchemy Core **2.0** (not the ORM) - introspection via `inspect()` /
  `MetaData.reflect()`. This is the layer that makes everything DB-agnostic.
- **UI = NiceGUI** (pure Python): monolithic application, no separate frontend/backend, no JS
  build. The same code runs **native desktop** (`ui.run(native=True)`, via pywebview) or local
  **web** (`ui.run()`, bound to a loopback address).
  - **Excel-like grid**: community `ui.aggrid` (AG Grid) - inline editing, sorting, filtering
    and row selection. Enterprise range selection is not used.
  - **Embedded charts**: `ui.echart` (Apache ECharts, Apache-2.0): column, line/time-series
    with a sliding zoom window, XY scatter, histogram and pie; PNG/SVG export. *Planned*:
    treemap, bubble charts and choropleth.
  - **Layout/UI**: NiceGUI components with Tailwind classes for clean, responsive interfaces.
- **Validation**: Pydantic v2 (also for the query-spec).
- **Metadata store**: local SQLite, file in the user directory
  (`~/.dbvisual/metadata.db` or the `platformdirs` equivalent). `PRAGMA user_version` versions
  the schema; migrations run in one transaction, preserve existing rows and refuse newer stores.
- **DB credentials**: `keyring` (OS keychain) with a `cryptography.Fernet` encrypted-file fallback.
- **SQL parsing**: `sqlglot`, to accept a single supported read-only query for reports and a
  single `CREATE TABLE` from the AI schema assistant.
- **Packaging**: Windows installer and macOS disk image built with **PyInstaller**
  (`docs/packaging.md`); also installable via `pip install .` + the `dbvisual` command.

### DB drivers (SQLAlchemy URL)

| DB | Driver | URL |
|---|---|---|
| PostgreSQL | `psycopg` (v3) | `postgresql+psycopg://` |
| MySQL/MariaDB | `PyMySQL` | `mysql+pymysql://` |
| SQL Server | `pyodbc` | `mssql+pyodbc://` |
| Oracle | `oracledb` | `oracle+oracledb://` |
| SQLite | built-in | `sqlite:///path` |
| DuckDB | `duckdb_engine` | `duckdb:///path` , `duckdb:///:memory:` |

## 6. UI/UX requirements

Modern layout, designed for daily use by non-technical users.

### Appearance and working with data

- Settings → Appearance offers independent **Display density** (Compact, Standard,
  Large) and **Theme** (System, Light, Dark). First launch uses Compact and System.
  Compact uses 13 px cell text and 28 px data rows at 100% zoom; Standard preserves
  the previous dimensions; Large increases readability. Central tokens control text,
  rows, headers, spacing, fields and toolbars across sheets, forms, master-detail,
  query results, reports, analysis tables and notebooks. Editors and pickers must
  show complete numbers, dates and times while editing.
- Store both preferences in the user's settings.json through app_settings, merging
  with other keys. Missing or unknown values fall back independently. Apply changes
  immediately in desktop and web, restore them on restart, and follow both OS theme
  transitions while System is selected. Update menus, dialogs, Help, grids, selection,
  validation, charts and notebook outputs without recreating editors, losing drafts,
  filters or selections, or rerunning a query or notebook cell.
- An expanded table on Database offers **View data**, reusing the sheet grid and
  pagination without creating a saved definition. Show database and table; tables
  without a primary key remain read-only.
- Sheet and report analysis uses an adjustable divider, initially about two thirds
  data and one third analysis. At 800 × 600 both remain usable together. On phones
  switching data/result preserves selection, filters, sort, page and drafts. Expanding
  a chart for presentation and returning restores the previous divider.
- Distinguish sheet calculated columns and analysis formulas. Each result exposes its
  expression. Formula preview shows record identity, inputs, result, unit and row-level
  errors, selected record first. For `100 * transmitted / incident`, inputs 4 and 10
  show 40%; editing 4 to 5 shows 50% marked as a draft; discard restores 40% without
  implicit database writes.
- Examples offer **Open data**, **Open analysis** and **Open notebook** as appropriate.
  Notebook published table and chart are directly reachable, including table-only
  outputs; support comparison and a larger presentation view.
- Main window title and About heading read **DBVisual <version>**, from the package's
  version source. About and diagnostics include the build revision when available;
  packaged builds capture it during build and need no Git on the installed machine.

### Language and offline localization

- Settings exposes Language with stable values `system`, `en`, `it`, `fr`, `de`, `es`,
  and `pt`, displayed as System, English, Italiano, Français, Deutsch, Español and
  Português. Language names remain in their own language. System also shows the
  effective detected language. The existing settings.json stores the preference;
  a missing key, including upgrades, means System. Explicit choices survive restarts.
- System uses only the primary UI-language preference. On Windows use the preferred
  Windows UI languages, not regional number/date settings; on macOS use the first
  Core Foundation preferred-language entry (AppleLanguages). In web mode use the
  browser's primary language, initially
  negotiated from Accept-Language and confirmed from navigator.languages. Normalize
  regional tags (`de-CH` to `de`, `pt-BR` to `pt`). An unsupported or unavailable
  primary language means English immediately; do not try subsequent preferences.
  Japanese first and Italian second must therefore resolve to English.
- Bundle English, Italian, French, German, Spanish and Portuguese message catalogs
  with stable keys and named parameters, plus translated offline Help. Translate complete Help paragraphs, list items and table cells.
  Named placeholders preserve inline markup and literal SQL or Python. Missing
  translations fall back to English. A mandatory catalog check reports missing or
  extra keys and inconsistent placeholders. No network service is needed to read
  UI text or Help. The GitHub Wiki and installer stay in English.
- Translate application-owned navigation, footer help, dialogs, validation, editors,
  CSV controls, charts and contributor/exclusion explanations, notebooks, built-in
  example chooser titles/descriptions and grid component strings. Never translate
  real identifiers, records, Python/SQL, formulas, user-defined labels/titles or
  saved content. Stored enum values, routes, source references and definition IDs
  are independent of their displayed language.
- Apply a language change to all mounted windows, including detached charts, by
  updating text and component locale resources in place. Preserve open database,
  route, editor instances, drafts, selection, filters, chart revision and notebook
  kernel/output. Language changes alone must not issue database reads or execute
  notebook cells. Localize component labels without changing their option values.
- Language does not change numeric, ISO date/time, decimal or CSV parsing/writing
  conventions. CSV choices remain explicit. Test English-to-Italian changes with
  decimal amounts and an ambiguous date and verify identical stored/exported data.
- Verify fresh and legacy settings, explicit/System persistence, regional tags and
  unsupported primary languages. Keep OS detection separately injectable for tests;
  report real-host Windows checks separately from simulated Windows/macOS choices.
  Browser acceptance holds an edited sheet, executed notebook and detached chart
  open together while changing language. Verify longer German labels in Compact
  density at narrow and normal widths.

### Visual form designer and result forms

- Extend existing `kind="form"` definitions, FormSpec, FieldConfig and the form page;
  do not introduce a separate storage system. Legacy definitions retain field order,
  twelve-column row/width layout, validation, conditional rules, defaults, lookup
  values and read-only/main-table authorization. New layout data is additive and
  uses stable element IDs. Legacy forms open and edit without migration loss.
- Forms offers creation from a database/query source and a visible Edit layout
  command on saved forms. The designer has an available-fields/block palette,
  twelve-column canvas and selected-element properties. Drag fields onto the page,
  place them side by side, resize them, set readable labels and insert titled
  sections. Provide keyboard movement/resizing and equivalent labelled buttons;
  authors must not edit JSON or assign row numbers for these actions.
- Support record fields and presentation blocks: filters, summaries, detail tables
  and charts. Reuse saved sheets/reports/query specifications and saved analyses.
  Each block identifies its source in the designer. Summary/chart properties state
  field, aggregation and row scope. Filters target explicit block IDs, and their
  values are runtime state rather than persisted translated identifiers.
- Record forms use the existing optimistic save/review and field authorization.
  Result forms expose filters and read-only summaries, chart and rows rather than
  record-write commands. Every aggregate/chart opens its contributing source rows;
  filtered scope, loaded count and truncation are visible. Form blocks always use
  all loaded source rows after linked form filters, independently of another
  editor's current page or selection. All displayed blocks use the same frozen
  source/filter result for a refresh.
- Preview and daily use share a renderer. Preview disables all record writes.
  Save layout validates and atomically replaces only the form definition using the
  existing compare-and-replace guard. Cancel discards the designer copy without
  changing the saved definition. A stale designer cannot overwrite another save.
  On narrow windows blocks stack in the author's reading order and labels/values
  remain readable. Switching language never recreates or reloads form state.
- Sample database supplies a normal, editable saved result form named Sales and
  margins (Vendite e margini in Italian). Reuse the commercial data and existing
  revenue/production-cost/gross-margin formulas. Include period and area filters,
  revenue, production cost and gross margin summaries, margin by product, and sales
  detail with source rows. It can be opened in Edit layout and adapted to other
  databases, and existing personal demo changes remain intact on later setup.
- Browser acceptance creates a form, places two fields side by side, saves/reopens
  it and edits a record. A second path filters Sales and margins and compares all
  summaries, chart groups and detail rows with an independent database calculation.
  Also cover legacy rendering, cancel preserving the saved definition, stale saves,
  read-only preview and responsive Compact layout. README and bundled Help describe
  the exact designer/example entry points.

### CSV import and round trips

- Infer presence and key uniqueness on the actual destination type with the same
  conversion as insertion. `1` and ` 1` collide as integers; `00123` remains text.
  Text keeps its whitespace and spelling. A key is optional and both colliding rows
  must import when no key is chosen.
- Decimal inference must account for the destination's storage and readback. DuckDB
  uses the existing DuckDecimal exact binding. SQLite columns whose numeric storage
  or typed readback would alter any decimal are proposed as text in the preview,
  before key evaluation. Never silently cap precision or round digits. Check values
  actually read back, including import → read → export → reimport on both engines.
- Only the newest combination of uploaded file, delimiter, decimal separator, date,
  time and Keep as text may publish a preview or be used by Review DDL. Invalidate
  previous results immediately, including while upload decoding or analysis is pending;
  discard late successes and errors. Verify analyses finishing in reverse order.
- Preserve fractional seconds (up to microseconds) in 12- and 24-hour time and
  timestamp import/export. Numbers exported in any supported CSV format must be
  accepted as numbers by the same format, including exponent notation. Preserve
  codes, reject grouping ambiguity and compare actual database values across a round trip.
- MySQL ordinary text columns compile as TEXT (or a bounded VARCHAR when a length
  is specified); text keys use a bounded type. DDL compilation and any server execution
  are separate checks.

### Repository documentation and verification artifacts

Keep specifications, README, license, changelog, installation and user documentation,
including docs/dbvisual.png and the worked examples and fixtures used by the demo and
tests. Development reviews, plans, notes, checklists, verification reports and benchmark
results do not belong in the repository. Move any still-valid requirement into the
relevant specification before removing its source document. Keep generated reports,
screenshots, logs, test HTML/Excel exports and benchmark output outside the checkout;
ignore specific tool output directories rather than global image/data extensions.

Data integrity also requires collision-free internal grid metadata and query aliases,
accurate outcomes for saved/unchanged/cancelled writes, retryable profile/secret updates,
shared validation at UI and REST boundaries, recoverable corrupt settings and bounded
webhook delivery with visible errors. Integration tests create uniquely named resources
and remove only objects they created. Native file dialogs and installed-package checks
remain distinct from web browser tests; release build identity must work without Git.

**Excel-like grids (Sheet)** - `ui.aggrid`
- Inline cell editing; per-cell validation with invalid cells marked.
- Keyboard navigation, per-column sorting and filtering, as-you-type search.
- "Group by" sorts rows so equal values are adjacent. Collapsible row groups, range
  selection and the fill handle are AG Grid Enterprise features and are not used.
- Negative numbers are highlighted. *Planned*: user-defined conditional styling.
- Batch save of changes in one transaction, after a review dialog.

**Live analysis (Sheet and Report)** uses `ui.echart` for chart rendering.
- Open Analysis beside the grid, switch to a full-page view, or open a linked native
  window on the desktop and a linked tab in web mode. Keep the editor draft in place.
- The [release requirements](live-analysis.md) define the required chart types,
  numerical methods, filter and draft semantics, demo data and exports.
- Retain pivot charts, zoom and the sliding time window on time series.

**Copy / paste (interoperability)**
- **Tables**: copy the grid to Excel/spreadsheet (TSV format) and paste tabular data
  from Excel into the grid as new rows.
- **CSV**: a table export for data exchange (values as stored) and exports for spreadsheet
  users, in which text that would be evaluated as a formula is neutralised.
- **Charts**: save the chart as a PNG image from its toolbar.
- **Definitions**: export and re-import through the Definition (JSON) editor or the REST API.

**General layout**
- Help retains its bundled offline manual and offers **Online user guide**, opening
  the repository's GitHub Wiki in another tab. The Wiki Home identifies the tested
  release/commit and links five repeatable paths: open a database, create SQLite and
  import CSV, create sheet/form/report, inspect revenue chart contributors, and rerun
  the discount notebook. Use verified UI labels, real PNG screenshots and downloadable
  demonstration data; exclude personal data and paths. Publish assets with the Wiki.
- Connections uses **Open database** as the primary action on each saved connection,
  opening Database with that exact connection selected and named and its tables
  loaded. **Browse schema** remains a secondary inspection action. Each table offers
  **View data** without choosing a connection again or saving a sheet. Returning keeps
  the same database open; empty databases immediately offer Create table and Import CSV.
- PostgreSQL identity is configured only in Settings → Identity / Row-Level Security.
  Connections has no identity panel. Operations requiring an absent identity link
  directly to that setting. Interface text follows the language preference described below.
- Each side-menu entry defines one English sentence describing what the user can
  do. Hover and keyboard focus show it immediately in
  a fixed-height bottom status bar. Leaving the menu with both pointer and focus,
  or closing it, restores the previous status. Help never obscures errors or active
  operations, and the footer reserves space so hovering does not shift the grid.
- Provide a labelled Menu control on every framed page. Show the current section,
  support keyboard navigation and let the drawer close on narrow screens.
- New file connections offer a single-file picker (system Open dialog on desktop,
  local folder selection in web mode) and a manual path. Test and Save validate
  the existing file. Create database is the explicit path for creating a new file.
  Display only fields relevant to the selected database type.
- Query builder with automatic joins from FKs. Settings without a dedicated builder
  (validation rules, dropdown values, formulas, totals, report parameters) are edited as
  validated JSON in the Definition editor.
- Destructive actions ask for confirmation and state what else is removed.
- Every action that would drop unsaved edits asks the same question first, in every
  editor: leaving through the menu or Back, moving to another record or page, applying
  filters, and opening the query, layout or definition settings.
- Every editor (sheet, form, report, master-detail, notebook) starts with the way back to
  its list, above its name at the top left: an arrow and the name of the list. It is not
  among the actions of the toolbar.
- The Database page names the database that is open in a selector at the top. **Close**
  beside it closes that database and releases its file; choosing another entry opens that
  one instead; **Open another database** leads to the dialog that adds a database which is
  not in the list. With no database open the page says so and what to do.
- Database → Open database → Open demo database selects the personal SQLite copy
  and opens its example chooser. Offer the same action when opening a new connection.
  First use creates the copy. Reopening preserves the user's data and definitions.

## 7. Security (local context)

**Trust model.** DBVisual is a single-user desktop application. Whoever can use the
installation can read and change everything it stores and everything its database logins
allow. It has no accounts and no login; the "identity" email is self-declared.

- Both desktop and web mode require a loopback bind address. Desktop passes no port by
  default so NiceGUI chooses a free one; web defaults to 8080. An explicit `--port` is retained.
  Without pywebview, desktop startup warns on stderr and falls back to web mode.
- `TrustedHostMiddleware` is installed only by `run()`, allowing `127.0.0.1`, `localhost` and
  `[::1]`. The installed Starlette middleware incorrectly rejects IPv6 loopback Host headers;
  use IPv4 loopback or localhost until that upstream limitation is fixed. This is not authentication.
- **Secrets** (database passwords, file passphrases, LLM API keys, webhook URLs, REST token
  digests) go to the OS keychain, or to a `cryptography.Fernet`-encrypted vault when no
  keychain is available. They are never written to the metadata store or the logs. The Fernet
  key is beside the vault, so anyone with access to that folder can decrypt it.
- A connection profile and its credentials live in two stores without a common
  transaction. `app/connection_profiles.py` orders the writes and undoes the first when
  the second fails: after a failed create or edit the previous profile, with its previous
  credentials, still opens and the operation can be retried; a removal deletes the profile
  first and names any credential it could not delete from the keychain.
  Attachments, snapshots and the metadata store itself are ordinary unencrypted files in
  the per-user data directory.
- **Encrypted local file databases** (optional): SQLite via **SQLCipher** (`PRAGMA key`; requires
  the `pysqlcipher3`/`sqlcipher3` driver, otherwise the option is disabled with a message) and
  **DuckDB** via native encryption (`ATTACH ... (ENCRYPTION_KEY ...)`, DuckDB >= 1.4; verified on
  1.5.x). The passphrase is a secret in `meta/secrets`. Encrypted DuckDB keeps a root
  attachment and independent pooled connections; a reader cannot roll back a writer's transaction.
- **Values are always bound parameters.** Identifiers in composed DDL are quoted with the
  target dialect's rules.
- **Read-only queries** (reports, lookup lists, AI previews): `ensure_readonly` accepts a
  single read-only query (`SELECT`, `WITH`, `VALUES`, and DuckDB `PIVOT`/`SUMMARIZE`/`DESCRIBE`),
  including trailing comments. The query runs in a read-only transaction on SQLite, DuckDB,
  PostgreSQL, Oracle and MySQL/MariaDB. SQL Server has no such mode; there only the parse
  check and the login's privileges apply. A report can read whatever its connection's
  login can read, so **a report definition is as trusted as its author**: review definitions
  received from others before opening them.
- **DuckDB** connections have external access disabled (`read_csv`, `COPY`, `ATTACH`,
  extensions), so SQL cannot reach files or URLs outside the opened database.
- **SQLite** connections enforce declared foreign keys (`PRAGMA foreign_keys = ON`) and a
  saved connection never creates a missing file. SQLite UNC paths use an empty URI authority
  (`file:////server/share/...`) so Windows shares retain their path semantics.
- **AI assistant** (optional, off by default): the request text and schema names are sent
  to the chosen provider, never row data. The answer is validated (`ensure_readonly`, or a
  single `CREATE TABLE`) and always shown for review; nothing is executed automatically.
- **REST API**: per-application bearer token; grants write access to definitions only.
- **Row-level security** is enforced by PostgreSQL, not by the application, and the
  identity it receives is not authenticated (see "Row-Level Security" below).

## 8. Features

All of the following are implemented; details are in section 10.

- **Connections and schema browser**: saved connections (create, edit, test, remove),
  credential storage, schema reflection. `Schemas` stores a list per connection; empty means
  the default schema. A selected schema gives schema-qualified names, including on DuckDB.
  Reflection includes read-only views. The Schemas column is added by metadata migration 1.
- **Sheet**: editable grid from a saved sheet definition; editing only on the main table,
  related columns read-only, reviewed transactional save with optimistic locking, filters
  and paging, TSV copy/paste, CSV export, attachment columns, cell validation, computed
  columns and totals.
- **Form**: single record with prev/next navigation, input types, available values, defaults,
  per-field validation, submit rules, form rules, attachment fields, twelve-column layout.
- **Report**: read-only table and charts; parameters, search, multi-level grouping with
  subtotals, saved views, CSV export and point-in-time snapshots (HTML, Excel).
- **Master-detail**: master form plus detail grids saved in one transaction.
- **Webhooks**: HTTP POST after committed creates/updates/deletes of a sheet or form.
- **Row-level security (PostgreSQL)**: passes the local identity to the session.
- **Database page**: reviewed DDL (create/drop table, add/drop column), CSV import/export,
  relationship diagram, AI-proposed `CREATE TABLE`.
- **Applications page**: applications and their definitions; JSON definition editor.
- **Settings**: AI, identity, startup mode, REST tokens, data directory.
- **Local REST API** for definitions.
- **Packaging** and gated multi-dialect integration tests.

## 9. Non-functional requirements

- No dependency on external services to work.
- Must start with a single command, as a native desktop window or a local web app.
- Typed code (type hints), testable in isolation (in-memory SQLite for the core tests).
- **Large tables.** No screen loads a whole table. Sheets and forms load pages of at most
  500 rows. A report loads up to a row limit chosen in the viewer (1,000 to 200,000,
  default 50,000) and states when the query returned more; its totals, charts and exports
  then cover the loaded rows only. Master-detail keeps 200 master records in memory and
  loads the neighbouring page when the user steps past either end. A table is exported to a
  file batch by batch, and a CSV is analysed and inserted by streaming over its text (the
  uploaded text itself is held in memory).
- **Editor database work.** Page reads, `count_rows`, conflict reads and saves for sheets,
  forms and master-detail use `run.io_bound`. Inputs/buttons are disabled and grids are inert
  during each operation, then restored on success or error. Master-detail's detail reads
  also run in workers. Editor saves remain atomic; no save-cancellation button is offered.
- **Responsiveness and cancellation.** Report queries, table exports, CSV analysis and
  import, schema reflection in the New dialogs and AI requests run in worker threads, so the
  window keeps responding. Loading a report, exporting a table and importing a CSV can be
  stopped: the reading loop stops at the next batch and a statement still executing is
  interrupted on SQLite, DuckDB, PostgreSQL and Oracle. A cancelled import rolls back.
- Large-data operations use bounded pages or streaming batches, support cancellation,
  and keep the interface responsive. Measurement output stays outside the checkout.
- **Known limits.** Webhook delivery is best effort (in-memory queue, no retry after a
  restart). Detail grids load all rows of the current master. PyMySQL and pyodbc cannot
  interrupt a running statement; there a cancel takes effect when the server answers.

## 10. Functional details

### Query builder (shared by sheets, forms and reports)

**Join direction: "many -> one"**
- The **main table** always sits on the **"many"** side; related tables are added **only** by
  following FKs toward the **"one"** side. A related table is allowed **only if** it is on the
  "one" side of a relation with a table **already present** in the query.
- Guarantees **a single row per main record** (no duplicates; correct `count` and aggregations).
- The query builder **validates** the direction using `core.introspect.detect_foreign_keys` and
  **blocks** adding a related table that would sit on the "many" side.
- Only the **main table is updatable**; related tables are **read-only**.
- Every selected column has a unique output name: related columns are aliased
  `<table>_<column>`, with a numeric suffix if that name is taken. A definition with two
  equal output names is rejected.
- A definition written by hand (JSON editor, REST) may name a join column pair that has no
  declared foreign key; the pair is then used as given and one row per main record is no
  longer guaranteed.

**PostgreSQL troubleshooting - "table has no primary keys"**
- SELECT is sufficient for PK and FK reflection on PostgreSQL; `REFERENCES` is not required
  merely to discover constraints. Schema access still requires the appropriate `USAGE`.
- Check that the selected object really declares a primary key, that the selected schema is
  correct and that the connection role can access it. Views are read-only and commonly keyless.

### Sheet

**Optimistic locking (concurrency)**
- On save, changes made by others in the meantime must not be overwritten: a record update must
  **fail signaling a conflict** if the record changed after it was loaded.
- BYOD schema: a version column cannot be assumed. Default strategy:
  `UPDATE ... WHERE PK = :pk AND <comparable_columns> = <original_values>`. If the update affects
  **0 rows** -> **conflict**: the user reloads the record and retries.
- The guard compares original values of comparable editable columns. Float parameters are
  cast to the column's type, avoiding float4/float8 false conflicts. Columns with unsupported equality
  (JSON except JSONB, unknown types, Oracle LOBs and SQL Server text/XML) are omitted from
  the guard; concurrent changes to those columns alone cannot be detected. A dedicated
  version / `updated_at` column is *planned*.
- On a conflict the editor shows, per field, the value originally loaded, the local edit and
  the current database value, and the user chooses which to keep. The retry is guarded by
  the values just displayed. If every change is dropped in favour of the database, the
  editor says that nothing was written.
- Deletes are guarded the same way. A complete primary key is required for every write.
- The guard compares **values, not stored text**. SQLite keeps dates and times as text, and
  one instant has several spellings (`08:30`, `08:30:00`, `08:30:00.000000`, a `T` or a
  space between date and time). A row written by another tool in any of them matches.
- Only the columns whose value differs from the loaded one are written, so saving a
  record leaves the stored text of untouched columns as it was. Saving a form without
  changes reports that there is nothing to save.

**Cell-level validation**
- Per-column rules (`SheetSpec.rules`): required, numeric min/max, email, phone, regex, length.
- Invalid cells are marked visually (red underline).
- **Save is blocked** until all errors are fixed. Pasted empty TSV cells become NULL,
  boolean text accepts TRUE/FALSE/1/0, and integer columns reject invalid or fractional values.
  Dotted column names are literal field names; database-generated columns are read-only on
  inserts and updates.
- A rule that is itself unusable (invalid pattern, unparsable date bound) is rejected when
  the definition is saved and reported as a field error at run time; it never raises.

**Computed columns and totals**
- **Formula** columns (`SheetSpec.formulas`): an expression referencing other columns of the
  same row, recomputed when a cell changes.
- **Column totals** (`SheetSpec.totals`: sum/avg/count) in a **fixed row**, updated on each
  change and consistent with the search box. They cover the loaded page.
- **Limited and safe** formula engine (no arbitrary `eval`).
- Today a formula named after a query column replaces that column's displayed value and, if
  the column is editable, is saved with the row; any other formula is a display-only column.
- Next release: analysis formulas are derived fields. Their values may be filtered, charted
  and exported. They never enter a target-table insert or update.
- **Exact arithmetic**: totals, subtotals and chart aggregates keep integers and decimals
  exact at any width, including `NUMERIC(38, 2)` (`app/numeric.py`); values become `float`
  only when a chart is drawn. Formula results are floating-point. Strings are converted only
  in canonical decimal form (`12`, `-3`, `12.5`); `007`, `1e3`, `nan`, `Infinity`, leading
  plus signs and surrounding whitespace remain text. Decimal formula inputs still become float.
- A number that a 64-bit float cannot show faithfully (more than 15 significant digits, or
  10^15 and above) is displayed in report grids and written to Excel snapshots as plain
  decimal text with all its digits; other numbers stay numeric cells.
- DuckDB `DECIMAL` columns are read and written as decimals without passing through a
  float. SQLite has no exact decimal type: it stores `NUMERIC` as an 8-byte float, so
  amounts beyond 15 significant digits are already rounded in the file.
- Rules, formulas, totals and attachment columns are set in the Definition (JSON) editor.

**Filters and paging**
- Typed, optional or required filters bound to prompts; pages of 25-250 rows ordered by the
  complete primary key. A table without a primary key shows one bounded, read-only preview.

### Form

**Record navigation**
- A form shows the records of a query **one at a time** (navigate **prev/next**).
- Main table **updatable**, lookup columns **read-only**.
- **Query parameter** to select which record to load.

**Input types by data type**
- **Text**: single-line or multiline.
- **Number**: numeric textbox.
- **Date / time / date-time**: ISO text input with calendar and clock pickers, chosen from
  the column's SQL type (`DATE`, `TIME`, `TIMESTAMP`/`DATETIME`).
- **Boolean**: checkbox.
- **Dropdown**: when the column has *available values*.
- A new form gets one automatic field per column; input type, default, available values
  and rules are set in the Definition (JSON) editor.

**Available values (allowed values)**
- Sources: **existing** column values, from a **table**, from a **query**, **manual list**.
- **LABEL != VALUE** support: the dropdown shows a readable label (e.g. an employee name) but
  **saves the ID** in the DB.
- **"allow new values"** option (the user may enter a value not in the list).

**Default value**
- Per-field default value, applied if the user leaves it empty.

**Per-field validation** (same engine as sheet cells)
- required, numeric min/max, min/max length, allowed/forbidden characters, regex, email, phone,
  zip, URL, credit card, and **date** constraints (not before/after, today or after, date of
  birth, etc.).

**Submit rules (cross-field validation)**
- Rules at the **whole-form** level (e.g. "at least one of two fields filled"), **distinct** from
  single-field validation. They block the **submit** if not satisfied.

**Form rules (conditional logic)**
- Enable / disable / hide fields based on the value of other fields.

### Attachment fields (forms and sheets)

- The **file does not go into the database**. Only a **TEXT** field is stored in the DB with the
  attachment **metadata** (`id`, `filename`, `content_type`, `size`) as **JSON**.
- The file **content** lives on **local disk** (local app, no cloud), in a dedicated app
  **attachments folder** (via `platformdirs`): one folder per application, then one per
  record, named from the table and the complete primary key with an encoding that cannot
  make two records share a folder. Files are named by a random id.
- Operations: **upload, download, delete**. Uploads are staged and installed inside the
  save transaction; a cancelled or failed save leaves existing files untouched.
- On **record deletion**, the files listed in the record's attachment cells are removed.
- Files stored by releases up to 1.2.1 (which used a different folder name) are found by id.
- An **existing text field** can be **marked as "attachment"**.

### Report

**Query parameters**
- Declared in `ReportSpec.params` (Definition editor or REST): typed, optional or required,
  **multi-value** as a comma-separated list. Blank optional parameters are left out of a
  builder query and bound as `NULL` in custom SQL.
- **Prompting UI**: one text input per parameter above the report.
- Sheet and form prompts additionally support dropdown choices and **cascading** choices
  (a parameter whose list depends on another); report prompts do so as *planned* work.

**Composite filters**
- `report_service.filter_rows` evaluates **nested AND/OR** condition trees; a UI to build
  them is *planned*.

**What is exported**
- CSV export and snapshots contain the rows the grid shows: after the search box and, in
  the plain grid, after the column filters and sort order set in the browser.

**Charts**
- For the next release, sheets and reports share the [live analysis contract](live-analysis.md).
  It applies to raw observations, grouped summaries and the separately opened chart.
- **Summary / pivot chart**: charts that **aggregate** the data and plot the aggregates (e.g.
  sales by Product on the category axis and Region on the series), distinct from "raw" per-row
  charts.
- **Time-series**: the line chart has **zoom** and a sliding window.

### Master-detail

- **Two queries**: one for the **MASTER** (a normal form) and one for the **DETAIL** (grid).
- The **detail** query has **exactly one parameter**, set to the **master PK**: it loads **only**
  the details of the current master.
- On details: **insert / update / delete**.
- **Commit** of master + details in **ONE atomic transaction** (via `crud.save_master_detail`).
- Covers **one-to-many** (FK on the "many" side) and **many-to-many** (a **junction** table with
  two FKs; workable from both perspectives).
- A detail table needs exactly one FK to the master's **single-column** primary key.
- Navigating to another master, starting a new one or leaving asks before discarding edits.

### Automation / Webhooks

**Purpose**
- When a record is **created / updated / deleted**, send an **HTTP POST webhook** (JSON) to a
  configured URL (Zapier, Slack, Discord, or a custom endpoint).
- **Local context**: webhooks originate from the machine running dbvisual, which must have
  **outbound** network access to the target services. **No inbound server**: outbound POST only.

**Event hook**
- Events are generated by the **`core.crud`** layer (insert/update/delete). A **dispatch**
  mechanism with **optional registrable** hooks/callbacks, without breaking existing core
  API/tests.
- HTTP sending is **non-blocking** and never fails the save. Notifications are queued (bounded,
  dropped and logged when full) and sent by one worker in commit order. Delivery is best
  effort: no persistent outbox, so pending notifications are lost if the process is killed.

**Configuration (per sheet or form)**
- Name, URL, one or more events (`created` / `updated` / `deleted`), body format.
- Persisted in the **metadata store**, bound to the definition. **"Test"** button.

**JSON body with placeholders** (handlebars over the query fields), three "flavors":
- `{{field}}` -> a **valid JSON** value (numbers, booleans, quoted strings).
- `{{field:formatted}}` -> a readable **formatted string**, always quoted (fallback = raw).
- `{{field:bare}}` -> **raw text without quotes** (for insertion inside strings, e.g.
  Slack/Discord).
- **Default** body (auto-includes all query fields, adapts if they change) + **custom** body.
  Custom examples for Slack (`{"text": "..."}`) and Discord (`{"content": "..."}`) using `:bare`
  to stay valid JSON.

**Security**
- Webhook URLs may contain tokens: they are stored as **secrets**, never logged, and removed
  with their webhook, definition or application. Only `http`/`https` URLs are accepted.

### Row-Level Security (PostgreSQL)

**Model**
- RLS is **not implemented by the application**: it is **delegated to PostgreSQL**. The user
  creates the policies in SQL (`CREATE POLICY ... USING / WITH CHECK`) and enables RLS on the
  table (`ALTER TABLE ... ENABLE ROW LEVEL SECURITY`). dbvisual only **passes the identity** of
  the current user to the database.
- Available **for PostgreSQL only**. Other databases are not supported for RLS.

**Mechanism**
- Postgres filters the rows based on `current_setting('app.current_user_email')`.
- dbvisual, on each session/connection, sets `app.current_user_email` with a bound call to `set_config`.

**Prerequisites**
- **User identity**: the app is local **single-user, without login**. RLS requires an identity
  (email) to pass to the DB, declared by the user and persisted locally (`app/identity.py`, via
  `platformdirs`). An RLS-enabled sheet or form requires a nonempty identity to open.
- **The identity is not authenticated.** Anyone using the installation can set any email, so
  policies keyed on it separate the views of cooperating users; they do not protect rows from
  a user who wants to see them. For enforcement between people, give each person a database
  login and write policies against `current_user`.
- **Connection**: must use a Postgres role that is **NOT superuser**, has no `BYPASSRLS` and is
  **NOT the table owner** (those **bypass** RLS). Flagged in the UI.
- **Changing the identity** disposes the cached engines; an RLS editor that is already open
  refuses to load or save until it is reopened.

**Implementation (additive, does not break existing API/tests)**
- `core/connections.py`: an **optional** `session_settings` map applied on each connection
  open (PostgreSQL: bound `set_config` calls). Default: none; no-op on file databases.
- `app/identity.py`: the **current identity** (email) persisted locally, settable from the UI
  (Settings → Identity / Row-Level Security). An empty identity blocks RLS-enabled forms and sheets.
- `app/rls.py`: `rls_session_settings(connection, rls_enabled, identity)` returns
  `{app.current_user_email: <email>}` **only** if the flag is enabled, the connection is Postgres
  and the identity is present; otherwise `{}` (flag ignored on other dialects).
  `open_identity` refuses to open an RLS definition without an identity.
- **RLS** flag per definition (`SheetSpec.rls` / `FormSpec.rls`, default `False`): a checkbox in
  the New dialog, visible only for Postgres connections. On open, the engine is built with the
  RLS `session_settings`. Reports and master-detail do not pass the identity.

### AI assistant

> **Optional feature, disabled by default**. LLM provider of choice (Claude / OpenAI / Gemini /
> DeepSeek) via the **user's API key** (treated as a secret in `meta/secrets`, never in clear text).

- **Reports**: the assistant generates **READ-ONLY SQL (SELECT)** from a natural-language
  description + the reflected schema (table/column names). The answer passes
  `ensure_readonly` and is placed in the editor for review; it is never executed automatically.
- **Database page**: the assistant proposes one `CREATE TABLE` (see "Schema management").
- **Transparency / privacy** (stated in each dialog): the request text and schema names are
  sent to the chosen **cloud provider**, at a per-token cost borne by the user. For reports:
  all table and column names. For Create table: table names and their primary-key columns.
  Row data is never sent. Off by default; explicit opt-in.
- **Integration**: a "Generate with AI" button **only** in the **Reports** query builder (where
  custom queries are allowed), not in the form/sheet builders (which stay structured query
  builders).

Custom report SQL binds only declared parameters outside quoted text. Literal colons, PostgreSQL
array slices and casts are preserved without manual escaping. Generic session settings are
supported on PostgreSQL and MySQL; MySQL text values are encoded independently of SQL mode.
Oracle and SQL Server reject generic settings explicitly; file databases ignore them.
The Anthropic default is `claude-sonnet-5-5`; Google uses `gemini-flash-latest`.
OpenAI (`gpt-4o-mini`) and DeepSeek (`deepseek-chat`) are unchanged.

### Schema management / Database page (DDL)

- **Purpose**: create and manage the DB schema without external tools (like Visual DB's "Database
  tab").
- **Functions in the UI**: create/drop tables, add/remove columns, relationship diagram, CSV
  import/export. `core/schema_ddl` also composes add/drop FK and rename; a UI for them is
  *planned*.
- **One format in the application**: numbers, dates and times are shown and entered in one
  form everywhere, whatever the regional settings of the computer: a point as decimal
  separator, dates as `2026-12-31`, times as `13:30:00`. The conventions of other programs
  are handled where files of other programs come in and go out: CSV import and export.
- **CSV format options** (per import and per export; the defaults are the application's own
  form, so files that were read before are read the same way): column delimiter (comma,
  semicolon, tab), decimal separator (point, comma), order of dates (`2026-12-31`,
  `31/12/2026`, `12/31/2026`) and 24- or 12-hour times. On import the delimiter is proposed
  from the header line, and a decimal comma with a semicolon; nothing else is guessed. An
  ambiguous date such as `03/04/2026` is read in the chosen order only.
- **CSV import**: creates a table whose columns get the most specific type that every
  non-empty value can be read as under the file's format: whole number (32-bit, written
  canonically), decimal number (stored with the digits and the scale written in the file, so
  `12,50` is 12.50), date, date and time, time, otherwise text. A value that would not come
  back as written is not a number: `00123`, `+5` and numbers with thousands separators keep
  their column text. Any column can be kept as text by the user. A preview shows, per
  column, the proposed type and the first values as written and as they will be stored, and
  follows every change of the options.
- **Primary key of an import**: optional, chosen among the columns whose values are all
  present and distinct **as they will be stored**. The analysis converts values with the
  functions the load uses, so `1` and ` 1` (both the integer 1) do not make a key, while
  the codes `001` and `1` (text) do. Without a key the table is browse-only.
- Table creation and row load share a transaction; on MySQL/MariaDB and Oracle, where DDL
  commits implicitly, a failed load drops the table it had just created. A row of the wrong
  length, or a value that cannot be read, is reported with its row and column.
- **CSV export** of a table offers the same format options. In the default form values are
  written as stored and the file can be imported again without options.
- **AI assistant for the schema** (reuses the LLM provider): proposes one `CREATE TABLE` from a
  natural-language description. Any other statement in the answer is rejected.
- **Security (mandatory)**: composed/generated DDL is **never executed automatically**; it is
  always **shown for review** and requires **explicit confirmation**. Destructive operations
  (`DROP`, data-losing `ALTER`) and AI-proposed SQL require **double confirmation** and a warning. DDL is a **separate**
  path from read-only queries: it does **not** pass through `ensure_readonly` (which stays for
  SELECTs).
- **Dialect**: DDL is dialect-dependent (Postgres / MySQL / SQL Server / Oracle / SQLite /
  DuckDB): use SQLAlchemy where possible or per-dialect generation; document the limits.
- **Permission prerequisite**: the connection user must have **DDL** privileges on the database.

**Implementation**
- `core/schema_ddl.py`: `compose_*` (create/drop table, add/drop column, add/drop FK, rename)
  returns the **SQL text**; `execute_ddl` runs it in a transaction = two distinct steps. Logical
  type mapping -> per-dialect SQLAlchemy types. Errors: `DDLNotSupported`,
  `DDLPermissionError` (statement rejected), `DDLFollowUpError` (statement ran, row load failed).
  **Known limit**: SQLite does not support ADD/DROP FK via `ALTER` (use inline FKs in create).
- `app/pages/schema.py`: browser + editor with a **"Review and execute"** dialog (SQL shown,
  **double confirmation** for destructive operations), CSV import/export, FK diagram (`ui.mermaid`).
- `app/schema_service.py`: CSV helpers (infer columns, key candidates, `csv_create_table_ddl`,
  `table_to_csv`), `generate_ddl_via_ai` and `ensure_create_table`.

### Settings (`/settings` page)

Appearance selects Display density and Theme independently and saves them immediately;
the defaults are Compact and System. Menu help appears in the fixed bottom status bar
on hover or keyboard focus. Identity is configured here, not on Connections.

- **Single source** of app configuration; orchestrates the existing modules without duplicating
  them.
- **AI**: `app/ai/settings` + `meta/secrets`. Enable/disable (off by default), provider, model,
  **API key** saved **only** as a secret (`ai:<provider>`); shown as *set/not set* (never the
  value), with replace/delete and **Test** (mockable).
- **Identity / RLS**: `app/identity` - `app.current_user_email` email (required for RLS-enabled sheets and forms).
- **General**: preferred startup mode (`app/app_settings`) and the **user data directory**
  (`platformdirs`) shown read-only for transparency (metadata store, attachments, secrets vault).
- The contextual AI dialogs (`app/ai/ui.py`) read/write the **same** config and the same secrets
  as the Settings page.

### Report grouping with subtotals

- `report_service.group_with_subtotals(rows, group_by, value_aggs, sort_by, descending)` builds a
  multi-level group tree over already filtered rows (so it stays consistent with
  `full_text_filter`/`filter_rows`); per-group subtotals use sum/avg/count/min/max.
- Groups are ordered by **caption** or by the **subtotal** of a chosen field.
- `flatten_group_rows(tree, detail_fields)` produces aggrid-ready rows tagged with `_type`
  (`group`/`detail`/`subtotal`) and `_level` for indentation; the report page renders group header,
  detail and bold subtotal rows in a community `ui.aggrid`.

### Saved views (Sheet & Report)

- New `views` table in the metadata store: `definition_id`, `name`, `scope` (`private`/`shared`),
  `locked`, `config_json`, `owner_identity`.
- **Private** views are filtered by the current identity (match / non-match / empty); **shared**
  views are visible to everyone. The identity is self-declared, so this is a convenience, not
  access control. A **locked** view cannot be changed or deleted until it is unlocked.
- A generic `components/views_ui.py` dialog captures the current config and applies a chosen one;
  the Sheet grid persists search + group-by, the Report persists search + grouping settings.
  Column filters, widths and sort order set in the grid are not part of a view.

### Snapshots (point-in-time)

- `app/snapshot_service.py` freezes the rows shown by the report (see "What is exported")
  into portable, unencrypted files under the `snapshots/` folder in the user data dir:
  - **HTML** - a single self-contained file (inline style and data, no external assets, no DB),
    with the search text and, in the plain grid, the column filters and sort order applied,
    including group subtotals;
  - **Excel** - an `.xlsx` workbook (openpyxl) with detail rows and, when grouping is active,
    group header and subtotal rows.

Excel writes each timezone-aware date or time as ISO text with its offset. UUIDs, JSON, arrays,
binary and other unsupported values become text. Illegal control characters are removed;
section titles are sanitized. Grouping metadata uses collision-free keys, preserving all result columns.

Analysis exports capture one displayed revision, including its scope and preview
status. A saved analysis reopens on current data. See [live analysis](live-analysis.md).

### Multi-dialect integration tests (gated)

- `tests/test_integration_dialects.py` runs an end-to-end round-trip (DDL create -> CRUD with
  optimistic locking -> introspection -> compiled SELECT -> drop) against real servers, on a
  randomly named table that the test creates and is the only one it drops.
- Enabled only when the matching env var holds a SQLAlchemy URL, otherwise **skipped**:
  `DBVISUAL_TEST_POSTGRES_URL`, `DBVISUAL_TEST_MYSQL_URL`, `DBVISUAL_TEST_MSSQL_URL`,
  `DBVISUAL_TEST_ORACLE_URL`.

The Linux source-test job runs Python 3.11 and 3.13 with PostgreSQL 16 and MySQL 8.4 services,
sets both DSNs, runs `python -m pytest -q` and `ruff check dbvisual --select E9,F`.
`tests/test_server_types.py` adds REAL/FLOAT, JSON, timezone, UUID, array, binary and unknown-type
coverage where available. External actions are pinned to commit SHAs. No mypy step or dependency
lock is required by this workflow; Windows/macOS source and desktop jobs retain Python 3.12.

### Packaging

- Both desktop installer filenames include the four-part release version and,
  for a release candidate, its `-rc.N` suffix. Windows upgrades keep the same
  application ID and installed executable name.
- `docs/packaging.md` documents the PyInstaller build (entrypoint `main.py`) and installed-product
  acceptance checks. The required hidden imports are maintained in `scripts/build_desktop.py`
  (DB drivers, `duckdb`, `keyring`, `cryptography`, `openpyxl` and AI modules).
- User data resolves via `platformdirs`, **independent of** the PyInstaller bundle dir
  (`sys._MEIPASS`); SQLCipher degrades gracefully when absent. Guarded by
  `tests/test_packaging_smoke.py`.

### Applications and definitions

- An **application** is a named group of definitions and the scope of a REST token. The "New"
  dialogs create it, if needed, in the same transaction as the definition; with nothing
  chosen the definition goes to `Default`.
- `app/definitions.py` holds the checks applied wherever a definition is stored (New dialogs,
  JSON editor, REST API): existing connection, unique output names, columns and filters that
  refer to joined tables and declared parameters, usable validation rules, a read-only query
  for custom reports, and the single master parameter of a detail query. The checks do not
  contact the target database.
- Deleting a definition removes its saved views, its webhooks and their stored URLs; deleting
  an application also removes its definitions and its REST token. Both ask for confirmation.
- A definition names its connection by id. Removing a connection leaves its definitions in
  place; they report the missing connection when opened.
