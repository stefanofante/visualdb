# Changelog

## [1.2.6.0] – 2026-12-17

### Excel import

- Import ranges from several worksheets in an XLS, XLSX or XLSM file. Review
  headings, types, keys, rejected cells and proposed relationships before
  creating a table, appending rows or updating existing records.
- Save the mapping for the next import. DBVisual checks the original headings
  even after a column has been renamed. For a composite key it checks that
  the complete combination of values exists in the parent table.
- Keep text identifiers such as `00123` distinct from numbers. Inspect blanks,
  errors and missing formula results separately. Date conversions use the
  workbook's 1900 or 1904 calendar.

### Workbook conversion

- Turn an approved mapping into editable sheets, forms, reports and charts.
  Choose the inputs and results to include. Review changes to generated
  objects before updating an existing application.
- Follow a calculation from a worksheet to its inputs or to the sheets that
  use its results. Hidden sheets and names local to a sheet take part in
  recalculation. Long chains work in either tab order. Circular references
  leave independent results available.
- Compare recalculated cells with reference values and review the proposed
  changes before writing results to the database. A change to a mapped input
  or output invalidates the preview.

### Measures, dashboards and interactive analysis

- Define a measure once and reuse it in saved analyses, forms and notebooks.
  Inspect the source rows and the filters behind a result. Group percentages
  use the totals of the numerator and denominator. A zero denominator leaves
  the percentage blank.
- Count non-null text and numeric entries consistently. Repeated source keys
  in different chart categories can no longer inflate a measured total.
- Use linked selections and filters to explore a chart and open its records.
  **Explain change** shows contributions to a period difference. Incomplete
  periods no longer produce a percentage for the full period.
- Scheduled refreshes keep the selected point and the focus of the filter
  being edited. A late response cannot replace a more recent detail selection.

### Database comparison and reconciliation

- Match two sources by a single or composite key. Inspect schema and row
  differences, duplicate keys and missing rows. Set absolute or relative
  tolerances and specify how observed values convert to reference units.
- Preview selected corrections in the destination unit. When writing a value
  back, DBVisual checks that converting it to the original unit is exact.
  Deletions require separate confirmation. Incomplete selections cannot
  authorize a deletion.
- DBVisual rechecks reviewed values before committing a correction or a keyed
  import. A conflicting edit or a trigger that changes an expected value can
  roll back the batch. DuckDB primary keys are recognized during conversion.

### Application Designer and Runtime

- Export an application with a menu, source requirements and optional sample
  data. Review the package, map its sources to local connections and check
  the schema before installation. Upgrades preserve the local database.
- Start an installed application in Runtime with the permitted actions and
  fields. If the form definition changes during an edit, reopen the form before
  saving. You can keep working while detail records load.

### Local automation

- Test a rule before enabling it. Run approved imports, comparisons, checks
  and exports on a schedule, when a file arrives or after an eligible edit.
  Rules run while DBVisual is open. Imported rules start disabled.
- Review interrupted runs before retrying. If a rule is busy when a record
  changes, it can process the saved change later without repeating other rules.
  Revoked approval stops the write. A failed CSV export leaves the destination
  intact.

### Assistant and Python notebooks

- Ask the assistant to draft an application from selected fields, revise the
  grouping and review each proposed object before saving. Local checks flag
  repeated join matches and distinguish formulas bound to different fields.
- Follow dependencies between measures and published notebook tables. Compare
  saved outputs and refresh linked results after an input changes. Completing
  a notebook review closes the dialog and prevents a second submission.

### Desktop application and ACUSTICA demos

- Open all ten ACUSTICA workbooks from **Home → Open demo database**.
  Edit inputs, review the original sheets and formulas, and open a Python
  notebook from a calculation or source tab. An existing ACUSTICA installation
  keeps its own data. The room and tonal examples reuse your saved demo edits.
- Windows setup and the installed application carry the product and file
  version. The macOS bundle identifies version 1.2.6 and build 102.6.0.
  **About** shows the full version, 1.2.6.0.

### Known limits

- DBVisual recalculates supported Excel expressions. It flags unsupported
  formulas and dependent results. VBA projects and Excel 4.0 macro sheets
  stay in the original file and are never run or converted.
- Compare one pair of sources at a time. A bounded preview may contain only
  part of a large table.

