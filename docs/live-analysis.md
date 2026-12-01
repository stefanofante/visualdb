# Live analysis for sheets and reports

Product requirements for the next desktop and local web release. All requirements
below belong to that release. They extend the [product specification](spec.md).
The examples use the English control names of the application.

## LA-01 • Open and use an analysis

Every chart must explain its displayed revision without relying on a demo-specific
title. Beside it show the source sheet/report/published notebook result, active
parameters and filters, actual category/X/group columns, and for each series its
actual Y column, unit, formula with operand columns, aggregation and percentage
denominator. Keep this mapping when titles and legend names are customized. Distinguish
analysed rows from valid contributors; identify missing/invalid exclusions, row limits
and unsaved drafts affecting the result. A notebook names its cell and published
result and claims database lineage only when that link is available.

**Show chart data** opens the actual plotted values inside DBVisual. Clicking a point,
bar, pie slice or histogram bin opens its contributing source-result rows, identified
by primary key when known, with included/excluded status and reason. A single point
shows its fields; an aggregate shows the operation and group, valid count and missing
observations; a calculated value shows its expression, operands and result. Provide
an explicit **Series settings** action. Keyed sheet rows can be located in the source;
SQL and keyless/notebook results use rows of the displayed revision, with no invented
database linkage.

Drawing, explanation, chart data and point detail must use one immutable snapshot,
including while another filter, parameter, date or formula is being recomputed and
in a detached window. PNG/SVG and HTML/Excel snapshots carry essential source,
column/operation/unit, scope and exclusion context. Acceptance includes renamed
`mean(duration_min)` grouped by department with 10, 20, NULL → 15, unchanged contributors
after sorting and 10 after filtering out 20, and a quantity × price series exposing
both operands. The Sales, costs and margins acceptance cases below verify pie
denominators, keyed sales contributors and consistent period changes.

A visible **Analyze** button on every open Sheet and Report opens three tabs:
**Charts**, **Statistics**, **Formulas**. On a wide screen the panel sits beside the
data with a resizable divider initially assigning two thirds to records. At 800 × 600
both panes remain visible; on phones **Data** and **Analysis** switch the existing
panes without discarding editor state. **Expand analysis** and **Restore layout**
preserve the divider position. On Windows
x64 and macOS ARM64, **Open in another window** creates an independent native window
that can be moved to another monitor. Web mode opens a separate browser tab. All
presentations follow the same live analysis. Opening, returning and closing a chart
preserve the editor's draft, selection and filters. A detached window remains usable
while the source editor is open. If the editor closes, show that the live link ended
and let the user reopen the saved analysis. Release its subscriptions and timers.

## LA-02 • Which records are being analyzed

Default to **All filtered rows** across database pages. Also offer **Current page**
and **Selected rows**. Show the scope and number of included detail rows beside the
chart. Define one result for query parameters, typed predicates, sheet/report search,
per-column grid filters, sort and group settings. Formulas usable as filters are
evaluated before their filters. Filter first, then apply the scope, then compute group
statistics. Page scope uses the page displayed from that filtered order. Selection is
the intersection of selected keys and matching rows. Group headers and subtotal rows
are presentation only. Sorting sets display order for categories where meaningful.
Numeric/time axes and trailing moving averages use their declared X order.

The table displays a page of that result. Charts, totals, statistics, clipboard and
exports use the scope shown on the action. Carry typed keys through sorting, joins
and pagination. A result without a persistent unique key still supports whole-result
analysis. Point pins and selections that must survive a requery require a declared,
validated unique key or an unambiguous series/group key. Explain that choice in the UI.

## LA-03 • Live updates and concurrent work

Update on a confirmed cell edit, insert, deletion, discard, save, parameter/filter
change, sort, selection, formula or chart setting. No Generate/Reload step. Recompute
group membership when an edit moves a row across a filter or group. A linked chart
shows the initiating editor's unsaved values and a **Preview** indicator. A successful
commit replaces the draft once. Discard restores the committed result under the
current filters. Failed or conflicting saves retain the draft and conflict state.
Other users' analysis windows receive committed changes only.

