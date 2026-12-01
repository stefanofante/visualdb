# Implement live analysis, notebooks and the SQLite demo

Read the [release requirements](../live-analysis.md), the [product specification](../spec.md)
and the [room-treatment case](../examples/reverberation-room.md) first. Deliver
LA-01 through LA-14 together. This plan specifies work to do. Acceptance requires
the workflows to work through the actual Sheet, Report, Connections and notebook UI.

## Starting point and order

Start from the current development branch, including Stefano's review fixes. Inspect
the changes in the modules below before editing. The technical review of 1 December
lists historical findings. Use the actual branch and regression tests to establish
which ones still apply. The plan does not certify their closure. Reuse corrections
to keys, decimal arithmetic, result scopes, session identity and paging. Document a
new design decision in the specification before changing the implementation.

At the planning baseline, Report has ECharts and basic aggregates, SheetGrid has a
row formula evaluator, and the two editors have different filter paths. A separately
opened target is a different NiceGUI client. Rendering a second copy of the Report
page would lose the draft, current column filters and selection. Ship working
vertical slices in the following order.

| Step | Depends on | Result to verify | Requirements |
| --- | --- | --- | --- |
| 1 | Current source | Versioned definitions reopen and survive export/import | LA-06, LA-09, LA-10 |
| 2 | 1 | One typed, ordered data result with filters, scopes and draft overlay | LA-02, LA-03 |
| 3 | 2 | A live chart in three layouts, including two linked clients | LA-01, LA-03, LA-04 |
| 4 | 1–3 | Formulas, statistics, sensitivity, trends, uncertainty and labels | LA-04–LA-09 |
| 5 | 2–4 | Consistent exports, snapshots and reconnect behaviour | LA-02, LA-03, LA-10 |
| 6 | 1–3 | Local Python cells read data and publish derived results | LA-13 |
| 7 | 4–6 | One-click SQLite demo including room formulas and tonal notebook | LA-11, LA-13, LA-14 |
| 8 | 1–7 | Automated regression evidence, documentation and native acceptance instructions | LA-01–LA-14 |

### 1. Persist the analysis configuration

Extend the typed SheetSpec and ReportSpec in
[the sheet service](../../dbvisual/app/sheet_service.py) and
[the report service](../../dbvisual/app/report_service.py) with a versioned,
optional collection of named analyses. Keep old definitions without that collection
loadable. Define stable IDs for analyses, fields, series and pins. Store a field
reference by source identity or expression ID, with its display label separate.
Persist chart type, axes, units, formulas, scopes, filters, order, groups, element
styles and sensitivity settings. Store no live result rows or kernel credentials in
a definition. Keep private/locked saved-view behaviour when accessing existing views.

Use the conditional update facilities of the [metadata store](../../dbvisual/meta/store.py).
Exercise same-definition concurrent edits, old fixtures, unknown model versions,
and [REST definition](../rest-api.md) round trips with ETags. Save a notebook as its
own local notebook document with source association. Keep its file import/export
separate from the existing definition API.

### 2. Make data scope a shared operation

Start with [the query compiler](../../dbvisual/core/compiler.py),
[editor paging](../../dbvisual/app/editor_query.py), [the grid](../../dbvisual/app/components/grid.py)
and [Report](../../dbvisual/app/pages/reports.py). Capture actual grid filter/sort
models and selection changes. Normalize them to typed operations shared with the
database query path. Keep values separate from internal keys. Carry composite keys,
source alias mapping, read-only session settings, units, decimal values and NULLs.
For custom SQL reuse the validated [read-only result path](../../dbvisual/core/readonly.py).
Support a keyless read-only query without claiming stable row pins on ambiguous results.

Apply compatible predicates and aggregations in the database. Stream in bounded
batches when a derived expression or a driver needs application-side evaluation.
Sorting or exact quantiles that require all values may use a bounded-memory local
sort. Record one immutable result revision. Apply draft inserts, edits and deletes
before deciding which rows match, including rows entering a previously pushed-down
filter. Then order, scope and aggregate. Page changes must leave whole-result totals
unchanged. Include changes to operands in related tables in invalidation. Retain the
committed snapshot if a dirty editor encounters a conflicting external change and
preserve the local values for reconciliation.

### 3. Link windows and deliver realtime refresh

Add **Analyze** to [Sheets](../../dbvisual/app/pages/sheets.py) and
[Reports](../../dbvisual/app/pages/reports.py). Implement the side panel, full page
and linked window/tab as views of one editing session. Bind linked views explicitly
to their source and effective identity. Give each edit, filter operation and
refresh request a generation number. Install completed results only for the current
generation. Release database cursors, client subscriptions and timers when no
subscriber remains. Invalidate the handle on identity change or parent closure.

Use an immediate local notification after a successful transaction. Include edits
from Sheet, Form and Master-Detail to a shared source. Integrate with
[CRUD events](../../dbvisual/core/events.py) without sending preview events to
webhooks. Use a user-configurable background poll when external change notifications
are unavailable. Detect same-count changes and updates to joins. Perform reads
off the UI loop and avoid accumulating refresh jobs if a query exceeds the interval.