## [1.2.5.0] – 2026-12-15

### Databases and workspace

- Open an existing SQLite or DuckDB file from Home, the command line or a
  desktop file drop. Register **Open With** on Windows or macOS with
  `dbvisual --register-open-with` without changing the default application.
- DBVisual checks the file before saving its connection. Recent files and
  tabs distinguish databases with the same name. Locate a moved file or
  open a restored copy separately to keep its definitions and access grants
  separate from the original.
- Browse tables and views in a searchable, paged explorer. Switch between
  Data, Structure and Relationships, keep editors open in separate tabs and
  optionally restore tabs at startup. Closing a tab checks for unsaved edits.
- Fix the desktop file filter and ignore a file selection if its window has
  closed. Refresh the schema after an import and keep the demo chooser open
  when switching tabs. On Windows, dropping a database onto the initial
  WebView2 window now works as soon as the catalogue opens.
- Opening a plain SQLite database skips the system keyring. Encrypted files
  use the key saved for that connection. DBVisual uses DuckDB 1.5.3 or
  later in the 1.x series to support encrypted writes on Windows.
- When running from source, DBVisual reads the version from the project
  so **About** shows the version of the checkout.

### Sheets, reports, forms and dashboards

- Nest groups in sheets and reports. Choose keys and a display label for
  each level, expand groups to inspect detail rows and save the grouping
  with a view. Products with identical names stay distinct. High-precision
  decimal keys retain separate expansion states even when only their last
  digits differ.
- Choose **Ratio of sums (%)** to divide total margin by total revenue
  and show the percentage at each level. A missing or zero denominator
  leaves the percentage blank. Grouped reports show the same subtotals and
  grand total in the grid, CSV, HTML and Excel. Sheet exports keep the
  detail rows.
- Show field, cross-field and database errors on the affected rows after
  reordering. Press **F8** to move to the next invalid cell.
- Generate a form layout offline from selected fields and foreign keys.
  Preview lookup controls, align and resize elements, reorder sections and
  undo or redo edits while retaining existing rules and custom blocks.
- Select a related record once to fill all editable parts of an unambiguous
  composite foreign key. Form and dashboard filters can use the results of
  calculated sheet columns.
- Add KPIs, gauges, progress bars and trends with thresholds, reference
  values and previous-period comparisons. Inspect contributing rows, refresh
  dashboards on a schedule and export snapshots with read times and warnings
  for stale or partial data.
- Use grouped measures and calculated values in dashboard charts. Preserve
  decimal values and distinguish a missing reference from a zero baseline.
- Preserve large integers and high-precision decimals in the grid and in
  exports. SVG charts identify the source and report how many rows contributed.
- Changing the refresh interval reschedules the next analysis update without
  interrupting a query already in progress.

### Python notebooks and ACUSTICA

- Publish scalars and tables with `dbv.publish_scalar` and `dbv.publish`.
  Use a saved scalar in a sheet formula or link a table to a report, chart
  or dashboard. Row keys link results back to contributing records.
- Track the submitted code, execution order, variable assignments and input
  revisions. Block stale results after edits, reordering, deletion or input
  changes. Changing a discount and skipping the calculation can no longer
  publish the previous amounts under the new rate.
- Commit publications and write proposals only when the cell succeeds.
  Saving during execution excludes unfinished results. Errors and interrupts
  discard them. Deleting a running cell releases the queue. Recalculate older
  outputs that lack the execution details needed to verify them.
- Save up to 50,000 rows per published table and browse them in pages of 200.
  Ordinary previews show up to 200 rows. Oversized publications report an
  error instead of silently losing rows.
- See the active cell, execution count, variables, available fields, stale
  dependencies and Python error lines. Run through or from the active cell,
  or restart the kernel and run all cells.
- Select **Go to cell** on a stale result to reach the first calculation
  that needs to run again. The jump moves the cursor without executing code.
  **Clear outputs** asks for confirmation and keeps variables in memory.
  DBVisual still detects when their source data changes.
- Use **Shift+Enter** to run and advance, **Ctrl+Enter** to run and stay,
  **Alt+Enter** to run and insert a cell, and **Ctrl+Space** to complete
  variable names and `dbv` calls. On macOS, **Command+Enter** also runs
  the active cell in place.