Another DBVisual session or an external SQL client can insert, update or delete
records. Refresh automatically after commit, including changes to joined tables.
Use native notifications where available and configured, and timed rereads on every
supported database otherwise. Provide a configurable interval and last successful
refresh time. While fetching, keep input responsive. Publish the newest requested
revision only. Mark a failed/disconnected view stale and retry on recovery. A changed
external record with a local draft follows the existing conflict workflow. Never
silently overwrite that draft. Session, connection and effective identity scope every
read and subscription, including detached windows and exports.

## LA-04 • Chart types, axes and controls

Provide vertical columns, horizontal bars, pie, line/time series, histogram and XY
scatter. Support raw observations and aggregated series. Preserve zoom, series legend
and pivot/group controls. Numeric X uses its actual spacing, dates use real elapsed time,
and frequency plots support logarithmic axes, unit labels and clearly identified
nonpositive values. Histogram bins show bounds and counts and total the valid inputs.
A pie requires a single chosen, nonnegative series with a positive total. If several
series are available, offer a selector. A zero total gives an empty chart with a reason.

Place a labelled **Chart elements** button next to the plot in every layout. Switch
titles, axis titles/units, legend, gridlines, labels, trend and error bars on or off
with immediate feedback. Clicking a series, line, label or bar opens its settings.
Use the same panel and controls with the keyboard. Offer choices applicable to the
selected chart and data type. Keep focus and zoom during ordinary live updates.

## LA-05 • Statistics

For the full scope and per group, report row count, valid count, missing count, sum,
min, max, mean, median, sample standard deviation and user-selected percentiles.
Use linear interpolation at position (n−1)p for a quantile p between zero and one.
Exclude missing values from numerical aggregates. Distinguish invalid inputs and
empty groups from measured zero. Sample deviation requires at least two valid values.
Preserve decimal precision for currency sums and differences. Round only for display.
Show the unit and number of valid observations used.

## LA-06 • Derived fields and sensitivity

Formula previews align record key, inputs, result and unit in a table, showing
selected records first and naming missing inputs and row errors. Analysis formulas
are explicitly distinguished from sheet formulas and never cause implicit writes.
Appearance changes update existing views without rerunning queries or notebook cells.

**Add calculated column** in Sheets and Reports offers field selection, a typed
expression, name, optional unit and an immediate preview. Resolve fields independently
of aliases and translated/display labels. Permit formulas to depend on other derived
fields. Validate dependencies and reject cycles. Explain invalid values at the row
and expression, including division by zero. A missing input propagates as missing
unless a function explicitly handles it. Reuse the restricted expression evaluator
and enforce bounded evaluation. Formula fields can drive filters, axes, statistics
and exports. Saving an analysis stores the expression in metadata.

**Vary an input** takes one numeric formula input, a baseline record, bounds and a
step or point count. Hold the remaining inputs at their displayed baseline values.
Draw the recalculated output against that input and show the units, baseline and
invalid points. This is a deterministic sensitivity analysis. Assign a statistical
interval only when an uncertainty method and its inputs are specified.

## LA-07 • Trends

Enable per-series linear, logarithmic, exponential, power and polynomial regression,
plus a trailing moving average with a selectable period. Choose the polynomial degree.
Use actual numeric X or elapsed time with a displayed origin/unit. Offer equation and
R² for applicable fitted models. Report valid sample count, insufficient distinct X
values, incompatible domains, rank deficiency and undefined R². Show the domain
and observation count for any excluded values. A moving average requires an ordered
series and starts at the first full window. Name the unit for the period (observations).
Fit the points shown for that series and label whether they represent raw or grouped
observations. Refresh on each result revision.

## LA-08 • Uncertainty and precision

Accept fixed ± amounts, percentages of the magnitude, symmetric/asymmetric uncertainty
columns and explicit lower/upper endpoints. Label the chosen interpretation and units.
Validate endpoints and magnitudes. XY plots support X and Y uncertainty independently.
For line series, offer an uncertainty band as well as error bars. Do not infer uncertainty
from decimal places or silently treat an absent uncertainty as zero.

For replicate observations grouped by the requested keys, offer sample standard
deviation, standard error of the mean and a two-sided confidence interval for the
mean (95% by default, configurable). Show the method, level where relevant, and
valid replicate count. Use Student's t for the stated independent-replicate model.
For a single replicate keep the point, omit the unavailable statistical interval and
explain why. A supplied instrument tolerance is separate from replicate dispersion.
Preserve user-supplied bounds and methods through live refresh and export.

## LA-09 • Data labels