Open and move a real second native window on Windows and macOS. A second ordinary
browser page is sufficient only for the web path. Keep keyboard focus, draft and
filters on return. Reconnect a closed tab, close the parent first, and check clean
shutdown. Verify that overlapping refreshes publish the latest filter choice.

### 4. Implement the analytical controls

- **Formulas.** Extend the [restricted evaluator](../../dbvisual/app/formula.py)
  and connect it to the normal Sheet and Report editors. Add field picker,
  dependencies, typed preview and errors. Cover invalid names, alias collisions,
  cycles, division by zero, NULL and numeric limits. Verify optional derived fields
  survive definition edits and never enter a database write operation. Sensitivity
  samples use the same evaluator with one varied input.
- **Statistics.** Work from valid observations in each displayed group. Test
  count/missing count, sum, min, max, mean, median, sample deviation and percentile
  interpolation. Preserve exact currency sums through CSV/XLSX export, using
  explicitly typed text for values outside spreadsheet numeric precision where
  needed. Convert to plotting coordinates only at the rendering boundary.
- **Charts.** Reuse ECharts. Add raw numeric/time XY, horizontal bars, histograms,
  explicit pie-series selection and log axes beside current report chart types.
  Test dates at irregular intervals, mixed series and real frequency spacing.
  Make missing bins and an empty filter result explicit.
- **Trend.** Compute independently of ECharts labels. Test the six regressions/
  smoothers in LA-07 (five fitted models and moving average). Define linear fits
  in data coordinates. For exponential/power fits document the selected objective
  and residual units. Report R² on a named response scale. Use numerically stable
  polynomial fitting and reject underdetermined/degenerate fits. Display sample
  count and invalid domains. Use a real time origin for date axes.
- **Uncertainty.** Validate absolute/percentage, offset/bounds and replicate
  inputs. Use independent X/Y extents and line bands. Check sign, units, missing
  values, degrees of freedom and singletons. Show the method in the legend and
  tooltip, and preserve it in exports.
- **Labels.** Expose Chart elements in all layouts. Direct selection and keyboard
  access must reach the same controls. Test auto placement, manual drag, values
  from fields, units and pie percentages. Sort/filter/reopen a pinned point and
  confirm that its identity and manual position survive.

### 5. Export the displayed revision

Update [snapshot_service.py](../../dbvisual/app/snapshot_service.py), clipboard and
grid download handlers to consume the same scope as the screen. Freeze one generation
at export start. Respect column filters, sort, draft status, calculated columns,
group subtotals and row selection in CSV, HTML and XLSX. Preserve text as text
when exported for spreadsheets. Use the same chart options for PNG/SVG, including
legend, labels, units and uncertainty. Parse the exported table and compare ordered
keys, counts and values with the displayed revision. Change a filter mid-export,
then reopen the file to check it contains a single, internally consistent result.

### 6. Build a local notebook that operates on the data

Use standard nbformat v4 interchange and a separately managed local Python kernel.
Evaluate ipykernel/jupyter_client and their frozen-runtime footprint on both targets
before choosing the kernel launch command. A packaged relaunch must select kernel
mode rather than recursively starting DBVisual. Provide a cell editor usable by
keyboard, markdown preview, typed outputs, execution count, run/interrupt/restart,
save/reopen and tracebacks. Bound output buffering and handle worker death.

Document the exact public names of three bridge operations for reading scoped data,
publishing a derived table/series, and explicitly applying reviewed outputs to a
destination. Show at least one typed DataFrame or equivalent tabular example in Help.
Pass a revision and a session-specific handle, keeping passwords and pooled engine
objects in the app. Preserve nulls, units, composite keys and precision across the
boundary. Source changes mark outputs stale; explicitly enabled reactive cells can
publish a fresh result. Use an explicit write review for the bridge's persistent
outputs. Arbitrary user Python runs with local user rights. Opening an imported
notebook, restoring a session or rendering saved HTML must not start code execution.
Interrupt a long calculation, restart and run the whole example from a fresh kernel.

### 7. Build the examples into one portable SQLite database

Use a deterministic builder with declared units, primary/foreign keys and a small
manifest of example definitions. Package the generated **DBVisual_Demo.sqlite**
and the notebook locally. At first launch of the example, copy the asset into a
writable user location and register against the real connection ID. Repeated or
concurrent clicks must reuse a single complete copy and registration. If setup is
interrupted, retry without overwriting an existing user's edits. Test paths with
spaces and non-ASCII characters, a read-only install directory and offline use.

