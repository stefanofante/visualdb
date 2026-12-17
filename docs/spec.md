# DBVisual functional specification

DBVisual runs on the user’s computer. A user can edit records through forms
or sheets, run reports and trace calculated results to the underlying data.
The application stores its definitions locally. It can connect to a local
database file or to a database server.

---

[Section 12](#12-dbvisual-desktop-priorities) lists the P0 and P1 requirements
for Excel, application measures and desktop workflows.

## 1. Goals

- Run on Windows, macOS and Linux. Distribute desktop packages for Windows
  x64 and macOS Apple Silicon. Support Linux installations from Python source.
- Open existing SQLite and DuckDB files and connect to PostgreSQL, MySQL,
  MariaDB, SQL Server and Oracle.
- Use a shared JSON query specification for forms, sheets and structured
  reports. Allow a report to use validated read-only SQL instead.
- Provide Excel-like grids and live analysis of sheet and report data, with an embedded
  panel, a full-page view and a linked second window.
  Every chart exposes its source columns, per-series formula/aggregation, displayed
  scope and exclusions, and opens contributing rows through Show chart data or a
  click. Chart, context, detail and shared exports use the same displayed revision.
- A local Python notebook can operate on scoped database records and publish
  analytical results. Its worked example screens for tonal components. The
  [room-treatment case](../dbvisual/demo/assets/reverberation-room.json) uses
  SQLite data, Sheet formulas and a Report in the graphical editor.

## 2. Scope

A local DBVisual installation requires no online account. Hosting a subscription
service, billing users, synchronizing databases through a cloud service and
administering the database server fall outside its scope. Users can opt into
external model requests, webhooks and shared forms. Each feature has its own
access settings.

## 3. Conceptual model

Forms, sheets and structured reports share the following query fields.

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
  UI text or Help. The installer uses English.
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
- Provide an editable **Sales and margins** result form in the sample database.
  Use its localized name in the selected language. Reuse the sales records and
  formulas for revenue, production cost and gross margin. Include date and area filters,
  revenue, production cost and gross margin summaries, margin by product, and sales
  detail with source rows. It can be opened in Edit layout and adapted to other
  databases, and existing personal demo changes remain intact on later setup.
- Browser acceptance creates a form, places two fields side by side, saves/reopens
  it and edits a record. A second path filters Sales and margins and compares all
  summaries, chart groups and detail rows with an independent database calculation.
  Also cover legacy rendering, cancel preserving the saved definition, stale saves,
  read-only preview and responsive Compact layout. Offline Help shows where to
  open the designer and the Sales and margins example.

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

### Data integrity and desktop compatibility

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
- Apply the displayed filters and draft state to charts, summaries and exports.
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
  the GitHub Wiki in another tab.
- Home opens existing local files directly, creates files separately and manages
  saved profiles. See sections 11.1 and 11.2 for identity and tab behaviour.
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
- The header identifies the current target. Home and Back retain other tabs.
  Close releases the selected database after confirmation for pending edits.
  Home and Open database offer access to the personal demo and its example index.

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
- **AI assistant** is off by default. Each request shows its destination and
  payload for review. Selected values require separate consent for that send.
  The application validates proposals before offering editor actions. Schema
  changes require explicit review and confirmation of each statement.
- **MCP** uses separate transport and client grants. Every request is checked
  against the current resource, scope, rights and delivery permission.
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
- Check that the selected object declares a primary key, that the selected schema is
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
- **LABEL != VALUE** support: the dropdown shows a readable label (e.g. a product name) but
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
- Sheets and reports use the same analysis scope for raw observations,
  grouped summaries and charts opened in a separate window.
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

The workspace panel, report builder and Create table dialog share the same
provider configuration. The user reviews the context before sending. Proposals
are compiled against the selected local schema. The report editor accepts a
query definition or read-only SQL with declared parameters. Schema proposals
pass through the DDL review flow. See §11.7 for supported scope and limits.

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
- **AI assistant for the schema** proposes typed columns and relationships.
  The schema compiler creates a sequence of single CREATE statements from
  locally validated definitions in dependency order.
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
- **AI and MCP**. Provider configuration includes a model, optional endpoint,
  secret replacement or deletion, connection test and optional account status.
  Client authorization and shared objects are independent of provider choices.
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
status. A saved analysis reopens on current data.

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

- DBVisual ships one Windows x64 installer and one macOS ARM64 disk image.
  Both include the ACUSTICA demo catalogue. The two filenames include the
  four-part release version and, for a release candidate, its `-rc.N` suffix.
  Windows upgrades keep the DBVisual application ID and installed executable
  name. Setup, the installed binary and the application display the same
  version. The macOS bundle exposes its marketing version, build number,
  identifier, executable, icon and the complete four-part DBVisual version.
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

---

## 11. Integrated database workspace, design and analysis

The requirements below define target behaviour. Status notes identify delivered
features and remaining work. Sections 1–10 describe the existing
application unless marked otherwise. These requirements extend the same desktop
application, definitions, query compiler, editors, storage and permission checks.
They apply to DBVisual, including the ACUSTICA demo catalogue.

### 11.1 Opening and identifying a database

**Implemented.** The additive connection_bindings table preserves legacy IDs and stores aliases, resource IDs, file evidence and recent history. A replacement gets a separate profile. A restore that preserves the file ID and creation time cannot always be detected.

Home offers Open database, Create database, Connect to server and Open demo
database. The demo is also available from Open database, never a separate
sidebar item. Show recent resources and saved connections with their alias,
engine, location, last successful use and availability. Open by button, double
click or keyboard. Offer rename alias, edit connection, show in folder, copy
sanitized location, remove from recent and separately confirmed removal of a
saved connection. Removing a recent entry retains the connection and its objects.
Home is reachable from every editor without discarding changes.

A local file opens directly from the native picker, a dropped file, a launch
argument or an optional file association that respects existing defaults. Reuse
the same opening path. Detect SQLite or DuckDB by reliable evidence, ask when
ambiguous and support extensionless files. For a directory, explain the need
for a file and offer Browse this folder. Never create a missing file on open.
Handle encrypted, unavailable, locked, invalid and read-only files explicitly.
Only successful opens update recents. Preserve the separate server setup flow.

Keep saved connection ID, database resource identity, display alias and runtime
session distinct. Bind each editor, task, cache, draft, result and write to its
original context. A name, content hash, embedded UUID or OS file ID alone cannot
identify a local resource. Compare normalized absolute paths with filesystem
case rules and trustworthy file identity where available. Account for UNC paths,
symlinks, junctions and unavailable volumes. Distinct copies stay separate.
On replacement, restore, move or uncertain identity, offer explicit verification
before reusing bindings. Never merge existing configurations silently.

Server matching considers engine, driver, host, port, instance/service, database,
schema, user, role and relevant connection options. Exclude credentials from
matching keys and display. Reuse one unambiguous compatible profile or let the
user choose among profiles or create a distinct one. Preserve legacy connection
IDs. Any metadata migration must be transactional and safe to repeat.

Show the active database, engine, read-only state and pending changes in the
header. Disambiguate names with the shortest unique path or server context,
including user/role or profile where needed. Expose full sanitized details by
keyboard and pointer. Offer switch, open another, properties, copy location,
show in folder where applicable and close.

### 11.2 Browsing and editing objects

**Implemented.** Data, Structure, Relationships, the explorer and mounted editor tabs are available. Restoration reopens compatible targets on demand. Live filters, selection and drafts are session state. Detached analysis windows retain their original session. General detached editors remain planned.

Open on Data, alongside Structure and Relationships. Show tables and views,
column counts and inexpensive row estimates labelled as such. Avoid automatic
full counts. Open rows directly in a paged grid. Keep DDL controls and warnings
with the relevant structure actions. Retain all review and confirmation rules.

Provide a searchable, resizable, collapsible explorer for tables, views, saved
queries where available, sheets, workbooks, forms, reports, master-detail,
charts, notebooks and applications. Show contained objects under their owners
without duplicating definitions. Load branches on demand. Support keyboard use,
creation, opening, properties and permitted rename/delete actions. Refresh after
changes and remember expansion per resource. Keep Home, Help, Settings and About
accessible. Show command hints in the footer.

Tabs preserve object identity, filters, order, scroll, selection, drafts and
results. Distinguish same-name objects across databases in tabs and detached
windows. Support activation, close, close others and optional session restoration.
Ask about unsaved changes before closing affected tabs or a database. Cancellation
leaves work intact. Releasing a connection must not invalidate another open tab.
Detached editors where supported follow the same rules. Ignore superseded results
and never redirect a pending save or notebook run when focus changes.

### 11.3 Local form generation and layout

**Implemented.** Edit layout → Generate layout previews changes offline. Foreign
keys with a single column can use a lookup. Generated record forms also
offer an on-demand picker for unambiguous composite foreign keys with
editable integer or text fields. One selection fills the complete tuple in
the draft. Partial, protected or conditionally disabled keys, custom lists,
unsafe numeric IDs and lists over 500 rows retain manual entry. Layout
history belongs to the current editing session.

Offer Generate layout from the selected table or query in the existing form
designer. Without an AI key or network access, derive a deterministic editable
proposal from field order, types, nullability, constraints, labels, widths and
foreign keys. Use lookup labels with stored keys, suitable editors for dates,
numbers and booleans, and read-only controls for generated or protected fields.
Group related fields into titled sections. Let users choose fields, reorder
sections and preview the result before saving. Unknown types use a safe fallback.

Extend the twelve-column canvas with alignment guides for edges and centres,
equal spacing and sizing, optional snapping and keyboard equivalents. Show
the destination before drop. Keep stable element IDs, focus order and narrow
window layout. Undo and redo layout changes. Regeneration previews the differences
and preserves manual settings, bindings, validation and unchanged blocks. Cancel
leaves the saved definition untouched. The same controls apply to result forms.

### 11.4 Dashboard blocks and live results

**Implemented.** Configure an indicator on a summary in Edit layout. The
previous period is the second most recent distinct value in the filtered
period column. Use dates or sortable period codes. The JSON snapshot includes
each read time, filter values and the loaded rows. Reads can finish at
different times. Interruptibility depends on the database driver.

Extend Results and dashboard with numeric KPI tiles, gauges with named ranges,
progress bars, target comparisons, absolute and percentage changes against a
reference or previous period, and compact trends. Reuse chart, summary, filter
and detail blocks. Each block specifies source, fields, formula or aggregate,
unit, precision, bounds, threshold inclusivity, reference and filter targets.
Warn about overlapping ranges and invalid bounds. Include text or symbols
alongside colour. Show missing, stale, partial and error states separately from
zero. A missing or zero denominator yields an unavailable percentage with a
reason. For a positive reference use (current − reference) / reference × 100.
Require an explicit convention for negative references.

Allow manual refresh and optional per-dashboard periodic refresh, off by default.
Show last successful refresh, prevent overlapping runs, pause hidden dashboards
and cancel pending work on close. Keep the last complete result visible during
recomputation. Publish dependent blocks together for the same filter revision.
Identify independently timed sources. Do not imply a common database transaction
across unrelated sources. Disclose row limits and avoid presenting partial totals
as complete. Never silently change loaded-row scope to full-table scope.

Every indicator, chart point and subtotal opens the contributing records,
source columns, expressions, exclusions and effective filters for its displayed
revision. Preserve exact decimal arithmetic through aggregation. Exports use the
same visible revision and state its scope, timestamp and incomplete results.

### 11.5 Notebook outputs and formulas

A request fixes the cell IDs, their order and the source revisions. Edits to
queued code cancel its execution. Each run records the submitted source digest
and the actual producer revisions of shared variables. The kernel counter
identifies execution order independently of document positions. A new run,
source change, removed producer or invalid dependency order invalidates
dependent computations. Restart clears live variables. Explicit execution is
required before a reactive cell can follow changed input rows in that kernel.

Named results and write proposals become available together on successful
completion. A save while a cell runs excludes pending publications. Completion
marks the document modified. Errors, interruption, source changes and removal
discard pending results. Saved outputs without verifiable execution metadata
remain visible for inspection and require recalculation for reuse.

The table preview holds 200 rows. A publication stores up to 50,000 typed rows
with its row links. A larger publication fails explicitly. The notebook pages
through stored rows in groups of 200. MCP applies the grant and the saved
output checks used by local consumers, then indicates total and partial delivery.

The active cell controls execution ranges, insertion, duplication, movement,
conversion and deletion. Structural undo and redo preserve unaffected editors.
In a Python cell, Ctrl+Enter runs the cell once and keeps focus in its editor.
Command+Enter does the same on macOS. Shift+Enter advances to the next cell
after requesting execution. Alt+Enter requests execution and inserts a new
Python cell below the current one.
The status of an outdated result links to the earliest identified upstream
cell that requires execution. Navigation never executes the cell. Clearing all
outputs asks for confirmation and retains the data dependencies of variables
still present in the kernel. A local source draft can be recovered or discarded.
Recovery carries no outputs or execution permissions.

Each save compares the SHA-256 digest of the bytes originally opened with the
current file under the same advisory lock used for creation, renaming and
deletion. Changes between loading and editor construction cannot silently
replace another user's work. An external writer ignoring the lock can still
race the atomic rename. The digest is internal to the current session.

In the ACUSTICA demos, notebooks can read saved inputs, results or the coordinates,
values and formulas of a source tab. The Python action on the calculation
page uses the selected input sheet. On a data tab it uses only that tab.
New notebooks open with the code ready for review and execution.

**Implemented scope.** Saved table outputs feed reports, charts and result
forms. Sheet formulas can reference saved scalars. Each link resolves the
notebook, cell and output with input and code revisions. A missing dependency
or an input scope that cannot be reproduced blocks reuse. Arbitrary Python
supports explicit row mappings, with input scope as the fallback. Open
reports, sheet formulas and dashboard blocks monitor saved notebooks
and their upstream definitions, including changes by other processes. Folder
scans use file attributes and cache only identifiers. Sheet edits remain in
the draft. Linked report exports revalidate the saved result against the rows
on display. An invalid result or a concurrent grid replacement stops export.
Unrelated database writes and arbitrary filtered inputs may require a reload
or a manual rerun.

A Python cell can publish named scalars or typed tables for use in formulas,
charts, reports and dashboard blocks. Bind by stable notebook, cell and output
IDs. Display type, units, run time, input revisions and current state. Allow
navigation from a result to the producing cell, editable formula and source
rows. For arbitrary Python transformations distinguish input scope from proven
row lineage. Never invent individual contributors. Flag missing outputs, schema
changes, failed runs, cycles and stale dependencies. Invalidate only affected
results. Reuse the notebook's execution policy. Opening a form, importing a
definition or refreshing a dashboard never grants permission to run Python.

Provide a visible formula editor with field and output selection, type checks,
preview on the chosen scope and actionable errors. Preserve existing formulas
on cancellation or invalid edits. Keep the last valid displayed formula and
value together until a successful recalculation.

### 11.6 Group identity and validation in grids

**Implemented scope.** Sheets and reports support nested levels with composite
keys and separate captions per level, subtotals and saved grouping. Grouped
reports compute their grand total from the original filtered detail rows in
the grid and in CSV, HTML and XLSX exports.
Charts support a caption and extra keys for the category axis. Invalid cells
have inline diagnostics and F8 navigation. Only errors attributable to known
fields are marked at cell level. In sheet groups and report groups the ratio
of sums option takes a result column, a numerator and a denominator. The value
at each level is 100 × SUM(numerator) / SUM(denominator) over its detail rows.
Each sum ignores non-numeric and null values independently. Missing sums and
zero denominators give an empty result and sort last. Views store both source
fields. Report CSV, HTML and XLSX include the same percentages. Sheet exports
remain detail exports.

Use a typed key or tuple for each grouping level and a separate display caption
in sheets, reports, charts, dashboards and exports. Support lookup labels and
composite keys. Equal captions never merge different keys. Show a distinguishing
suffix when needed, handle nulls explicitly and flag inconsistent labels for one
key. Persist levels, captions, ordering, expanded groups and aggregate settings
in saved views. Retain the meaning of older views without a caption field.
Support nested expand/collapse, per-level subtotals and overall totals. Recompute
averages and ratios from underlying records. Apply filters before grouping.
Expose contributing rows without losing the group context.

Mark invalid cells in place using an underline, accessible message and keyboard
navigation to the next error. Include cross-field and server errors where the
affected fields are known. Provide a summary for off-screen rows and hidden
columns. Preserve edits and identify the affected record after sorting or
filtering. Block invalid saves without losing valid pending work. Preserve
transaction boundaries, conflict detection and atomic master-detail saves.

### 11.7 Optional AI assistance

**Implemented scope.** The panel offers API, local and account modes. It
compiles tables, report queries, sheets, forms, dashboard blocks, formulas,
charts and notebook drafts. Reports support ordered lookups through
unambiguous many-to-one relationships within the selected scope, typed
filters, one aggregate, numeric row arithmetic and a minimum
group count. Grouping by a category does not add the source record ID.
Dashboard formulas and chart settings belong to the result form. Explicit
row disclosure is limited to 20 saved rows and 8 KiB. Saving a new definition
and inserting a draft cell are supported. General in-place updates of existing
definitions, arbitrary multi-join plans and automatic semantic interpretation
of undocumented columns remain outside this scope.

Extend the existing read-only report SQL and single-table CREATE assistants.
Offer editable proposals for tables, relationships, constraints, query specs,
layouts, sheets, forms, reports, dashboard blocks, formulas and notebook cells.
Select the target database and permitted schema scope explicitly. Show the
provider, data to be sent and possible cost before submission. Keep AI disabled
by default. Use existing secret storage. Never include credentials, row data,
notebook outputs or attachment contents in automatically assembled context.
All manual workflows and local layout generation remain available offline.

Generate typed proposals against the existing definition models. Resolve names
to authorized fields and objects locally. Reject unknown references, incompatible
types, dependency cycles and unsupported dialect features. Show a preview and
changes against the saved version. Allow editing, revalidation, rejection and
explicit acceptance. Recheck target identity, privileges and schema before apply.

Use structured schema proposals for multiple tables, foreign keys and constraints.
Compile locally in dependency order, show exact per-dialect SQL and retain double
confirmation for AI-proposed DDL. Keep the existing single-statement guard.
Explain non-transactional DDL and report partial completion accurately. Never
retry a write automatically. Keep generated queries read-only and parameterized.
Generated Python stays in an untrusted draft until separately reviewed and
explicitly run. Saving a proposal cannot execute SQL, formulas with side effects,
Python, webhooks or external actions.

#### 11.7.1 Entry points and first use

Show a labelled AI assistant button beside Help throughout the desktop workspace,
including Home, even when AI is off. Open a resizable, collapsible right panel
without navigating away or covering the active selection. At narrow widths use
an accessible drawer and restore focus on close. Remember panel width and open
state locally. Support keyboard navigation, Escape to close, visible focus,
both themes, font scaling and the six supported languages. Use the same localized
assistant name in every menu and dialog. Keep all manual commands available
when the assistant is disabled.

Expose a direct “Describe a report” action beside the query builder in New report.
Keep existing report SQL and Create table shortcuts, routing them to the same
assistant with their target and task preselected. Accessible actions include
Create, Explain and Refine where applicable. Users need no knowledge of SQL
to find the assistant. On Home, allow setup and offer a database picker before
a database-specific task. Opening the panel never sends a request.

Use one settings component in the panel, Settings and legacy entry points.
Distinguish disabled, incomplete, untested, testing, ready and failed states.
Allow a request to be drafted before setup. Offer Enable and configure in place,
then provider, endpoint where relevant, suggested or custom model, credential
where required, Test connection and Save. Test the current unsaved values with
a minimal request containing no user prompt or database context. Explain any
possible charge first. Distinguish invalid credentials, unknown model, quota,
timeout and unreachable endpoint with a corrective action. Show only credential
presence, replacement and removal. Never populate a UI input with a stored key.
Changing provider, model, endpoint or key invalidates the test status. After
saving, return to the original draft and selection without submitting it.
Cancelling leaves saved settings and work unchanged.

Keep existing cloud providers. Add Ollama and configurable OpenAI-compatible
endpoints, including local operation without a cloud account. Support a local
service without a key where appropriate. Display the actual destination and
model. A compatible endpoint may be remote. Require HTTPS outside loopback,
keep credentials scoped to the endpoint and never silently fall back to another
service. A local-only configuration must work without external network access.

#### 11.7.2 Context and conversation

Show the disambiguated database, active object, selected scope and provider
above the input. Offer short, localized, editable example requests for each
context. Choosing an example fills the draft without sending it.

| Context | Suggested tasks | Destination |
| --- | --- | --- |
| Database | Explain relationships, propose tables and constraints | Schema preview |
| Sheet | Add a formula, filter records, define an outlier rule | Sheet editor |
| Form | Generate a form, arrange fields, add validation | Layout preview |
| Report | Describe a query, group results, change totals | Report builder |
| Chart | Choose a chart, map columns and series, explain an aggregate | Chart editor |
| Notebook | Draft, explain or correct a selected cell | Unexecuted cell draft |
| Dashboard | Compose indicators, comparisons and filters | Result form designer |

Maintain a conversation per workspace, connection, resource and object or
unsaved draft. Use the latest accepted draft and explicit selections for follow-up
requests. Keep a draft across panel close/reopen within a session. Offer New
conversation, Clear, Cancel request and explicit Retry. Do not persist sensitive
transcripts by default. Switching tabs or databases must never transfer history,
permissions or pending actions to a new target. Drop late replies after cancellation,
context changes or superseding edits. Preserve work on provider failure.

A response can explain, request clarification or propose an editable change.
Show the proposed result in its native editor with the affected fields, changes
and source. Show SQL or code on demand before execution, retaining mandatory
DDL review. Support revise, discard and undo of unapplied draft changes.
Separate acceptance into the editor, execution and saving. A natural-language
instruction to save opens the normal named save flow with an explicit destination
and overwrite confirmation. Never imply that a committed database change can
be undone by a chat command.

#### 11.7.3 Disclosure and authorization

Database rows are excluded by default for every provider. Start with the request and a minimal, visible schema selection.
Allow selection of tables and columns, and explicit inclusion of selected code
or formulas. Before each send, show the destination, exact outgoing user content,
schema, relevant history, exclusions and potential cost in a reviewable preview.
Allow narrowing or cancelling without losing the draft. Prefer generating local
queries or analysis rules over sending records to answer data questions.

Only a separate, deliberate action may attach selected row values. Require
authorized rows and columns, a visible count and size limit, a preview of the
actual values, and explicit permission for that single transmission. Recheck
permissions and source revision immediately before sending. A changed selection,
destination, retry or follow-up requires fresh consent. Never replay attached
values through history, logs, diagnostics or automatic retries. Exclude secrets,
attachment contents and notebook outputs. Treat database content and model
responses as untrusted input. Never expose the assistant through shared forms.

#### 11.7.4 Generality and acceptance scenarios

DBVisual works with arbitrary databases. Derive fields, relationships, types,
constraints, units and possible interpretations from the selected schema and
explicitly disclosed metadata. Ask for clarification when the meaning, unit,
comparison, sample, formula or statistical method is ambiguous. Never infer a
missing field. The same assistant, compiler and editors serve previously unseen
databases and shipped examples. No recognition of fixed question strings,
preassigned queries, simulated production answers, hard-coded table or column
names, or special treatment of demo databases. Domain calculations belong in
application definitions, formulas and notebooks.

Start with a fresh Italian profile at 1366 × 768. Find the assistant from Home,
New report and Create table without opening Custom SQL. Draft a request, set up
and test a provider and resume the same unsent request. Test disabled,
incomplete, invalid-key and offline states, cancellation, retry, stale responses,
same-name databases and unsupported actions. Inspect the outbound content of
each turn, including refused and separately authorized selections. Rejecting a
proposal preserves the original and sends or executes nothing further.

Inspect the actual schemas, relationships, formulas and available measurements
in existing databases and workbooks before choosing fields for each task.

- Acoustics. Compare two measured spectra, identify the bands with the largest
  differences and produce a comparative chart and reusable report. Inspect
  source rows, fields and formulas for each result.
- Reverberation. Identify the available treatment parameters, explain the
  workbook calculations, compare configurations, derive a new result and
  chart the comparison.
- Optics. Compare available configurations, add a calculated column, isolate
  the effect of one parameter and produce a chart and a presentation form.
- Sales and production. Compute revenue, cost and margin by product key and
  area, vary costs or discounts, chart the distribution as a pie and create a
  dashboard with refreshable indicators.
- Experimental measurements. Select observations, compute descriptive
  statistics and flag possible outliers using a stated criterion. Fit a
  regression and plot error bars only when supported by the observations.
  Make the procedure inspectable and editable.

Carry a measurement analysis through successive requests. Create an editable
Python notebook, derive a result from selected columns, chart it, reuse the
published output and chart in a dashboard and save the workflow for new
measurements. Reopen and verify the bindings. Execution requires separate
authorization.

Exercise unrelated temporary schemas with different names, data types,
description languages, foreign keys, composite keys, units, distributions and
volumes. Use independent calculations to verify numerical results. For live
acceptance, use authorized real providers, including local inference when
available. Verify free-form requests, interpretation, corrections, continuity,
query and formula correctness, Python, actual saved objects and unfamiliar
schemas. Simulated responses cover deterministic regressions, errors and UI
behaviour only. Without a real provider, model acceptance remains open.

#### 11.7.5 Account access and model capabilities

**Implemented scope.** The account adapter requires a compatible native
Codex 0.x runtime from 0.177 with isolated environments. Its separate
profile contains the runtime-managed login. Account entitlements determine
model and usage information. API keys and a local Ollama installation
remain independent options. Other subscription logins are unavailable.

Keep API credentials, supported account sign-in, local inference and external
MCP clients independent. Preserve saved providers. Separate authentication,
transport, model capabilities, context, response validation and editor actions.
For the optional ChatGPT account mode, use the installed Codex App Server over
private standard I/O. Show runtime availability, explicit sign-in, account
state, available models and quota, streaming progress, cancellation and logout.
The runtime manages login. No browser token extraction, ChatGPT history access
or separate API key is required. Limit each turn to the reviewed content and
visible conversation. Disable command execution, file access, external tools
and database access. Refuse requests if isolation cannot be established.

#### 11.7.6 Local Model Context Protocol server

**Implemented scope.** The 34 MCP tools use stdio or Streamable HTTP.
Data reads support SQLite, DuckDB and PostgreSQL. Saved result access is
limited to explicitly shared SQLite publications. Workbook discovery covers
saved sheets with analyses. The service queues proposals for local review.
External forwarding and tunnel administration belong to the client operator.

The server is disabled by default and independent of the internal assistant.
Settings show transport, status, connection test, authorized clients, grants,
revocation, limits, operation history and client configuration. Use standard
I/O or Streamable HTTP on loopback only. No desktop routes, automatic tunnel,
firewall changes or public listener. External forwarding requires an explicit
grant separate from local access.

Bind each client to stable connection and resource identities, selected tables,
views, fields and objects. Check identity, current grants, database permissions
and row policies for every call. Deny missing or revoked access immediately.
Keep schema, rows, aggregation, formulas, results and proposals independent.
Enforce limits on time, rows, payload size and work. Exclude secrets, paths,
credentials and unrelated resources from results, errors and logs.

Discover typed tools for database and object inspection, bounded read-only
queries, statistics, formula validation and previews, analysis results and
editable proposals. Proposals enter the local review flow for queries, sheets,
forms, reports, charts, dashboards, formulas and notebook cells. No generic
code execution, DDL, automatic edits or writes through MCP. Identical names
must resolve independently. Disconnecting or disabling a client revokes its
access even during an existing session.

### 11.8 Optional shared forms and workspaces

**Implemented scope.** A separate HTTPS service publishes a reviewed SQLite
record form with direct fields, a row equality restriction and an expiring
grant. Viewer access, selected field updates with conflict detection, designer
label changes and a separate CSV permission are supported. Attachments,
inserts, deletions, joins, shared result dashboards and publication from
server databases remain unavailable. Editor access is restricted to the
published revision in its workspace.

Sharing is a separate opt-in capability for an owner-managed installation.
Preserve the local default, local metadata, offline use and single-organization
scope. No vendor account, public link by default, cloud replication or hosted
multi-tenancy. Keep the desktop runtime and local REST API private. Never expose
the desktop application or a generic database console as a shared form.

A workspace groups selected applications and published form revisions. Define
owner, designer, editor and viewer permissions. Owners manage membership,
publication and revocation. Designers edit definitions. Editors may submit only
explicitly granted operations. Viewers have read access to authorized results.
Enforce object, field and row restrictions on the server for every request,
including lookup, export and attachment paths. Database permissions and RLS
remain authoritative. Reject access when the required identity cannot be
established. Never rely on hidden controls for authorization.

Publish only a reviewed form revision through a separate authenticated HTTPS
endpoint with scoped, expiring access, revocation and request-forgery protection.
Show a recipient preview and a list of shared fields and actions. Validate
submissions on the server and preserve optimistic conflict handling. Restrict
attachments and exports separately. Exclude credentials, local paths, raw SQL,
schema changes, AI tools and notebook execution. Log actor, object, operation,
time and outcome without storing field contents or secrets. Revocation applies
to active sessions on their next request. Disabling sharing closes access.
If prerequisites are absent, keep sharing disabled and explain why.

### 11.9 Examples, compatibility and observable behaviour

**Implemented scope.** A fresh demo includes ten sales, distinct product
keys, a discount chart and scalar, an optical measurement form and links
to the acoustic workbooks. A repeated installation retains edited examples,
notebooks and existing sales rows. Older personal copies may therefore have
fewer rows and retain their original definitions.

The demo opens an index of available examples with direct links to their data,
sheets, workbooks, forms, formulas, charts, reports and notebooks where present.
**Home → Open demo database → ACUSTICA** lists all ten workbooks. Each
calculation links back to the catalogue. The room and tonal examples keep
their existing tables in `DBVisual_Demo.sqlite` with separate source tabs.
Store each of the other eight workbooks in its own SQLite file under
`demo/acustica/`. Create a working copy on first use and preserve edits on
subsequent visits. Leave any standalone ACUSTICA profile intact. Keep
domain calculations out of the generic UI.

- In the sales example, group by area and product ID, including two products
  with the same label. Compute revenue and production cost from quantities and
  unit values. Publish discounted revenue and margin from a notebook to a new
  chart and KPI. For 10 units at 100 with unit cost 60 and 10% discount, show
  revenue 900, cost 600, margin 300 and margin rate 33.33% at two decimal places.
  Changing quantity or discount marks dependent results stale until recomputed.
  Verify zero revenue and compare filtered totals, visible rows and exports.
- In a measurement example, show a measured value, reference, deviation and
  threshold status. Selecting the indicator reveals its source and calculation.
  Reopening a saved layout preserves source bindings and thresholds.
- Open identically named tables from two databases with different sentinel
  values. Switch tabs during a pending save, notebook run and refresh. Verify
  persisted rows, drafts and results against each underlying database after
  restart. Repeat with a copied file, a replaced file and distinct server roles.
- Reopen existing definitions and views before and after a repeated
  migration. Check cancellation, undo, missing dependencies and offline use.
  Invalid or rejected AI output leaves the database and saved objects unchanged.
  Verify denied requests directly, including expired and revoked access, fields
  outside the published form, different workspaces and unauthorized attachments.
- Preserve English, Italian, French, German, Spanish and Portuguese, system
  detection with English fallback, compact typography, theme and font settings,
  and existing numeric/date conventions with CSV-specific options. Verify keyboard
  operation, light/dark themes, 1366 × 768 and desktop scaling from 100% to 200%.
  Verify native file handling and windows separately from browser behaviour.


### DuckDB file compatibility

DBVisual supports DuckDB 1.5.3 through the end of the 1.x series. Encrypted
databases must support offline reads, writes and transactions with external
file access disabled. Opening a database never downloads a cryptography
extension.

## 12. DBVisual desktop priorities

These requirements extend the analysis and editing features in sections 9–11.

| ID | Area | Required outcome |
| --- | --- | --- |
| P0-01 | Excel import | Select, type, validate and load workbook data with traceable source coordinates. |
| P0-02 | Workbook conversion | Generate an editable application and check its calculations against the workbook. |
| P0-03 | Application measures | Define a calculation once and reuse it across DBVisual with consistent scope and precision. |
| P1-01 | Operational dashboards | Link filters, compare periods, explain changes and open contributing records. |
| P1-02 | Comparison and reconciliation | Compare schemas and data by typed key, review differences and apply selected corrections. |
| P1-03 | Application packages and Runtime | Distribute a self-contained application or bind it to an existing database on another machine. |
| P1-04 | Local automation | Run reviewed tasks on demand, on a schedule or after a local event. |
| P1-05 | AI assistance | Build and review related application objects through editable, validated proposals. |

DBVisual retains the existing Python, NiceGUI and SQLAlchemy architecture.
All eight items belong to DBVisual. Its measure engine is internal to this
repository. No separate analytics product, shared external engine, product
bridge or new BI workspace is part of this scope.

DBVisual supports offline editing, calculation and validation. Only
explicit requests to an AI provider or a remote database require a connection.
Workbook-specific formulas belong to the application that defines them.
The acceptance criteria include the ACUSTICA workbooks in the demo catalogue.

### P0-01 Excel import

Offer **Import Excel** from Home and Database. The first screen identifies
the workbook and the target connection. Allow creating a local SQLite or
DuckDB database. Let the user stop after importing data or continue to
[workbook conversion](#p0-02-workbook-conversion) with the same mapping.

- Read Excel 97–2003 (`.xls`), `.xlsx` and `.xlsm` locally without requiring Excel.
  Check the file contents and explain unreadable, encrypted or unsupported
  files before any write. Never run macros, refresh external data, follow
  workbook links or execute embedded content. List dependencies that affect
  results. Bound resource use when opening compressed or malformed input.
- Inventory worksheets in order, visibility, tables, named ranges, populated
  regions, merged headers, formulas and charts. Expose hidden content for
  deliberate selection. Show a sheet preview with original coordinates. Allow
  multiple regions per sheet, changing header and data boundaries, excluding
  subtotals and selecting columns. Keep the source file unchanged.
- Suggest column names, data types, units, primary keys and relationships.
  Show the evidence for each proposed key and join. Check uniqueness, nulls,
  duplicate composite keys and orphan references over the full selection
  using the converted values. Let the user correct or reject suggestions.
  Keep keyless results browse-only where the existing editor requires a key.
- Preview raw and displayed values alongside the proposed stored value.
  Preserve text identifiers, leading zeroes, booleans, dates, times and
  decimal scale where available. Distinguish an empty cell, empty text,
  zero, a formula error and an unavailable cached result. Respect both Excel
  date systems, flag unrepresentable dates and ask about ambiguous text
  formats. Show precision loss before committing. Never guess lost digits.
- Show a proposed mapping to new or existing tables, row counts, type
  conflicts and rejected cells with sheet, address and reason. Offer create,
  append or update by a verified key. Preview inserts, updates and conflicts.
  Reuse DDL review and the existing write safeguards. No implicit replacement.
  Recheck source fingerprint, destination identity and schema before apply.
- Save a reusable mapping with source layout, conversions, target bindings
  and conflict policy. Show differences when headers, types or keys change.
  Repeated updates by key must not duplicate records. Record source revision
  and sheet, range and row provenance without storing credentials.
- Process in bounded batches with progress and cancellation. Roll back failed
  loads. Where DDL commits implicitly, isolate staged work, compensate only
  objects created by this run and list any residue. Keep recovery information
  for interrupted operations. Account for all selected rows before completion.

#### Acceptance for P0-01

Import real files of all three formats into fresh SQLite and DuckDB databases.
Include two data blocks on one sheet, a hidden tab, a merged heading, a text
code `00123`, zero, a blank, a formula error, both calendars, a duplicate key
after conversion and an orphan. Verify values by reading the destination
independently. Check that the input bytes are unchanged and no macro or link
has run. Repeat an update, change a header, replace the file after preview,
cancel midway and inject a failing batch. Check row counts, metadata and any
recovery action after restart. Verify a mapped import on a supported server
database as well.

### P0-02 Workbook conversion

Offer **Create application from Excel** from the import preview and from a
saved import. Conversion must work with a previously unseen workbook. Use
ordinary DBVisual objects that remain editable after closing the wizard.

1. Show source sheets and related sub-sheets in a navigable tree. Identify
   input cells, parameters, repeating rows, formulas, output tables, charts
   and dependencies. Let the user correct roles, grouping, units, editable
   fields, protected outputs and relationships. Preview the resulting
   database, navigation and application objects before saving.
2. Keep a worksheet view with coordinates, source values and formula text.
   Link each mapped item in both directions to its destination. Generate
   tables, sheets, input forms, master-detail where keys allow, measures,
   reports, chart series and result forms according to the confirmed map.
   Include an editable Python notebook for requested calculations with
   explicit inputs and outputs. A draft cell requires separate review and run.
3. Translate supported expressions through a restricted parser and
   [application measures](#p0-03-application-measures). Preserve relative,
   absolute and mixed references, copied ranges, named ranges and cross-sheet
   dependencies. Cover arithmetic, comparisons, conditional branches, error
   handling, rounding, sums, counts, averages, extrema and exact key lookups.
   Track function support and operand types explicitly. Show cycles, missing
   targets, unsupported functions, macros and external dependencies at their
   source cells and mark downstream outputs unresolved. Never execute workbook
   text as Python or SQL. Worksheet navigation must work in both directions
   between a dependent and its sources. Resolve sheet-local names within their
   defining sheet, even when hidden. Preserve the source workbook unchanged.
   Exclude VBA projects and Excel 4.0 macro sheets from the generated application.
   Flag them separately from ordinary hidden worksheets.
4. Distinguish source formula, last saved value, DBVisual calculation and
   independent reference value. Display the input revision and comparison
   status per output. A cached value can be displayed as historical data.
   It cannot establish recalculation or equivalence. Permit partial conversion
   only with a reviewed list of omissions and visible unresolved outputs.
5. Provide **Compare with Excel** for baseline and changed inputs. For each
   mapped output show address, input case, unit, expected and actual value,
   difference, tolerance and status. Compare types, text and error states
   explicitly. For numbers use the [comparison rule](#comparison-rule).
   Distinguish a mismatch from a missing reference or unsupported conversion.
   Export the matrix including excluded cells and chart source series.
6. Save a versioned source-to-object map. On reconversion show source changes,
   local edits and conflicts at object level. Preserve user data, customized
   layouts and notebooks. Apply the approved changes only. Recover cleanly if
   target data and local definitions cannot commit together.

#### Acceptance for P0-02

Convert an unfamiliar multi-sheet workbook from scratch, edit an input
through its form and verify recalculated cells, totals, charts and reports
after save and reopen. Test at least two input sets using reference results
independently recalculated in Excel. Include a deliberately stale cache, an
unsupported function and a cycle. Verify that none receives a false pass.
Compare a published notebook output and its source keys after explicit execution.

Use all ten ACUSTICA workbooks as regression cases. Preserve their independent
data, sheet navigation, editable formulas, cases and notebooks. Check
original workbook references where available. Treat missing originals and untested input cases as unverified. Shipped
extracts alone cannot validate reading an Excel file. Run the same conversion on unrelated data with renamed sheets
and fields. No file-name dispatch or hard-coded demo answers.

### P0-03 Application measures

Provide **Measures** in Applications and a searchable picker in the existing
editors. A user can create a measure from scratch, a formula or a subtotal,
inspect sample inputs, preview values and exclusions, see every dependent
object and reuse the measure without copying its expression. Keep existing
private formulas functional. Promotion to a shared measure within the
application is explicit.

- Persist a stable application-scoped ID, revision, name, description, typed
  operands and source bindings, expression and dependencies, evaluation level,
  unit, precision, rounding, aggregation and missing-value policy. Track source
  columns, workbook cells and approved notebook publications where applicable.
  Bind by identity across renames and localization. Reject missing or ambiguous
  bindings, incompatible units, invalid aggregate nesting and dependency cycles
  before saving. Show the failing path. Never join sources by matching labels.
- Use one Python evaluation contract for row formulas, group measures, overall
  totals and ratios of aggregates. A row formula runs on each detail row.
  Aggregate the contributing rows at each level, then evaluate derived measures
  such as percentages. Recompute the grand total from the underlying scope.
  Preserve exact integers and decimals through arithmetic where representable.
  Declare precision for division, retain unrounded values for downstream use
  and distinguish display rounding from explicit formula rounding.
- Keep null, invalid, excluded, zero and empty input distinct. Define count of
  rows separately from count of non-null values. Explain missing or zero
  denominators and show no percentage. Preserve the existing ratio-of-sums
  behaviour in section 11.6. Reject accidental duplication from one-to-many
  joins unless the user declares the intended row level and aggregation.
- Reuse the same measure ID and revision in sheets, forms, grouped reports,
  analyses, dashboards, notebook reads and exports. Expose read-only measure
  evaluation in the notebook on the authorized input revision. A measure
  referencing a saved publication cannot start Python. Propagate stale inputs
  through the dependency graph and detect cycles across notebooks and measures.
- Show effective filters, page or selection, row limit, unsaved edits, group
  keys, valid and excluded counts and source revision. Bind value, explanation,
  contributors and export to one result. Label partial data and previews.
  Allow database aggregation only when the query preserves scope, permissions,
  arithmetic and null semantics. Keep a local evaluation path with equivalent results.
- Preview impact before replacing or deleting a referenced measure. Revalidate
  when saving, invalidate affected consumers and preserve prior definitions on
  conflict. Existing local expressions and saved views must reopen unchanged
  after repeated migration. Apply the same validation on every write path.

#### Acceptance for P0-03

Use the April 2026 demo sales before discount. Calculate revenue as quantity
times unit price, cost as quantity times unit cost, and gross margin as their
difference. Margin rate is `100 × SUM(margin) / SUM(revenue)`.

| Scope | Revenue (EUR) | Cost (EUR) | Margin (EUR) | Margin rate |
| --- | ---: | ---: | ---: | ---: |
| North | 1,000 | 600 | 400 | 40% |
| South | 0 | 30 | −30 | Undefined |
| Both | 1,000 | 630 | 370 | 37% |
| Both with a 10% price discount | 900 | 630 | 270 | 30% |

The zero-revenue sale still contributes its cost to the total. Verify the
same result and contributing keys in every consumer for the same scope,
including the notebook, exported file and reopened dashboard. Cross-check
with independent SQL or decimal arithmetic. Also test duplicate captions,
nulls, empty groups, values above 2^53, high-precision decimals, a changed
filter, an edited input, a stale publication, a cycle and a renamed measure.
Compare local and database execution for every supported optimization.

### P1-01 Operational dashboards

Extend the existing result form designer and blocks in section 11.4. Use
application measures directly for KPIs, chart series and subtotals. Keep
the existing thresholds, manual refresh, timer, pause and snapshot behaviour.

- Let a designer link chart selections to other blocks through typed keys and
  explicit field mappings. Show active filters, their targets, clear and undo.
  Preserve the selected dashboard view on return from a detail record.
- Offer previous available period, previous calendar period, same period in
  the prior year and explicit reference ranges. Identify missing periods and
  incomplete intervals. Retain the former behaviour for legacy dashboards.
- Provide **Explain change**. For additive measures show the contribution of
  each key, including new and absent keys, sorted by absolute impact. Reconcile
  the sum with the total change. For ratios show both underlying totals and
  the change in percentage points. Do not present an arithmetic breakdown as
  proof of causation.
- Open contributing and excluded records from the displayed revision. Recheck
  identity and permissions before opening a saved editable form. Retain
  read-only detail for unkeyed data. Label partial results, independently timed
  sources and stale values. Ignore late responses from superseded requests.

#### Acceptance for P1-01

For the unmodified demo, March to April gross margin changes from EUR 411 to
EUR 370. Product IDs 101, 201 and 102 contribute −246, −195 and +400 EUR,
respectively. Verify the −41 EUR total (−9.98% relative to March), both lamp IDs
and the zero-revenue sale. Select North, inspect detail, clear filters and export. Verify the
matching P0-03 values. Test a missing month, a hidden tab, a refresh during
selection and a partial source. Never combine blocks from different filter
revisions into a single claimed result.

### P1-02 Comparison and reconciliation

Offer **Compare** for two databases, selected tables or views, saved reports,
published notebook tables and snapshots with identifiable rows. Allow
different connections and schemas. Show both source identities, read times,
filters and completeness. Save a comparison definition separately from data.

- Map columns explicitly, propose primary or composite keys and validate their
  uniqueness after conversion. Show schema differences in names, types,
  nullability, keys and relationships. Report ambiguous matches, duplicate
  keys and null keys separately. When no unique key exists, compare row
  multiplicities without offering a record update.
- Show rows only on either side, matched unchanged rows, changes per field,
  differences within tolerance and unresolved records. Include counts, old
  and new values and units. Allow filtering, opening either source and exporting
  differences with the comparison settings. Use bounded reads. Never infer
  deletions from a truncated, cancelled or incompatible selection.

#### Comparison rule

Use exact typed equality by default. Allow an absolute tolerance in field
units and a relative tolerance expressed as a fraction per numeric field.
Show which side is the reference. For reference `r` and observed value `v`,
accept `abs(v − r) <= max(abs_tol, rel_tol × abs(r))`. Require finite,
nonnegative tolerances. With zero reference only the absolute tolerance
applies. Compare unrounded values. Keep missing, error and non-finite states
separate. Log any explicit conversions of units, time zones or text.
A positive factor converts the observed value to reference units before
comparison. Use its inverse when writing from reference to observed. Reject
inexact inverse conversions and values that cannot fit the destination.
Check the stored values in the transaction before confirming a correction.

#### Applying changes

Comparison is read-only by default. For a writable keyed destination, let
the user select individual corrections and direction. Preview the exact
inserts, updates and deletions. Require separate confirmation of destructive
changes. Recheck permissions, source revisions, destination values and key
uniqueness. Use existing validation, optimistic guards and a transaction
on the selected target. Reject stale or ambiguous plans. A schema difference
does not authorize DDL. Keep both inputs unchanged when comparison is cancelled.

#### Acceptance for P1-02

Compare SQLite and DuckDB tables in different orders using a composite key.
Include an added row, a removed row, one changed value, the same caption for
different keys, nulls and a duplicate. With reference 100 and relative
tolerance 0.01, accept 101 and reject 101.01. Test zero and negative references.
Check that a concurrent modification prevents the reviewed write, an injected
failure rolls back the batch and a successful correction disappears from the
next comparison. Verify that a partial report cannot trigger deletion.

### P1-03 Application packages and Runtime

Provide **Export application**, **Install application** and **Run application**.
Keep the existing Designer and add a local Runtime launch mode for a selected
application. Users can run a distributed application without opening the
authoring tools. Use the same DBVisual engine and validation in both modes.

- Let the author choose application name, icon, start page, menu, language
  resources, navigation, visible actions and allowed calculations. Preview
  Runtime as the recipient. Include forms, master-detail, sheets, reports,
  dashboards, measures, views, approved assets, notebooks and task definitions
  with their transitive dependencies. Identify missing objects before export.
- Write a versioned manifest with stable IDs, compatible versions, declared
  capabilities, file inventory and integrity checks. Default to definitions
  and logical connection requirements. Include a local database or sample
  data only by explicit selection after preview. Exclude credentials, tokens,
  secret URLs, absolute machine paths, activity logs, drafts and cached results.
  Never include secrets. Review authored SQL, code,
  defaults and embedded data for sensitive content.
- Validate archives, paths, sizes, integrity, compatibility and references
  before installation. Show a review of content and permissions. Bind external
  sources to recipient-selected connections. Verify the schema and permissions
  before use. Opening a package never executes imported code, sends requests
  to a model or activates a scheduled task. Require separate local authorization
  for executable notebook actions, external destinations and data writes.
- Support installing alongside another application, upgrading and recovering
  the prior version on failure. Separate installed definitions from local
  records, credentials and user settings. Preview collisions and migrations.
  Never overwrite a working database with a packaged seed during upgrade.
- Limit Runtime actions in service handlers as well as navigation. Enforce
  database privileges independently of the UI. A desktop launch mode cannot
  secure files against their operating-system owner. Preserve the DBVisual
  installation identity and include all ten ACUSTICA workbooks in each package.
  Upgrades must leave earlier standalone ACUSTICA installations and data intact.

#### Acceptance for P1-03

Package an application with a custom menu, input form, dashboard, measure and
notebook. Install on clean Windows x64 and macOS Apple Silicon profiles with
no system Python. Exercise both an offline database and a remapped connection.
Save a record, upgrade, restart and verify the data and settings. Reject a
modified archive and an incompatible schema. Test missing dependencies,
interrupted installation, a direct request for a disabled Designer operation
and an imported notebook that must remain idle. Inspect the package for known
sentinel credentials. Open the ACUSTICA demos and verify that the previous
standalone profile is unchanged.

### P1-04 Local automation

Provide a visual **When / If / Then** editor in Applications. Show the source,
condition, destination, next run, last result and controls to test, run now,
pause, resume and cancel. Store typed steps against stable object revisions.

- Support manual runs, local schedules, arrival of a complete file in a
  selected folder and committed changes to records through DBVisual.
  Distinguish application events from changes made by outside programs.
  Evaluate conditions with validated fields, measures and thresholds.
- Support a saved CSV or Excel import, validation, measure or dashboard
  refresh, read-only comparison, report export and local notification.
  Reuse existing services. Provide a dry run with affected rows and file
  destinations before activation. No arbitrary shell commands or implicit
  Python, DDL, AI calls or external delivery.
- Make the execution context explicit. Show whether the application must be
  running. A separately enabled local runner uses the same rules. Specify time
  zone, missed-run behaviour and handling of repeated or skipped local times.
  Do not silently install a background service.
- Enable tasks explicitly per local profile. Bind approved recurring writes
  to a specific mapping, operation, resource and destination. Changed schemas,
  source identity, rules or permissions invalidate approval. Pause for review
  of destructive actions or unapproved changes. Keep imported tasks disabled.
- Detect incomplete files, duplicate deliveries, overlapping runs and recursive
  triggers. Persist run identity and checkpoints. Recover without repeating
  committed effects. Report uncertain outcomes for review before retrying.
  Keep bounded, redacted history with times, step status, counts and errors.

#### Acceptance for P1-04

Load a file once despite two notifications. Reject a partially copied file,
then process its completed version. Refresh a margin KPI, export one report
and raise a threshold alert. Exercise a failed validation, schedule during
downtime, restart after commit, a self-triggering rule, cancellation and
revoked access. Verify records and files independently. A failed or rolled-back
write must not trigger downstream work as if it succeeded.

### P1-05 AI assistance

Extend the existing assistant in section 11.7 with **Build application**,
**Review application** and contextual refinement in the relevant editors.
Keep the existing provider choices and a complete manual workflow.

- Build an editable plan from an authorized schema or explicitly selected
  workbook structure. Propose mappings, tables, relationships, measures,
  forms, sheets, reports, charts, dashboards, notebook drafts and local rules
  in dependency order. Ask about ambiguous units, keys, joins or business
  meaning. Show what cannot be inferred. Support follow-up edits without
  discarding unrelated manual work.
- Review existing objects for duplicated rows from joins, inconsistent
  denominators, mismatched units, duplicate calculations, missing keys,
  unsupported workbook formulas, stale dependencies and misleading partial
  totals. Link each finding to its object, expression and reproducible check.
  Separate verified defects from suggestions. Never invent causal conclusions.
- Display a per-object diff, dependencies and validation results. Allow accept,
  edit or reject per item. Revalidate dependants and target revisions after
  every change. Save only a complete, approved subset. Validate with the
  same local services used by the manual editors. Apply schema and data
  changes only through their normal review flows. Keep code unexecuted and
  tasks disabled after acceptance.
- Preserve section 11.7 consent, destination preview and session isolation.
  Do not attach raw workbooks, hidden cells, cached results, secrets, logs or
  notebook output. Explicit sharing of selected saved rows remains limited to
  20 rows and 8 KiB per approved send. Treat names, cell contents and formulas
  as untrusted data. Do not extend MCP permissions or share Runtime data by
  accepting a proposal. Reject stale replies and preserve drafts on failure.

#### Acceptance for P1-05

Use an authorized real model to build and revise an application on two
unfamiliar schemas, one commercial and one technical. Include a correction
to the grouping key, a ratio of sums and a review of a deliberately duplicated
join. Check generated objects and numeric results independently after save
and reopen. Verify the outgoing context, provider failure, cancellation,
a rejected proposal, a changed schema and a malicious instruction inside a
cell. Verify manual workflows offline. Use actual provider responses to evaluate generated plans and reviews.

### Verification across all eight items

- Preserve existing databases, user-edited definitions, layouts, saved views,
  notebooks, secrets and connections. Test a clean profile and repeated
  upgrades from 1.2.5.0. Preserve section 11.9 legacy coverage.
- Exercise the actual user flow from the existing menus, including empty,
  loading, invalid, partial, cancelled and successful states. Keep valid drafts
  on failure. Use bounded workers, progress and cancellation for long reads.
  Publish results only to the requesting application, resource and revision.
- Cover English, Italian, French, German, Spanish and Portuguese in controls,
  errors and offline Help. Check keyboard navigation, focus, light and dark
  themes, font scaling and 1366 × 768. Exercise native file dialogs and desktop
  behaviour on Windows x64 and macOS Apple Silicon separately from Chromium.
- Run an integrated case from workbook import through conversion, shared
  measure, dashboard, comparison, packaging, installation and a local refresh.
  Complete it offline. Repeat with an approved AI proposal separately. Change
  one input and verify the exact affected rows, totals and stale dependencies.