Enable labels per series or per point. Offer all points, last point, extrema and
manually chosen points. For a pie support percentage of the displayed total.
Contents can use value, category, percentage or a database field, with unit and
number format. Avoid overlaps automatically and allow an individual label to be
repositioned. Store pins and manual offsets against the data key. A filtered-out
point loses its visible label and regains it on return. Reordering cannot transfer a
label to a different record. Preserve the same labels in the detached view and image.

## LA-10 • Save, reopen and export

A named analysis belongs to its source Sheet or Report. Save scope, filters, sort,
grouping, formula definitions, series, axes, units, statistics, trends, uncertainty,
sensitivity settings and labels. Save durable selections only when a stable key is
available. Reopen on current data. Keep old definitions and saved views readable.
Persist settings without writing target business data or exposing credentials.

Copy/export the chart as PNG and export SVG. CSV, HTML and Excel snapshots and chart
images capture a single revision, including the selected scope, active filters, sort
and calculated fields where the format supports them. Show scope, observation count
and preview status before exporting. Include them in snapshots. Group totals use the
same rows. Subsequent refreshes cannot alter the file already exported.

## LA-11 • One-click SQLite demo

Ship one offline example database named **DBVisual_Demo.sqlite**. Label synthetic
datasets and the workbook-derived numerical case separately. **Sample
database** in the side menu makes a writable personal copy on first use, registers
the connection and opens a chooser for the ready-to-use examples. Later invocations reopen
that copy, preserving edits. Each example has **Open data**. Give tables real primary
and foreign keys, units, meaningful names and enough rows for paging and group filters.
Include a previewable sheet and report for each domain.

| Domain | Data and required examples |
| --- | --- |
| Acoustics | Rooms, positions, before/after treatments, third-octave centre frequencies and replicate T20 values in seconds. Show mean T20 by band, log-frequency axis and replicate error bars. |
| Optics | Filters, samples, wavelengths and incident/transmitted power in the same unit. Compute percent transmittance and overlay spectra. Include calibration points for a linear fit, axis uncertainties and a pinned sample label. Demonstrate varying incident power in the formula. |
| Sales, costs and margins | Sales revenue by area, production costs and gross margin by product, separate material purchases by supplier area, and a notebook exploring discounts and additional sales units. Charts open with keyed contributors and period filters. |
| Room treatment (SQLite formulas) | Reproduce the [supplied numerical case](examples/reverberation-room.md) from its [input and reference values](examples/reverberation-room.json) with editable SQLite data, calculated fields, grouped results and charts. This exercise runs completely through the Sheet and Report interfaces. |
| Tonal component (Python notebook) | Read third-octave spectra from the same database and identify candidate bands by comparing neighbouring levels. LA-14 defines the signals, reference cases and outputs. |

## LA-12 • Delivery and verification

Ship all controls, data and help together from the same source revision on Windows
x64 and macOS ARM64. Web mode has feature parity with the separate-tab presentation.
Update the README, in-app Help, packaging notes and dated versioned changelog when
the functionality is implemented. Both builds include the offline fixture and its
saved analyses. Run source, browser and frozen-app smoke tests. Stefano performs
the final installed-product checks. Track source, candidate and installed results
separately so each pass identifies its platform and revision.

## LA-13 • Local Python notebook

Provide a notebook workspace accessible from the menu and from a Sheet or Report
via **Open in notebook**. Support ordered Python and Markdown cells, create/move/delete
cell, Run cell (Shift+Enter), Run all, Interrupt, Restart kernel and Clear outputs.
Show busy/idle, execution count, text, tracebacks, tables and plots inline. Reuse
variables across cells until restart. Keep source, order and allowed output types
through save/reopen and standard Jupyter notebook v4 import/export. Opening, importing
or displaying a notebook runs zero cells. Leave errors visible and the UI responsive.

Execute user-authored Python in a separate local process with the user's OS privileges.
Ship the runtime and supported analysis packages with both installers. No cloud
service, manual Python setup or external notebook server is required for the examples.
Treat arbitrary Python as trusted user code. Process separation enables interruption
and recovery, and grants no filesystem sandbox guarantee. Display Markdown and saved
outputs as inert content. Protect kernel channels from unrelated sessions, dispose of
them on close and avoid passing stored passwords or bearer tokens to the kernel.