| Entry in the example chooser | Deliverable and numerical check |
| --- | --- |
| Measured T20 | Third-octave replicate data vs treatment. At one band use 0.80, 0.84 and 0.88 s. Verify 0.84 s mean and 0.04 s sample deviation. A single filtered replicate has no sample error bar. |
| **Room treatment — SQLite formulas** | Import both scenarios from the [numeric fixture](../examples/reverberation-room.json). Build editable input sheets, keyed group summaries, named formulas and a comparison report. Follow every calculation and tolerance in the [worked example](../examples/reverberation-room.md). Use SQLite views/grouping for joins and sums and expose the formulas for inspection and editing. At full occupancy and 500 Hz predict 1.38966 s initially and 0.502595 s after treatment. Change one surface coefficient and observe the recalculation. The entire exercise must pass with the notebook closed. |
| Optical filters and calibration | Use equal power units. Incident 10 mW and transmitted 5 mW give 50%. Vary incident power to 20 mW and obtain 25%. A zero denominator yields an invalid point. Include a linear calibration with known slope, X/Y uncertainty and a labelled sample. |
| Portfolio | Use fictional, dated EUR holdings and prices. Select the most recent available price at or before the valuation date. Two positions valued at EUR 30 and EUR 70 yield 30% and 70%. Mark missing prices. Show moving average and last-value label on the price history. |
| **Tonal component — Python notebook** | Seed normalized third-octave band centres and minimum levels. For consecutive bands at 800, 1000 and 1250 Hz, 45/51/46 dB qualifies at 1000 Hz (6 and 5 dB). Changing 51 to 50.9 dB removes the candidate. A missing neighbour is unevaluable. From a clean kernel use the bridge, calculate each difference, publish a result table and plot the marked spectrum. Demonstrate filtering by measurement, stale state and rerun. Describe the screening scope in LA-14. |

### 8. Acceptance and release handoff

Begin with the source suite and keep regression tests with their existing modules.
For the supported dialects exercise SQLite and DuckDB locally and gated integrations
on dedicated test databases with the existing environment variables. Record which
platforms/drivers actually ran. A skipped integration stays unverified.

| Check | Evidence required |
| --- | --- |
| Filter scopes | Use 120 rows across three 50-row pages. Record the expected ordered keys after a typed parameter, search and a column filter. Check All filtered, Current page and Selected rows across grid, statistics, chart, notebook input and each tabular export. |
| Live data | One dirty edit moves a record between groups. Check linked views before save, after discard, then after a successful save, conflict and rollback. From a different connection update a value without changing row count. The next completed poll or notification updates the chart. Disconnect/reconnect and confirm stale and recovery indicators. |
| Numeric and scientific | Two large cancelling currency amounts must retain the final cent. For x = 1, 2, 4 and y = 3, 5, 9 recover slope 2, intercept 1 and R² = 1. A three-observation moving average starts on the third observation. Validate replicate CIs against an independent t reference. Verify all numeric arrays for the room example, and both sides of the tonal threshold. |
| Usability | At 360×640, 785×548 and 1366×768 open each layout and use element toggles by keyboard. Pin a point, filter it out and back, and restore its label. Confirm that a chart on a second monitor follows source edits and undo/discard without stealing editor focus. |
| Load and freshness | Exercise a large result (e.g. 100,000 rows), rapid competing filters and a slow fetch. Record row count, machine, query time, input-to-paint time and peak memory. Demonstrate that UI navigation stays responsive, cancellation releases work and a superseded result never replaces the latest one. |
| Notebook lifecycle | Run/import/export/reopen a mixed Markdown/Python notebook, interrupt a long cell and restart. Verify no autoexecution on open, scoped reads, transactional preview/cancel, persistence of an explicit write, stale output handling and removal of the kernel on close. |
| Distribution | Verify resource inclusion in wheel and PyInstaller manifest, offline demo copy, notebook kernel launch and examples. Exercise native window attach/detach on Windows x64 and macOS ARM64. Record installed-product checks separately for Stefano. |

From the repository root, install the documented test extras, then run
`python -m pytest -q -rs` and the browser scenarios. Extend
[the source and frozen UI smoke](../../scripts/smoke_desktop.py),
[the desktop build](../../scripts/build_desktop.py) and existing test modules.
Day-to-day development stays on master. Update [README](../../README.md), in-app Help,
[packaging](../packaging.md), [REST docs](../rest-api.md) for affected definition
payloads, and [CHANGELOG](../../CHANGELOG.md) for delivered changes.
Stefano owns the installed-product check. Keep installer builds, release-branch
promotion, tags and publication on hold until requested. Before an authorized tag,
use the published version/date, derive release notes from that entry, and remove
the internal review file from the release as directed. Use commits without an AI co-author.

## Implementation prompt

Read docs/spec.md, docs/live-analysis.md and this plan at docs/plans/live-analysis.md.
Implement LA-01 through LA-14 in dependency order on the development branch, preserving
the review fixes present on the starting commit. Update the specification first if
implementation changes a contract. Build and verify each workflow from its public UI.
Use the room case as SQLite data with editable formulas, and use the tonal example
for Python notebook execution. Complete every acceptance check available in your
environment, recording platform-specific gaps accurately. Update user documentation
and the versioned changelog. Commit the work in verified steps without AI co-authors.
Leave installer builds, tags, release promotion and publication pending Stefano's request.