- Duplicate, move, convert or delete cells with undo and redo. Long notebooks
  load editors in batches and retain unaffected editors across moves.
  Collapse outputs, browse tables and resize charts. Toolbar buttons adjust
  to the space left by the side menu. The code editor and cell status
  indicators follow the dark theme.
- Save notebooks atomically. DBVisual detects competing edits even when
  the file size and timestamp stay the same. A conflict preserves your
  edits. Saving cannot recreate a notebook deleted in another window.
  Recover unsaved code from a local draft without running it.
- Open reports, sheets and dashboards track saved notebook changes across
  windows, including indirect dependencies. A linked report checks its data
  again before export and stops if the saved result is stale or missing.
- Navigate ACUSTICA workbooks from the catalogue and recent databases.
  Search source tabs and open a Python notebook linked to a sheet, report
  or source cells, including coordinates, values and formulas.
- ACUSTICA keeps input rows and results with the selected scenario or case.
  Its workbooks reject fractional values in integer fields and interpret
  `0` as false in Boolean fields.

### Assistant, MCP and shared forms

- Configure a local or hosted model, test a connection without database
  context, or sign in with ChatGPT through a compatible local runtime.
  Choose a model, continue a conversation and stop a streaming response.
- Review the destination, conversation context, tables and columns before
  sending. Sharing selected values requires approval for each request and
  is limited to 20 saved rows and 8 KiB.
- Review and edit proposals for tables, relationships, sheets, forms, SQL,
  formulas, reports, charts, dashboards and Python cells. Saving a proposed
  notebook leaves its code unexecuted.
- Report proposals can follow up to six related tables through unambiguous
  many-to-one relationships, such as readings, stations and regions.
- Connect external clients through 34 MCP tools over stdio or local
  Streamable HTTP. Limit access by client, database, column, saved object,
  operation, row count and expiry. Review activity and revoke active grants.
- MCP checks saved SQLite notebook results against the same revisions and
  cell status as local reports. It rejects failed or stale results, reports
  partial deliveries and preserves request IDs on access and concurrency errors.
- Share selected SQLite record forms through a separate, optional HTTPS
  service. Restrict rows and fields, assign viewer, editor or designer roles,
  set expiry and grant CSV export separately. The desktop and REST API stay
  on loopback.

### Examples and Help

- Trace discounted sales by product ID, inspect the optical measurements
  dashboard and review excluded measurements. Existing demo copies keep
  their data, saved definitions and notebooks.
- Update the interface and offline Help in English, Italian, French, German,
  Spanish and Portuguese. Add a guide to MCP clients, permissions and tools.
- Switching languages keeps the Help reading position, index focus, unsaved
  edits and notebook results. Help now covers stale cells, clearing outputs
  and percentages calculated from group totals.

## [1.2.4.1] – 2026-12-04

### Changes

- Create and edit calculated columns from the toolbar of a saved sheet. Select
  fields, preview the result on sample rows and save the formula with the sheet.
- Design forms with sections, filters, summaries, detail tables and charts.
  The sales and margins example links its figures to the underlying sales rows.
- Open the sample database from the database picker. The standard demo and
  ACUSTICA share the room-treatment and tonal calculations. Both include the
  tonal Python notebook for plotting the spectrum and equal-loudness contours.
- Open each of the ten acoustic workbooks in its own local database. Use the
  Home button to return to the catalogue. The tonal workbook includes five
  worksheets and five charts. Select a source cell to inspect its Excel formula,
  or preview and edit the SQL formula used by a calculated result.
- Fix ACUSTICA startup from the Windows Start menu after an upgrade.
- Use DBVisual and its Help offline in English, Italian, French, German,
  Spanish or Portuguese. Settings can follow the system language or save an
  explicit choice. An unsupported system language defaults to English.

## [1.2.4.0] – 2026-12-03

### Changes

- Add offline English, Italian, French, German, Spanish and Portuguese interfaces
  and Help, with persistent System/explicit language selection. Detect the primary
  desktop UI or browser language; unsupported primary languages fall directly to
  English. Update mounted windows without discarding edits, reading rows or rerunning
  notebook cells. Keep numeric, date/time and explicit CSV conventions unchanged.
- Add a visual form designer with drag, keyboard movement, resizing, sections,
  source-linked filters, summaries, detail tables and saved charts. Preserve legacy
  forms, record-save review and concurrent definition checks. Share read-only preview
  and final rendering, show source rows and partial-result limits, and supply an
  editable Sales and margins form through Sample database.