Document a small data interface: discover available fields and units, read typed
records from the active analysis, and publish a derived table or series for charting.
An input carries the scope, filter revision, row keys and preview state. Readers inherit
the source connection/identity. By default transformations affect the notebook result.
Provide an explicit action to persist chosen outputs with a destination, key mapping,
preview and transaction. Reuse existing writable-field checks and conflict handling.
The source revision changing marks cell outputs stale. Allow the author to opt into
reactive recalculation for selected trusted calculations. Commit to a target database
only by explicit action through this interface. A saved chart bound to a published
result updates when a fresh execution publishes it. Reject late outputs from older runs.

## LA-14 • Detect a candidate tonal component in a notebook

Supply a notebook that reads synthetic spectra from SQLite, selects a measurement,
orders nominal third-octave bands by numeric centre frequency and plots minimum
band levels in dB. Store measurement ID, band ID, band order, frequency, level
metric and time weighting. For each interior band compare its minimum level to
**each** immediately adjacent nominal band. Display both differences and highlight
candidates reaching at least 5 dB on each side. Missing neighbours and spectrum
endpoints are unevaluable. Preserve the band catalogue when filtering a view.
Use steady-source, linear (unweighted-frequency), slow-time-weighted minimum band
levels for the example. Expose candidate, no candidate and insufficient-data cases.

Present this as a screening example. The additional equal-loudness comparison and
conditions for a regulatory correction require separate evidence. Do not assign an
automatic penalty. The example uses its own spectral data, independently of the
octave-band room-treatment calculation. [Italian Ministry of the Environment, decree
of 16 March 1998, Annex B §10](https://www.gazzettaufficiale.it/eli/id/1998/04/01/098A2679/sg).

## Implementation decisions

Decisions taken while implementing the requirements above. They refine, and
where stated limit, what the requirements leave open.

### Saved analyses (LA-06, LA-09, LA-10)

- A Sheet or Report definition has an optional `analyses` list. A definition
  without it loads as before. Each analysis carries a `version`; an analysis
  written by a newer release is kept verbatim on save and offered read-only.
- Analyses, calculated columns, series and label pins have stable ids. A field
  is referenced as a query field (by output name) or as a calculated column (by
  id); captions are stored separately. A label pin stores the row key.
- In an expression a field is written with its identifier: the field name when
  it is a valid name, otherwise the name with other characters replaced by `_`
  (`unit price` becomes `unit_price`, a clash gets a numeric suffix). The
  formula editor inserts identifiers from its field list.
- A missing input makes the result missing. `coalesce(a, b)` and
  `is_missing(a)` handle missing values explicitly. Division by zero and values
  outside a function's domain make the row invalid, with the reason shown.
  Calculated values are floating-point; sums of stored decimal columns stay exact.
- The checks of a saved definition also cover its analyses: unique ids and
  names, no calculated column named like a query field, no dependency cycle and
  no reference to an unknown field. For a custom SQL report the result columns
  are known only when it runs, so references to query fields are accepted as
  written and resolved when the analysis opens.

### Live link and windows (LA-01, LA-02, LA-03)

- One live session belongs to an open Sheet or Report and ends when that editor
  closes. The panel beside the grid, the full-page layout and a separate window
  are views of the same session and show the same result. The address of the
  separate view contains a random token; the view also refuses to open under a
  local identity other than the one the session was opened with, and a change
  of identity ends every session.
- In the desktop application **Open in another window** starts a second native
  window; in web mode it opens a browser tab.
- The analysis of a sheet covers every row of the filtered query, up to the
  report row limit (50,000), read with the same parameters and connection as
  the sheet's page. **Current page** is the page the sheet shows. A report
  analyses the rows it loaded, with its own row limit. When the limit cut the
  result, the scope line says so.
- The search box, the grid's column filters, its sort order and its selection
  are applied to the analysed rows by the same rules as in the grid. A grouped
  report display has no column filters or selection: the analysis then follows
  parameters and search only.
- Row identity is the primary key of the main table: always for a sheet, and
  for a builder report whose query keeps that key. A custom SQL report has no
  stable row key: it is analysed as a whole, **Selected rows** explains that
  the query needs the key, and a pinned label is tied to the group or series
  shown, with a note that it may not survive a reload.
- Freshness: an editor change recomputes from the rows already read, with no
  query; a commit made in DBVisual, REST API included, makes every open
  analysis reread; other changes are found by a reread every `refresh_seconds`
  (default 10, 0 = off, at most 3600), which runs only while a view is open.
  Only the newest reread is kept and a superseded one is cancelled. A failed
  reread keeps the previous result, marked **Stale** with the reason, and is
  retried at the next interval.
- A report's grid follows a reread of its analysis, keeping its column filters
  and sort order.
- A result above 5,000 rows is computed in a worker thread. While one result
  is being computed, further changes lead to a single recomputation with the
  latest state, and a result superseded meanwhile is not shown.
  Computation must keep navigation responsive, release cancelled reads and never
  publish a superseded generation, including for large results.

### Exports of the displayed result (LA-10)

- **Export rows** on the analysis writes the revision on screen: the rows of
  the scope shown, in the displayed order, query fields followed by calculated
  columns. The scope line, with row count and preview status, is shown in the
  menu before a format is chosen and repeated in the confirmation.
- The revision is copied when the user chooses a format. The file is written
  from that copy, so a filter, an edit or a reread during the export cannot
  produce a file that mixes two results.
- An export is the result on screen at that moment, whole. Rows, calculated
  columns with their expressions, filters, scope, preview status, statistics
  and percentiles all come from one computation: each computed result keeps
  the analysis settings it was computed with. While a changed setting is still
  being recomputed, the export holds the previous result with its previous
  settings, never the old values beside the new formula.
- HTML and Excel snapshots carry a description (analysis, source, scope and
  count, saved data or preview, search, column filters, sort, row limit, each
  calculated column with its expression and its count of invalid rows, units,
  time of the reread and of the export) and the statistics table of the same
  rows. CSV and the clipboard hold the table only.
- An empty or invalid calculated value is an empty cell. Exact decimals are
  written exactly; a number beyond 15 significant digits is text in Excel.
  Text that a spreadsheet would evaluate is neutralised in CSV and stored as a
  string in Excel.
- The sheet's own **Copy (TSV)** and **Export CSV** take the rows the grid
  shows on the current page, filtered and sorted, and say how many rows they
  held and whether unsaved edits were included. Other scopes are exported from
  the analysis. A report's own snapshots record how many loaded rows are shown,
  the search text and whether column filters or the row limit applied.

### Notebook (LA-13)

**Kernel.** DBVisual runs notebook cells in its own small kernel: a second
process started from the same executable (`--notebook-kernel` in a packaged
build, `python -m dbvisual.notebook.kernel` from source), so a packaged relaunch
enters kernel mode and never starts a second application. The interchange format remains Jupyter notebook v4.

- The application and the kernel talk over one private channel: a named pipe on
  Windows, a Unix socket in a private folder on macOS and Linux. The kernel
  must answer a challenge with a random key created for that kernel. The key is
  handed over in the kernel's environment and removed from it before any cell
  runs. No TCP port is opened.
- The kernel process receives no connection settings, password, bearer token or
  engine. Data reaches it only through the bridge below, read by the
  application with the source's connection and identity.
- **Interrupt** raises `KeyboardInterrupt` in the running cell. A cell blocked
  inside native code that ignores it is stopped with **Restart kernel**, which
  ends the process and starts a clean one. Closing the notebook, changing the
  local identity or closing DBVisual ends the kernel.
- Results of a run that was interrupted, restarted or superseded are discarded
  when they arrive late.
- Cell code is trusted user code and runs with the user's rights. Process
  separation gives interruption and recovery, not a sandbox.

**Packages.** The packaged runtime offers the Python standard library and the
bridge. The examples need nothing else. A notebook run from a source install
may import whatever that environment has; a matplotlib figure or a pandas
DataFrame is then shown inline. Adding numpy, pandas or matplotlib to the
installers is a size decision left open.

**Documents.** A notebook is a Jupyter notebook v4 file (`.ipynb`) in the
`notebooks` folder of the user data folder. Import accepts format 4.x and
refuses older formats with the reason. Opening, importing or displaying a
notebook runs no cell.

- Kept through save, reopen, import and export: cell order, type, source,
  execution count and these outputs: text streams, errors with traceback,
  `text/plain`, `image/png`, DBVisual's tables and published results.
  `text/html`, JavaScript and other rich outputs of an imported notebook are
  not displayed and not kept; their `text/plain` form is.
- A published result is stored as its rows (at most 5,000) and the names of its
  chart fields. Its chart is drawn again from them; chart options are never
  read from a file.
- Decimal arithmetic in a cell keeps 76 significant digits (Python's default is
  28), so sums and products of `NUMERIC(38)` values stay exact.
- Markdown is displayed sanitised. Saved outputs are displayed as inert text,
  images and tables.
- Output per cell is bounded: 1 MB of text, 200 displayed table rows (the full
  row count is stated), 5 MB per image.

**Data bridge.** Every notebook has an object named `dbv`:

| Name | What it does |
| --- | --- |
| `dbv.fields()` | The fields of the input: name, type, unit, whether part of the key, whether calculated. |
| `dbv.read(scope=None)` | The rows of the input as a `Table`: typed values (exact decimals, dates, empty as `None`), `keys`, `units`, `scope`, `revision`, `preview`. `scope` is `"all"`, `"page"` or `"selected"`; without it the scope of the analysis is used. |
| `dbv.publish(name, rows, x=None, y=None, kind="line")` | Shows a derived table under the cell, with a chart when `x` and `y` are given. Publishing the same name again from that cell replaces it. `kind` is `line`, `column`, `bar`, `scatter`, `pie` or `histogram`. |
| `dbv.apply(rows, table=..., key=[...])` | Proposes to write rows to a table of the source connection. Nothing is written by the call. |

- The input is the live analysis the notebook was opened from (**Open in
  notebook**), or the saved sheet or report the notebook is bound to when it is
  opened from the menu. It is read with the connection and identity of that
  source.
- A cell that read the input is marked **Stale** when the input changes
  afterwards. A cell marked **Rerun when data changes** by its author is run
  again automatically, but only in a kernel where the author already ran it.
- `dbv.publish` also accepts `source=<Table returned by dbv.read>` and aligned
  `row_keys=[[input keys for output row 1], ...]`. These optional links preserve
  the typed input snapshot and allow chart details to show the input rows used
  by each published result. Without links, details describe only published rows.
  The producing notebook and cell remain visible in either case.
- What "the input changed" means is decided by the rows the cell actually
  read, scope by scope. A cell that read `dbv.read("all")` is stale when any
  row of the filtered result changes, also while the analysis itself shows
  only the selected rows; a cell that read the selected rows is not.
- The rows a call returns and its `revision` number belong to the same result:
  both are taken at the same instant, before the rows are prepared for the
  kernel. `revision` counts the changes of the rows of that scope. If the
  input changes while a read is in progress, the cell gets the earlier rows
  with their own number and is stale as soon as it has them.
- `dbv.apply` opens **Review write**: the destination, the key, the rows to add
  and to change with old and new values. **Write to database** saves all of
  them in one transaction; a row changed meanwhile, an unknown column, a key
  that is not the table's primary key or a database error cancels the whole
  write. **Discard** drops the proposal.

### Saved view of an analysis (LA-10)

- **Save analysis** stores the search text, the column filters and the sort
  order of the editor with the analysis, and the selected rows when every row
  has a distinct key. Query parameters are not stored: an analysis reopens on
  the current data and prompts.
- Choosing a saved analysis by name, or opening its address
  (`?analysis=<id>` on the sheet or report), shows that view in the editor.
  The plain **Analyze** button opens the analysis without changing the
  editor's filters, as LA-01 requires.
- A custom SQL report can declare the fields that identify a row
  (`key_fields`, for example the key of a view). Each result is checked: the
  key is used for selections and pinned labels only while every row has a
  complete, distinct key.

### Sample database (LA-11, LA-14)

**Sales, costs and margins** replaces the financial example. Sales rows have a
primary key, sale date, sales area, product/category, quantity, net unit price and
the production unit cost attributable to that sale. Ordinary analysis formulas
compute revenue = quantity × price, production cost = quantity × unit cost, gross
margin = revenue − production cost. Group margin percentage is sum(margin) /
sum(revenue), never the average of row percentages. Seed several months, products
sold in multiple areas and a loss-making sale. Purchases have a key, date, supplier,
supplier area, material, quantity and unit price. Purchase spending is separate from
production cost and is never subtracted again from sales margin.

Open with Revenue by sales area (pie, EUR, period total/percentage denominator),
Gross margin by product (bars including negative values), and Purchases by supplier
area (bars). Clicks expose keyed contributing rows and their actual formula operands.
Period/area filters, drafts, totals and point details share the displayed revision.
Acceptance period: North EUR 300, South EUR 200 → EUR 500, 60%/40%; editing North
quantity raises revenue to EUR 400 → EUR 600, 66.7%/33.3%, with corresponding cost and
margin changes. Changing period updates chart and contributors together.

The Sample database menu also opens a ready Python notebook, **Discount impact**.
Its initial editable cell sets discount (default 10%), period and sales area. A normal
dbv.read supplies sales rows; filter those rows explicitly and retain their keys and
operands with the published result. For each product compute quantity, revenue, cost,
current margin, discounted revenue/margin, quantity-weighted discounted unit margin,
ceil(original margin / discounted unit margin) total units and additional units. State
the assumption that additional units have the same average discounted price and
average production cost as the selected product/period. Identify initially losing
products separately. A positive original margin with nonpositive discounted unit
margin is **Margin cannot be recovered by increasing volume**; do not draw a zero bar.
Publish **Discount impact by product** and a horizontal bar chart **Additional units
needed to maintain gross margin**, ordered by additional units, carrying discount,
period, area, cell/result identity and linked input sales rows. Keep the revenue pie.
From a clean kernel 10 units × EUR 50, unit cost EUR 30 gives EUR 200 margin: 10%
discount → 14 total, +4; 20% → 20 total, +10; 40% → impossible recovery.

Fresh installations ship only the current catalog. Upgrade existing personal demo
copies additively and transactionally, preserving user-edited data/definitions/notebooks.
Retire previous financial examples from the active catalog; preserve older personal
content in an explicitly named archive when removal would destroy user work. Repeat
setup safely and test interrupted/repeated setup as well as a previous-version copy.

- `DBVisual_Demo.sqlite` is written by `python -m dbvisual.demo.build` from
  fixed rules and from `docs/examples/reverberation-room.json`, and shipped in
  the package. A test rebuilds it and compares it with the shipped file.
- The entry is the last one of the side menu, after **About**, and not a
  button on Connections: setting up or reopening the examples is occasional,
  and the Connections page keeps the actions of daily work. It is available
  from every page and asks before leaving one with unsaved edits.
- **Sample database** copies it to `demo/` in the user data folder on
  first use, registers the connection **DBVisual Demo**, saves the examples
  under the application **DBVisual Demo** and stores the notebook **Tonal
  component**. The copy is written under a temporary name and renamed; an
  existing copy, definition or notebook is never replaced; a file lock makes
  concurrent attempts run one after the other. A setup interrupted at any
  point is completed by the next click.
- `demo_dataset` in the database labels each dataset `synthetic` or
  `workbook`, and the chooser shows that label.
- SQL does joins and sums only, in the keyed views `rt_fixed`, `rt_prediction`
  and `rt_level_at_distance`. Every formula of the worked example is a
  calculated column of a saved analysis, visible and editable under
  **Analyze → Formulas**: absorption `area × alpha`, total absorption, T60,
  both target curves, the residual, the workbook's “S*A” diagnostic, the mean
  coefficient, the room constant, the level at a distance, the −6 dB reference
  and the pressure and power conversion. No SQLite math function is used.
- The workbook diagnostic `0.16 × V / (T60 − target)` is computed for every
  band and labelled as such; the reference values cover the first two bands. A
  zero residual gives an invalid row.
- Tonal notebook: levels have one decimal, so each difference is rounded to one
  decimal before it is compared with 5 dB. The report lists every catalogue
  band for every measurement, with an empty level where none was measured, so
  a missing neighbour is seen as missing.

### Design and numerical references

- [Microsoft Excel chart labels](https://support.microsoft.com/en-us/office/edit-titles-or-data-labels-in-a-chart) and [error bars](https://support.microsoft.com/en-us/office/add-change-or-remove-error-bars-in-a-chart).
- [NIST confidence limits for the mean](https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm) and [measurement uncertainty and sensitivity coefficients](https://www.nist.gov/pml/nist-technical-note-1297/nist-tn-1297-5-combined-standard-uncertainty).
- [Jupyter notebook format](https://nbformat.readthedocs.io/en/latest/format_description.html) and [Jupyter's notebook trust model](https://jupyter-server.readthedocs.io/en/stable/operators/security.html).