- Check catalog keys and named parameters in CI and add reproducible Chromium
  acceptance coverage for forms, numerical source agreement and live language changes.

- Open the personal demo copy from Database → Open database.
- Translate complete Help paragraphs and align command names with the interface.

## [1.2.3.0] – 2026-12-02

The Windows installer is unsigned. Both installer filenames now include the release version.

- Keep encrypted DuckDB readers and writers on independent transactions. Match floating-point
  optimistic guards at column precision and omit types without safe equality operators.
- Fix clipboard confirmations, automatic desktop ports, loopback-only binds and the web-mode
  fallback when pywebview is absent. Validate local Host headers at startup.
- Export timezone-aware and unsupported database values safely to Excel; preserve literal SQL
  colons, pasted NULL/boolean values, whole-number validation and SQLite UNC paths.
- Update Anthropic and Google defaults. Save schema lists, reflect read-only views including
  DuckDB, and migrate existing metadata stores transactionally.
- Accept read-only VALUES and DuckDB inspection statements, preserve grouping field names,
  keep noncanonical numeric text intact, and handle session settings per dialect.
- Run editor reads and saves in workers with controls disabled. Treat dotted fields literally
  and generated database columns as read-only.
- Add Ubuntu Python 3.11/3.13 CI with PostgreSQL/MySQL services, server-type regressions,
  Ruff error checks and actions pinned to commit SHAs.
- Correct the offline Help, README, specification, packaging notes and published Wiki status.
- Known limitation: the installed TrustedHostMiddleware rejects IPv6 loopback Host headers;
  use 127.0.0.1 or localhost.

## [1.2.2.0] – 2026-12-01

The Windows installer for this release is unsigned.

- Add persistent Compact/Standard/Large density and System/Light/Dark appearance;
  update open views without losing edits or rerunning notebook cells.
- Open a saved database directly from Connections and view table data without
  saving a sheet. Keep PostgreSQL identity in Settings and add menu status help.
- Resize the data/analysis layout and inspect formulas against keyed input rows.
  Show chart columns, calculations, contributor rows and exclusions from one revision.
- Preserve CSV destination values, decimal precision and fractional times, reject
  superseded previews and compile ordinary MySQL text columns correctly.

- Browse for existing SQLite, DuckDB and SQLCipher files from New connection.
  Desktop uses the system Open dialog and web mode browses local folders.
  The selected file supplies a suggested connection name.
- Show a labelled Menu button at every width, highlight the current section
  and provide keyboard-accessible navigation and a Close menu action.
- Show connection fields for the chosen database type. Catch missing paths,
  invalid SQLite files during Test, and duplicate connection names.
- Ask for confirmation before removing a saved connection.
  Database selects the sole saved file connection
  automatically and links to Connections when none have been saved.
- Update in-app Help for opening database files, importing CSV, reviewing edits
  and using the side menu. Document which filters saved views and report snapshots
  retain, and explain how to open a file in the v1.2.1.0 desktop release.

### Data integrity

- Enforce the foreign keys declared in SQLite databases on every connection.
  Rows that already violate a relation are left as they are; new violations are refused.
- Save forms and sheets on SQLite tables whose time and date-time values were
  written without microseconds, with milliseconds or with a `T` separator. They
  no longer report a conflict on an unchanged record, and columns you did not
  edit keep their stored text.
- Keep a table's own columns named `__id__`, `__err__` or `__newRow` intact in
  sheets. Edits and deletes address the real primary key.
- Calculate totals, subtotals and chart aggregates exactly for integers and
  decimals of any width, including `NUMERIC(38,2)`. Large amounts no longer lose
  cents. Report grids and Excel snapshots show numbers beyond 15 significant
  digits as text with every digit.
- Read and write DuckDB `DECIMAL` columns without rounding them through a
  floating-point value.
- Ask before deleting a sheet, form, report, master-detail or application, and
  name the saved views and webhooks removed with it. Ask the same question
  wherever unsaved edits would be dropped: Back, the menu, another record or
  page, new filters and the settings dialogs of sheets, forms and master-detail.
- Report CSV export and snapshots contain the rows the grid shows, including
  column filters and sort order.
- A saved connection opens an existing SQLite file only and no longer accepts an
  in-memory database. Give related columns unique names when a lookup column
  collides with a column of the main table.
- Store each record's attachments in a folder of its own, derived from the table
  and the complete key. Attachments saved by earlier versions remain readable.
- When a CSV import fails after its table was created, undo the table on MySQL,
  MariaDB and Oracle too, and say whether the statement or the data failed.

- Keep a connection and its stored credentials consistent when the system
  keychain or the settings database fails: a failed create or edit leaves the
  previous connection working, and a removal names any credential it could not
  delete.

### Security

- Prevent SQL run on DuckDB connections from reading or writing other files and
  URLs. Import CSV files from the Database page.
- Accept only `http` and `https` webhook URLs. Remove stored webhook URLs and REST
  tokens together with their definition or application.
- State in the dialogs that the RLS identity is self-declared. An open RLS sheet or
  form stops loading and saving after the identity changes, until it is reopened.
- The Create table assistant sends table names and primary-key columns only, and
  accepts a single `CREATE TABLE` in return.
- Check imported definitions the same way in the pages, the JSON editor and the
  REST API. An unusable definition is refused with the reason (HTTP 422).

### Large tables

- Reports load up to a row limit (50,000 by default, selectable) and say when the
  query has more rows. Loading can be cancelled.
- Master-detail loads master records a page at a time, so opening it no longer
  depends on the size of the table.
- Table export writes to a file batch by batch and CSV import streams its rows.
  Both run in the background and can be stopped; a stopped import leaves no table.

### Live analysis

- **Analyze** on sheets and reports opens charts, statistics and calculated
  columns of the rows shown. They follow parameters, search, column filters,
  selection and unsaved sheet edits, with no Generate or Reload step. Unsaved
  edits are marked **Preview**.
- Show the analysis beside the grid, on the whole page of a small window, or in
  another window. Every view shows the same result and the editor keeps its
  edits, filters and selection.
- Update open analyses after a save in DBVisual, and reread on a chosen interval
  to find changes made by other programs. A failed reread keeps the last result
  and marks it **Stale**.
- Choose the rows analysed: all filtered rows, the current page or the selected
  rows. The scope and the row count are always shown.
- Chart columns, bars, lines and time series, XY scatter, histograms and pies.
  Add trend lines with equation and R², uncertainty bars that state what they
  mean, and data labels that stay on their record.
- Add calculated columns with units and see how a result depends on one input.
  Empty inputs give empty results; invalid rows show the reason.
- Save named analyses with the sheet or report. Download the chart as PNG or
  SVG and the points drawn as CSV.
- A saved analysis keeps the search, column filters, sort order and selected
  rows, and shows them again when you choose it by name.
- A chart names the categories it leaves out because they have no value.
- Click a chart value to see the source rows and columns used to calculate it.
  From its details, open **Series settings** to pin a label to the point.
- On a large result, quick changes of filter lead to one recomputation with the
  latest state instead of one per change. The report search box filters when
  typing pauses.
- **Back to data** closes the analysis panel at every window width.
- A custom SQL report can declare the fields that identify a row, so selected
  rows and pinned labels work on it.
- **Export rows** on an analysis writes the rows shown, in their order and
  with the calculated columns, as CSV, clipboard text, HTML or Excel. It states
  the scope, the row count and whether unsaved edits are included before you
  choose. HTML and Excel also record filters, sort order, formulas and statistics.
- A file holds one result even when filters or data change while it is written.
- **Copy (TSV)** on a sheet copies the rows shown, filtered and sorted, like
  **Export CSV**. Both report how many rows they held.
- Report snapshots record how many loaded rows they show and which search,
  column filters or row limit applied.
- An export made while a changed formula, filter or scope is still being
  recomputed holds the result on screen with the settings it was computed
  with, not the old values beside the new formula.
- The report chart builder with its **Generate** button is replaced by Analyze.

### Sample database

- **Sample database** in the side menu sets up an editable copy of
  `DBVisual_Demo.sqlite`, its connection and examples, offline. Later
  clicks reopen the same copy with your changes.
- **Sales, costs and margins** shows revenue by sales area and gross margin by
  product. A separate report shows purchases by supplier area. In the **Discount
  impact** notebook, change the discount and rerun the calculation to see how
  many additional units would recover the original gross margin. Existing personal
  examples are preserved on upgrade.
- Use **Open** or **Show data** to explore measured T20, room treatment with editable
  formulas, optical filters and calibration, or the notebook that screens spectra
  for candidate tonal components. Synthetic data and the workbook-derived case
  are labelled.

### Notebooks

- **Notebook** in the menu opens local Python notebooks with Python and Markdown
  cells: run a cell with Shift+Enter, run all, interrupt, restart the kernel and
  clear outputs. Text, errors, tables and charts appear under each cell.
- Cells run in a separate process on this computer. The process gets no
  password or token and reads data only through `dbv`.
- `dbv.read()` returns the rows of a sheet, a report or the open analysis with
  exact decimals, dates and empty values. **Open in notebook** on an analysis
  passes its filters, scope and unsaved edits.
- `dbv.publish()` shows a derived table and chart. `dbv.apply()` proposes a
  write that is saved in one transaction only after **Review write**.
- Cells that read data are marked **Stale** when the data changes. A cell can
  be set to run again when that happens.
- The rows `dbv.read()` returns and their `revision` number belong to the
  same result, also when the data changes during the read. A cell is marked
  **Stale** by the rows it actually read: a cell that read all rows notices a
  change outside the selection the analysis shows.
- Notebooks are Jupyter v4 `.ipynb` files. Import and export them; opening or
  importing never runs a cell, and scripts or HTML outputs of an imported file
  are not kept.

### CSV import and export

- Choose how a CSV file is written when importing it: columns separated by
  commas, semicolons or tabs; point or comma as decimal separator; the order of
  dates; 24- or 12-hour times. The delimiter is proposed from the first line.
- Import decimal numbers, dates and times as such, not as text. `12,50` is
  stored as 12.50 with both decimals; codes such as `00123` stay text; any
  column can be kept as text. A date such as `03/04/2026` follows the format
  you chose.
- See, before the table is created, the type of every column and its first
  values as written and as they will be stored.
- Offer as primary key only the columns whose stored values are all different.
  A column holding `1` and ` 1` was offered as key and the import then failed.
- Export a table in the same choice of formats. Left as proposed, the file is
  written as before.
- DBVisual shows numbers, dates and times in one form whatever the regional
  settings of the computer; formats are chosen only for CSV files.

### Usability

- Show an edited cell of a sheet or detail grid with its new value. It used to
  go back to the loaded value on screen, although the edit was kept and saved.
- Put the way back to the list above the name of every sheet, form, report,
  master-detail and notebook, at the top left, instead of among the toolbar
  buttons or at the bottom of the page.
- Name the open database on the Database page under **Open database**. Choose
  another there to switch, use **Close** to release the file, or **Open another
  database** to add one that is not in the list.

### Added

- Edit saved connections and enter driver options such as the SQL Server ODBC driver.
  A failed connection test names the cause.
- Applications page: every application with its definitions, with open, rename,
  edit and delete.
- Definition editor on sheets, forms, reports and the Applications page for
  validation rules, formulas, totals, attachment columns, dropdown values and
  report parameters. Help lists the settings.
- Choose a primary key when importing a CSV so the new table can be edited.
  Export a table exactly as stored or escaped for spreadsheet programs.
- About shows the versions, drivers and folders of the installation, to copy
  into a problem report. `DBVisual --diagnostics` writes the same to a file.
- Time and date-time pickers on forms. Lock and unlock saved views. Save a
  chart as an image. Rename forms, reports and master-detail definitions.

### Fixed

- A damaged settings file no longer prevents startup: it is kept under a
  `.corrupt` name and defaults apply. The desktop app writes errors to
  `dbvisual.log` in the user data folder.
- Validation rules with an invalid pattern, a date-time value or a non-finite
  number report a field error.
- Send webhooks in order from a bounded queue and report the result of Test.
- Say when resolving a conflict left nothing to write, and how many changes
  were skipped.
- Reuse the Default application, and create no application when saving the
  definition fails. Report parameters are typed and optional ones may stay empty.
- Sheet “Group by” sorts the rows by the chosen columns. Sheet CSV export
  escapes text that a spreadsheet would run as a formula.

## [1.2.1.0] – 2026-11-27

- Create an empty SQLite or DuckDB database from Connections. Choose a name and
  folder; the new file is registered as a connection and existing files are protected.
- Open Help over the current page and return to the same draft. The guide uses
  the app's blue header, a persistent Back to app button, a compact topic index
  on narrow screens and step-by-step instructions for opening databases and importing CSV.
- Keep inputs within the available width and reduce page headings and padding
  in small windows. Desktop builds check the guide layout and navigation in Chromium
  on Windows and WebKit on macOS.
- Fix the success notification after importing a CSV or changing a database schema.
- Remove the unused sample file `test.duckdb` from the source tree.

## [1.2.0.0] – 2026-11-26

### Added

- Added native build scripts for a per-user Windows x64 installer and a macOS
  Apple Silicon disk image. Both include the Python runtime. The Windows installer
  includes the offline WebView2 runtime.
- Read the version shown in About from the package metadata.
- Preview pending inserts, updates and deletes in sheets and forms. Resolve a
  concurrent edit against the original, local and current value of each field.
  Retrying checks the displayed database version again and keeps unrelated edits.
- Configure typed, optional or required query filters on saved forms and sheets.
  Fetch a bounded page ordered by the complete primary key. The page selector
  identifies the scope of grid search, totals and export.
- Arrange form fields on shared rows with widths from one to twelve columns.
  Narrow windows stack the fields in reading order. Existing forms retain their layout.
  The navigation drawer now opens on demand in a narrow desktop window.
- Added the local REST API for exporting and managing application definitions.
  Tokens are scoped to one application. Updates and deletes require an ETag.
  See the REST API reference in the repository.
- Versioned release commits publish both native installers after their builds and
  tests succeed.
- Run `python scripts/download_installers.py` from a source checkout to download
  both release packages into its `installers` directory.

### Security and data integrity

- Dispatch post-commit webhooks only for the originating definition. Two sheets
  connected to identically named tables can now have independent recipients.
- Apply the same single-query validation to reports, AI query previews and
  lookup lists. Use database read-only transactions on PostgreSQL, MySQL, DuckDB and
  Oracle and restore SQLite's read-only setting before returning a connection.
- Limit the local web UI to loopback. Require a local identity when opening an
  RLS-enabled PostgreSQL sheet or form. Pass the identity as a bound value.
- Validate attachment IDs and stage edits until save. Cancelling or rolling
  back a database write preserves the existing files. New uploads use the
  inserted record's primary key. Older uploads saved under a placeholder
  remain readable by their recorded ID.
- Require the complete primary key for record writes. Detect stale deletes,
  constrain detail writes to their parent and preserve unsaved edits when an
  optimistic concurrency check fails.
- Enforce metadata foreign keys, protect locked views and prevent a deleted
  connection's stored credentials from being inherited by a newly created one.
  Concurrent settings and encrypted-vault writes now preserve unrelated keys.

### Fixed

- Reflect DuckDB tables and ordered keys using its native catalog. Detect
  stale DuckDB writes from the rows actually affected. Reopen saved encrypted
  database connections with their stored key and refresh cached connections
  when their target or credentials change. The DuckDB extra requires 1.5.3 or
  newer for the tested reflection, CRUD and encrypted-file paths.
- Accept manually assigned record keys on insert and keep saved keys immutable.
  Save date and time inputs using the reflected database type and preserve
  generated DuckDB keys and defaults.
- Preserve rows with empty lookups and use every component of a composite
  foreign key when joining a related table.
- Quote schema identifiers using the target dialect, validate CSV headers and
  record lengths, preserve leading zeroes and roll back a failed SQLite table
  import including creation of the table.
- Paste labelled spreadsheet columns by name, preserving quoted tabs and newlines
  and keeping generated keys and lookup columns out of the insert.
- Preserve text as literal text in Excel snapshots and keep successive exports
  with the same title. Fix NULL counts and formula short-circuit evaluation.
- Honour the saved launch mode from both entry points and send Gemini API
  credentials in the request header.

## [1.1.0.0] – 2026-08-24

- Added navigable in-app help with page-by-page instructions and database setup.
- Added the About page with project, author, credits and licence information.

## [1.0.0.0] – 2026-08-24

- First tagged release of the local Python application. Included the query
  builder, editable sheets, forms, master-detail editing, reports, schema tools,
  saved views, snapshots, webhooks and optional AI assistance.
