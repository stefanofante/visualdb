"""In-app manual shared by the Help dialog and the standalone /help page."""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui

from dbvisual.i18n import HelpHTML
from dbvisual.i18n import t as tr

_STYLE = """
.hlp { --help-top: 0px; color: #1f2937; font-size: 16px; line-height: 1.55; }
.hlp.standalone { --help-top: 56px; }
.hlp-shell { display: grid; grid-template-columns: 216px minmax(0, 1fr);
  max-width: 1200px; margin: 0 auto; }
.hlp-sidebar { position: sticky; top: var(--help-top); align-self: start;
  max-height: calc(100vh - var(--help-top)); overflow-y: auto;
  padding: 16px; background: #f8fafc; border-right: 1px solid #dbe2eb; }
.hlp-nav h4 { color: #334155; font-size: 14px; line-height: 1.4;
  font-weight: 700; letter-spacing: normal; margin: 16px 0 4px; }
.hlp-nav h4:first-child { margin-top: 0; }
.hlp-nav a { display: block; padding: 3px 0; font-size: 14px; }
.hlp a { color: #1d4ed8; text-decoration: underline; text-underline-offset: 2px; }
.hlp a:focus-visible, .hlp summary:focus-visible { outline: 2px solid currentColor;
  outline-offset: 2px; }
.hlp-mobile-index { display: none; }
.hlp-main { min-width: 0; max-width: 88ch; padding: 20px 32px 48px; }
.hlp-main h1, .hlp-main h2, .hlp-main h3 { color: #172033;
  font-weight: 650; line-height: 1.3; letter-spacing: normal; }
.hlp-main h1 { font-size: 26px; margin: 0 0 8px; }
.hlp-main h2 { font-size: 21px; margin: 26px 0 8px;
  padding-top: 14px; border-top: 1px solid #dbe2eb; }
.hlp-main h3 { font-size: 17px; margin: 16px 0 5px; }
.hlp-main p { margin: 0 0 10px; }
.hlp-main ul, .hlp-main ol { padding-left: 1.5em; margin: 6px 0 12px; }
.hlp-main ul { list-style: disc; }
.hlp-main ol { list-style: decimal; }
.hlp-main li { margin: 0 0 4px; }
.hlp-main code { background: #f1f5f9; border-radius: 3px; padding: 1px 4px;
  font-family: ui-monospace, Consolas, monospace; font-size: .9em; overflow-wrap: anywhere; }
.hlp-main table { border-collapse: collapse; width: 100%; font-size: 14px; }
.hlp-main pre { background: #f1f5f9; border-radius: 4px; padding: 10px 12px;
  overflow-x: auto; font-size: 13px; line-height: 1.5; }
.hlp-main pre code { background: none; padding: 0; }
.hlp-main th, .hlp-main td { border: 1px solid #dbe2eb; padding: 6px;
  text-align: left; vertical-align: top; overflow-wrap: anywhere; }
.hlp-main th { background: #f1f5f9; }
.hlp-btn { font-weight: 600; }
.hlp-note, .hlp-tip { border-left: 3px solid #2563eb; background: #eff6ff;
  padding: 8px 12px; margin: 12px 0; }
.hlp-main section, .hlp-main h3[id] { scroll-margin-top: calc(var(--help-top) + 10px); }
@media (max-width: 840px) {
  .hlp-shell { display: block; }
  .hlp-sidebar { display: none; }
  .hlp-mobile-index { display: block; background: #f8fafc; padding: 8px 16px;
    border-bottom: 1px solid #dbe2eb; }
  .hlp-mobile-index summary { cursor: pointer; color: #1d4ed8; font-weight: 600; }
  .hlp-mobile-index nav { padding: 12px 6px 0; }
  .hlp-main { padding: 16px 16px 40px; }
}
@media (max-width: 480px) {
  .hlp-main h1 { font-size: 22px; }
  .hlp-main h2 { font-size: 19px; }
}
"""

# The HTML component replaces all translated blocks at once. The same blocks
# and links occur in the same order in every language.
_KEEP_READING_POSITION = r"""
(next, previous) => {
  if (next.props.innerHTML === previous.props.innerHTML) return;
  const host = previous.el;
  const guide = host.querySelector('.hlp');
  if (!guide) return;
  const sidebar = host.querySelector('.hlp-sidebar');
  const sidebarTop = sidebar.scrollTop;
  const expanded = host.querySelector('.hlp-mobile-index').open;
  const controls = 'a, summary, pre';
  const focused = [...host.querySelectorAll(controls)].indexOf(document.activeElement);
  const blocks = '.hlp-mobile-index :is(summary, a), .hlp-main :is(h1, h2, h3, p, li, tr, pre, .hlp-note)';
  const top = parseFloat(getComputedStyle(guide).getPropertyValue('--help-top'));
  const items = [...host.querySelectorAll(blocks)];
  const first = scrollY === 0 ? -1 : items.findIndex(item => {
    const rect = item.getBoundingClientRect();
    return rect.height && rect.top >= top && rect.top < innerHeight;
  });
  const offset = items[first]?.getBoundingClientRect().top;

  queueMicrotask(() => {
    if (!host.isConnected || guide.isConnected) return;
    host.querySelector('.hlp-mobile-index').open = expanded;
    host.querySelector('.hlp-sidebar').scrollTop = sidebarTop;
    if (focused >= 0) host.querySelectorAll(controls)[focused]?.focus({preventScroll: true});
    if (first >= 0) {
      const current = host.querySelectorAll(blocks)[first];
      if (current) window.scrollBy(0, current.getBoundingClientRect().top - offset);
    }
  });
}
"""

_NAV = """
<nav class="hlp-nav">
  <h4>Getting started</h4>
  <a href="#firststeps">First steps</a>
  <a href="#install">Install DBVisual</a>
  <a href="#run">Open the app</a>
  <a href="#create-db">Create a database</a>
  <a href="#sample">Try the sample database</a>
  <a href="#sqlite">Open a database file</a>
  <a href="#csv">Import a CSV file</a>
  <a href="#overview">Overview</a>
  <a href="#concepts">Key concepts</a>
  <h4>Pages</h4>
  <a href="#connections">Home</a>
  <a href="#workspace">Files and tabs</a>
  <a href="#dbconfig">Database configuration</a>
  <a href="#database">Database (schema)</a>
  <a href="#sheets">Sheets</a>
  <a href="#form-editor">Forms</a>
  <a href="#dashboard">Dashboard indicators</a>
  <a href="#reports">Reports</a>
  <a href="#analysis">Charts and statistics</a>
  <a href="#notebooks">Notebooks (Python)</a>
  <a href="#notebook-results">Reuse a result</a>
  <a href="#masterdetail">Master-detail</a>
  <a href="#applications">Applications</a>
  <a href="#ap">Build application</a>
  <a href="#auto">Local automation</a>
  <a href="#pkg">Export application</a>
  <a href="#rc">Compare</a>
  <a href="#dash">Explain change</a>
  <a href="#wc">Create application from Excel</a>
  <a href="#x">Import Excel</a>
  <a href="#measures">Measures</a>
  <a href="#definition">Definition reference</a>
  <a href="#settings">Settings</a>
  <a href="#about">About</a>
  <h4>Features</h4>
  <a href="#views">Saved views</a>
  <a href="#snapshots">Snapshots</a>
  <a href="#rest-api">Local REST API</a>
  <a href="#webhooks">Webhooks</a>
  <a href="#rls">Row-level security</a>
  <a href="#ai">AI assistant</a>
  <a href="#mcp">External clients (MCP)</a>
  <a href="#sharing">Shared forms</a>
  <a href="#security">Security and data storage</a>
  <a href="#packaging">Desktop packages</a>
  <a href="#faq">Troubleshooting</a>
</nav>
"""

_CONTENT = """
<div class="hlp-main">
<section id="firststeps">
<h1>First steps</h1>

<h3 id="run">Open the app</h3>
<p>On <strong>Windows</strong>, search for <strong>DBVisual</strong> in the Start menu. On a
<strong>Mac</strong>, open DBVisual from Applications.</p>
<p>On Home, choose Open database and select a SQLite or DuckDB file. For a server, choose Connect to server.</p>
<p>Open <strong>Menu</strong> at the top left. Choose <strong>Database</strong> to manage
tables or import CSV, <strong>Sheet</strong> to edit rows or <strong>Report</strong> to
query data. Use <strong>Close menu</strong> or press <kbd>Esc</kbd> to return.</p>
<p>Hover over a <strong>menu item</strong> or focus it with the keyboard to read its
description in the status bar.</p>
<p>Open Help in the top bar. In a narrow window, expand Guide topics. Back to app returns to
the editor you left open. If you opened Help at its own address, the button takes you to
Home.</p>

<h3 id="create-db">Create a database</h3>
<ol>
  <li>On <strong>Home</strong>, choose <strong>Create database</strong> and select
<strong>SQLite</strong> or <strong>DuckDB</strong>.</li>
  <li>Enter a <strong>file name</strong> such as <em>Sales</em>. DBVisual adds the extension.
Accept the suggested folder, enter a path or use <strong>Choose folder</strong> on the
desktop.</li>
  <li>Choose <strong>Create</strong>. If the file exists, pick a different name. Open
<strong>Database</strong> to create a table or import a CSV file.</li>
</ol>
<h3 id="sample">Try the sample database</h3>
<h4>Open demo database</h4>
<ol>
  <li>Choose Open demo database on Home to open the example index. DBVisual keeps your changes in a personal copy.</li>
  <li>Use <strong>Open analysis</strong> for the chart, <strong>Open notebook</strong> for the
Python code or <strong>Open data</strong> for the source rows.</li>
  <li>To reopen your copy, go to <strong>Applications → DBVisual Demo</strong>.</li>
</ol>
<h4>ACUSTICA · 10 workbooks</h4>
<p>Open a workbook to edit its inputs and see the results. The source tabs show the original cells and formulas. DBVisual saves changes in your demo folder and leaves earlier ACUSTICA installations untouched.</p>
<table>
  <tr><th>Example</th><th>What it shows</th></tr>
  <tr><td>Measured T20</td><td>Mean reverberation time by third-octave band,
  before and after treatment, on a logarithmic frequency axis. Error bars are
  the sample deviation of three replicates; with one replicate there is no bar.
  Synthetic data.</td></tr>
  <tr><td>Room treatment — SQLite formulas</td><td>Predicted reverberation time
  of a room from its surfaces and absorption coefficients, with two target
  curves. The formulas are under <strong>Analyze → Formulas</strong> and can be
  edited. Change a coefficient in <strong>Open data</strong> and the chart
  follows. Numbers from the supplied workbook.</td></tr>
  <tr><td>Optical filters and calibration</td><td>Use <strong>Vary an input</strong> to change incident power and see its effect on
transmittance. A missing input invalidates the reading. The calibration plot shows
uncertainty on both axes.</td></tr>
  <tr><td>Sales, costs and margins</td><td>Compare revenue by area and production costs and margins by product. Select a bar or slice
to check the sales behind it.</td></tr>
  <tr><td>Purchases by supplier area</td><td>Check spending on materials by supplier area.</td></tr>
  <tr><td>Discount impact — Python notebook</td><td>Set the discount, period and sales area in the first code cell. Run all cells. At EUR 50
per unit and EUR 30 cost, matching the margin on 10 units takes 14 units at 10% off or 20
at 20% off. A 40% discount leaves no unit margin.</td></tr>
  <tr><td>Tonal component — Python notebook</td><td>A <a href="#notebooks">notebook</a>
  that compares each third-octave band with both neighbours and marks bands at
  least 5 dB above each. A screening aid only: it assigns no penalty. Synthetic
  data.</td></tr>
</table>

<h3 id="sqlite">Open a database file</h3>
<ol>
  <li>Extract ZIP archives first. To edit a database, save it in a folder where you can write
files.</li>
  <li>On Home, choose Open database and select a SQLite or DuckDB file. For a server, choose Connect to server.</li>
  <li>In Data, choose Open next to a table or view. Views and tables without a primary key are read-only.</li>
  <li>Check the folder or server in the header before saving. Home keeps tabs open. Close database closes its tabs after you confirm any discarded edits.</li>
</ol>

<h3 id="csv">Import a CSV file</h3>
<ol>
  <li>Use a UTF-8 file with column names on the first row. Separate fields with commas,
semicolons or tabs.</li>
  <li>Open the destination database or <a href="#create-db">create one</a>.</li>
  <li>In <strong>Database</strong>, choose <strong>Import CSV</strong>.</li>
  <li>Enter the <strong>new table name</strong> and select the file.</li>
  <li>Under <strong>How the file is written</strong>, check the <strong>Column
delimiter</strong> detected in the first line. Set the <strong>Decimal separator</strong>
and the formats for <strong>Dates</strong> and <strong>Times</strong>. The value
03/04/2026 means 3 April with day first and 4 March with month first.</li>
  <li>Check the type and sample values for each column. Use <strong>Keep as text</strong> to
preserve the original spelling. Codes such as <code>00123</code> already stay as text.</li>
  <li>For an editable table, select a <strong>primary key</strong>. Only columns with unique,
nonempty values after conversion qualify.</li>
  <li>Choose <strong>Review DDL</strong>, then <strong>Execute</strong>. The table appears in
the database. The CSV file stays unchanged.</li>
</ol>
<p>For <strong>CSV</strong> imports, SQLite proposes text when it cannot preserve a decimal
exactly. DuckDB retains exact decimals. Use the same format to reimport fractional seconds
and scientific notation.</p>
<h3>Edit imported rows</h3>
<p>To edit imported records, choose <a href="#sheets">Sheet</a> → <strong>New sheet</strong>,
select the application, connection, table and columns, then save and open the sheet.</p>
<p>Without a key the table is read-only. To query it, create a report, select the table and
columns in the query builder, save the report and load its data.</p>
<h3>Number, date and time formats</h3>
<p>Enter numbers, dates and times as <code>1234.50</code>, <code>2026-12-31</code> and
<code>13:30:00</code> regardless of system language. Choose the file format separately
when you <strong>import CSV</strong> or export from <a href="#database">Database</a>.</p>
</section>

<section id="install">
<h2>Install DBVisual</h2>
<p>On <strong>64-bit Windows 10 or 11</strong>, run the installer. It installs DBVisual for
your Windows account. If Windows denies access to Program Files, run the installer again
and accept the suggested folder.</p>
<p>On a <strong>Mac with Apple Silicon</strong>, open the disk image, drag DBVisual to
Applications and launch it there. Both desktop packages include Python.</p>
</section>

<section id="overview">
<h2>Overview</h2>
<p>A single connection can serve several sheets, forms and reports.</p>
<ul>
  <li>A <strong>connection</strong> identifies a database file or server.</li>
  <li>An <strong>application</strong> groups related definitions.</li>
  <li>A <strong>definition</strong> stores the settings of a sheet, form or report for one
connection.</li>
</ul>
<p>A sheet or form edits one main table. Use <a href="#masterdetail">master-detail</a> to
save edits to several linked tables together.</p>
<p>Before deleting a definition, check which saved views and webhooks will be removed with
it. The database tables remain intact.</p>
</section>

<section id="concepts">
<h2>Key concepts</h2>
<ul>
  <li>The <strong>main table</strong> holds the records you edit.</li>
  <li><strong>Related tables</strong> provide read-only values, such as a customer’s name beside
an order.</li>
  <li><strong>Optimistic locking</strong> stops a save if a record changed after you loaded it.
Compare the conflicting values before retrying.</li>
  <li>Your local <strong>identity</strong> is the email you enter in Settings. It selects
private views and supplies the address for PostgreSQL row policies. DBVisual does not
verify the address.</li>
</ul>
</section>

<section id="connections">
<h2>Home</h2>
<h3 id="workspace">Files and tabs</h3>
<p>You can also pass a path on the command line, for example <code>dbvisual
"Sales.db"</code>. Drop a file on the desktop window if the system supplies its full path.
Run <code>dbvisual --register-open-with</code> once to add DBVisual to Open With and keep
the current default app.</p>
<p>In the explorer, use Search objects to find tables, views or saved items in the active
database. Show more loads the next group. Check the path in Properties before editing
files with the same name.</p>
<p>Switch tabs to keep editors open. In Settings, turn on Restore tabs at startup to reopen
compatible tabs for the same databases. Save before quitting. Restored tabs read current
data.</p>
<h3>Create or remove a connection</h3>
<ul>
  <li>Choose <a href="#create-db">Create database</a> for a new SQLite or DuckDB file. DBVisual
saves its connection.</li>
  <li>For sheets and forms with PostgreSQL row policies, set the current identity in Settings.</li>
  <li>Remove from recent keeps the saved connection. Removing the connection deletes its credentials and leaves its objects without a connection.</li>
</ul>
<h3>Connection profiles</h3>
<ul>
  <li>Give the <strong>connection</strong> a name that distinguishes it from other profiles.</li>
  <li>Select the engine under <strong>Database type</strong>. For an encrypted SQLite file,
choose SQLite encrypted (SQLCipher).</li>
  <li>For a server, enter the <strong>host</strong> and <strong>port</strong>.</li>
  <li>Next to <strong>Database file</strong>, choose <strong>Browse…</strong> to select a local
file. For a server, enter the <strong>Database name</strong> instead. On Windows you can
also enter a UNC path to a shared folder your account can access.</li>
  <li>Enter the <strong>username</strong> and <strong>password</strong> for the server account.
DBVisual stores the password separately.</li>
  <li>Only encrypted files require a <strong>passphrase</strong>. DBVisual stores it as a
secret.</li>
  <li>Enter one name per line under <strong>Schemas</strong> or leave the list empty for the
default schema. DBVisual uses schema-qualified table names and lists read-only views,
including on DuckDB.</li>
</ul>
<p>See <a href="#rls">Row-level security</a> for the role and policy settings.</p>
</section>

<section id="dbconfig">
<h2>Database configuration</h2>
<p>In <strong>New connection</strong>, choose the <strong>database type</strong> to see the
required fields.</p>
<table>
  <tr><th>Database type</th><th>Connection details</th></tr>
  <tr><td>SQLite</td><td>Choose <strong>Browse…</strong> to select an existing database.</td></tr>
  <tr><td>DuckDB</td><td>Choose <strong>Browse…</strong> to select the file. Enter a passphrase only for an
encrypted database.</td></tr>
  <tr><td>PostgreSQL</td><td>Host, port (usually 5432), database, username and password.</td></tr>
  <tr><td>MySQL / MariaDB</td><td>Host, port (usually 3306), database, username and password.</td></tr>
  <tr><td>SQL Server</td><td>Host, port (usually 1433), database, username and password.
  Install a compatible ODBC driver on the computer.</td></tr>
  <tr><td>Oracle</td><td>Host, port (usually 1521), service or database, username and password.</td></tr>
  <tr><td>SQLite encrypted (SQLCipher)</td><td>Select the file with <strong>Browse…</strong> and enter its passphrase. The optional
SQLCipher driver is required.</td></tr>
</table>
<p>Under <strong>Driver options</strong>, enter one <code>key=value</code> pair per line. For
SQL Server, a common setting is <code>driver=ODBC Driver 18 for SQL Server</code>.</p>
<p>Use <strong>Test</strong> and then <strong>Save</strong>. To change the profile, choose
Edit connection from its menu. Leave the password blank to keep the stored one.</p>
<p>SQLite connections enforce the foreign keys declared in the database. DuckDB
connections cannot read or write other files or URLs from SQL
(<code>read_csv</code>, <code>COPY</code>, <code>ATTACH</code> and extensions
are disabled); import CSV files from the Database page instead.</p>
</section>

<section id="database">
<h2>Tables, columns and keys</h2>
<p>Open <code>/schema</code> to inspect the schema. DBVisual shows the SQL for each change
before you decide whether to run it.</p>
<h3>Database tools</h3>
<ul>
  <li>Select Structure to inspect columns, keys, indexes and the SQL that defines the table.</li>
  <li>Choose <span class="hlp-btn">Create table</span> to define columns and keys before adding
rows.</li>
  <li><span class="hlp-btn">Import CSV</span> creates a table. Check the detected types and
primary key in the <a href="#csv">import preview</a>. Tables without a <strong>primary
key</strong> have a limited, read-only preview.</li>
  <li>Choose the file format in <span class="hlp-btn">Export CSV</span> or
<span class="hlp-btn">Export for spreadsheet</span> before downloading a table.</li>
  <li>Open <span class="hlp-btn">Relationships</span> to see which foreign keys link the tables.</li>
</ul>
<h3>Table actions</h3>
<ul>
  <li>Expand a table to check each column’s type, whether it accepts NULL and whether it belongs
to the primary key.</li>
  <li><span class="hlp-btn">Add column</span> asks for the new column’s name and type.</li>
  <li><span class="hlp-btn">Delete column</span> removes the column and its values.</li>
  <li>Use <span class="hlp-btn">Export CSV</span> for data you plan to import again.</li>
  <li>Both exports include the entire table. Use <span class="hlp-btn">Stop</span> to interrupt
a transfer. Stopping a CSV import during loading leaves no new table.</li>
  <li><span class="hlp-btn">Export for spreadsheet</span> prefixes text starting with
<code>=</code>, <code>+</code>, <code>-</code> or <code>@</code> with an apostrophe so
Excel and LibreOffice read it as text.</li>
  <li><span class="hlp-btn">Delete table</span> removes the table and all its rows.</li>
</ul>
<h3>Review the SQL</h3>
<p>Read the SQL before executing it. If the operation deletes data, check <strong>I confirm I
have read the SQL</strong> to proceed.</p>
<h3>Create a table</h3>
<ul>
  <li>Enter the <strong>table name</strong> and each column’s name and type. Select
<strong>PK</strong> for the primary key and <strong>NOT NULL</strong> for required values.</li>
  <li>Use <span class="hlp-btn">Add column</span> for each additional field.</li>
  <li>Choose AI assistant to propose tables and relationships. Review each SQL statement before confirming.</li>
  <li>Choose <span class="hlp-btn">Review DDL</span> to check the table name, column types and
constraints in the generated SQL.</li>
</ul>
<div class="hlp-note">The connection needs permission to change the schema. SQLite cannot add or drop a foreign
key with ALTER TABLE.</div>
</section>

<section id="sheets">
<h2>Editing rows in a sheet</h2>
<p>In <code>/sheets</code>, open a saved sheet or use the pencil to rename it. The trash icon
deletes the definition after confirmation.</p>
<h3>Create a sheet</h3>
<ul>
  <li>Choose New sheet and enter a name. Select an application or create one, then choose the
connection.</li>
  <li>For a PostgreSQL table that uses row policies, select <strong>Row-level security</strong>.</li>
  <li>Select the <strong>Main table</strong> and the <strong>Columns</strong> you want to edit.
Use <strong>Related tables (read-only)</strong> to display values from linked records.</li>
</ul>
<h3>Save and review changes</h3>
<ul>
  <li><span class="hlp-btn">Save</span> opens <strong>Review pending changes</strong>. Check
additions, edits and deletions. <strong>Save changes</strong> commits them together.
<strong>Keep editing</strong> returns to the grid.</li>
  <li><span class="hlp-btn">Analyze</span> opens <a href="#analysis">charts and statistics</a>
that include unsaved edits.</li>
  <li>Use <span class="hlp-btn">Views</span> to reopen a <a href="#views">saved search or
grouping</a>.</li>
  <li>Use <span class="hlp-btn">Webhook</span> to <a href="#webhooks">send notifications</a>
after saving.</li>
  <li>Open <span class="hlp-btn">Definition</span> to edit validation, formulas, totals and
attachments. See the <a href="#definition">JSON reference</a>.</li>
  <li><span class="hlp-btn">← Sheets</span> returns to the list. Home keeps your editor open in
its tab. Save the sheet before quitting.</li>
</ul>
<h3 id="query-filters">Filters and pages in sheets and forms</h3>
<p>Set filters under <strong>Query settings</strong>. Choose <strong>Rows per page</strong>
and <strong>Apply filters</strong>. Use the arrows to change pages. Search, totals and
exports use the loaded page. To abandon edits, choose <strong>Discard edits</strong> and
confirm.</p>
<h3>Grid controls</h3>
<p>Group by product_id and use product as the label to keep namesakes separate. In a sheet, press F8 to go to the next invalid cell. Correct the highlighted values before saving.</p>
<ul>
  <li><strong>Search</strong> filters only the rows on the current page.</li>
  <li>Choose <span class="hlp-btn">Add row</span> (+) and fill in the required fields.</li>
  <li><span class="hlp-btn">Delete selected</span> marks rows for deletion at the next save.</li>
  <li><span class="hlp-btn">Copy (TSV)</span> copies the rows as shown on the loaded page,
including unsaved edits. The copy respects column filters and sort order. Check the row
count in the confirmation, then paste the tab-separated values into Excel.</li>
  <li>Use <span class="hlp-btn">Paste from Excel (TSV)</span>. Select <em>First row is a
header</em> if needed, then <span class="hlp-btn">Import</span>. Empty cells become NULL.
Boolean fields accept TRUE, FALSE, 1 or 0. Integer fields reject fractions.</li>
  <li>Use <span class="hlp-btn">Export CSV for spreadsheets</span> to download the loaded rows
with column filters and sorting applied. DBVisual prefixes text that a spreadsheet could
interpret as a formula with an apostrophe.</li>
  <li>If the sheet has an attachment column, select a row and open
<span class="hlp-btn">Attachments</span> to upload, download or delete its files.</li>
  <li>With <strong>Group by</strong>, choose a key and a label. Add key fields when several
columns identify a group. Expand a subtotal to check the rows. Save the grouping in Views.</li>
</ul>
<div class="hlp-note">Only the main table is editable. If another user has changed a row, compare the original,
your edit and the current value. Select the values to keep and choose <strong>Apply
choices and retry</strong>.</div>
<p>While a sheet, form or master-detail editor reads or saves records, its controls are
temporarily disabled. Other windows remain available. Database-generated columns are
read-only. A dot in a column name is part of the name.</p>
</section>

<section id="form-editor">
<h2>Forms and layouts</h2>
<p>Choose <strong>New form</strong>, select the connection and fields, then choose
<strong>Record editor</strong> to edit rows or <strong>Results and dashboard</strong> to
display summaries. Save the form, open it and choose <strong>Edit layout</strong>.</p>
<h3>Arrange fields and sections</h3>
<p>Choose Generate layout to preview fields and lookups offline. Apply the preview, align or resize the selected blocks, then save. Undo and redo work within the current layout session.</p>
<p>Select the fields and compare the proposed positions and widths. Use this layout applies
the changes to the draft. Try equal widths, equal spacing or moving a section. Preview the
result before saving.</p>
<h3 id="dashboard">Dashboard indicators</h3>
<p>Select a summary block and open Indicator. Choose a KPI, gauge, progress bar or trend. Use
a fixed reference or select a period field and compare the last two periods. A zero
reference leaves the percentage undefined.</p>
<p>Set the refresh interval in seconds in the layout editor. Zero disables automatic refresh.
Each source has its own read time. Check for partial or outdated data before choosing
Export displayed results to save a JSON snapshot.</p>
<p>In Optical measurements, open the gauge to inspect the mean, the reference and the excluded reading. Edit a summary to set units, thresholds and a comparison period. Check the last refresh time before using a result.</p>
<p>Click a field to add it. Select a block to edit its label. Drag the block or use the arrow
keys to move it. Drag the lower-right corner or press Shift+Left or Shift+Right to resize
it. Each row has 12 columns. Narrow windows stack the blocks in reading order.</p>
<p>Add a filter, summary, detail table or chart. Choose a saved sheet or report as the source
and a saved analysis for formulas and charts. Assign each filter to specific blocks or
leave the list empty to filter all blocks. Use ISO dates. Filters act on loaded rows
unless bound to a query parameter. A warning identifies partial results at the row limit,
initially 50,000.</p>
<p>Use <strong>Show source rows</strong> to check a total. Select a chart point to see
included and excluded rows. <strong>Preview</strong> leaves records unchanged.
<strong>Save layout</strong> checks for concurrent edits. <strong>Cancel</strong> keeps
the previous layout.</p>
<p>Try <strong>Home → Open demo database → Sales, costs and margins → Open form: Sales and
margins</strong>. Select period start, period end and sales area. Revenue,
production cost, gross margin, margin by product and sales detail use the same
sales and the existing revenue and margin formulas. This is a normal saved form
under DBVisual Demo: open Edit layout to adapt it.</p>
<h3>Edit a record</h3>
<ul>
  <li>Use the arrows to move between records. The counter shows your position on the current
page.</li>
  <li>Choose <span class="hlp-btn">New</span> to enter a record without changing the one on
screen.</li>
  <li><span class="hlp-btn">Save</span> checks the fields before asking for confirmation.
<span class="hlp-btn">Delete</span> shows the record to remove. Choose <strong>Save
changes</strong> to confirm or <strong>Keep editing</strong> to return.</li>
  <li>Use <a href="#query-filters">filters and page controls</a> to find records.</li>
  <li>Use <span class="hlp-btn">Webhook</span> to notify another service when you add, change or
delete a record.</li>
  <li><span class="hlp-btn">← Forms</span> returns to the list. Home keeps the form open in its
tab. Save the record before quitting.</li>
  <li>Open <span class="hlp-btn">Definition</span> to edit the <a href="#definition">JSON
settings</a> of the form.</li>
</ul>
<p>Enter a date, time or timestamp in ISO format (<code>2026-03-01</code>,
<code>14:30:00</code>, <code>2026-03-01T14:30:00</code>) or use the calendar and clock
icons.</p>
<p>A list of <em>available values</em> can display a label while storing its key. In
<strong>Definition</strong>, configure field types, defaults, attachments, validation
across fields and rules for showing or enabling controls.</p>
</section>

<section id="reports">
<h2>Reports (read-only)</h2>
<p>Open <strong>Reports</strong> to run, rename or delete a saved report.</p>
<h3>Create a report</h3>
<ul>
  <li>Choose New report. Enter a name, then select an application and connection.</li>
  <li>In <strong>Query builder</strong>, select the main table, columns and related tables. To
enter a query directly, use <strong>Custom SQL (read-only)</strong>.</li>
  <li>Enter one read-only query using <code>SELECT</code>, <code>WITH</code> or
<code>VALUES</code>. DuckDB also supports <code>PIVOT</code>, <code>SUMMARIZE</code> and
<code>DESCRIBE</code>. Use <span class="hlp-btn">Describe a report</span> to request a
draft. Review the query before choosing <span class="hlp-btn">Save</span>.</li>
</ul>
<p>Use <code>:name</code> for a parameter declared in <code>params</code>. DBVisual binds
only declared parameters outside quoted text. Colons in JSON, PostgreSQL casts and array
slices remain intact. A comment may follow the final semicolon.</p>
<h3>Load and group results</h3>
<ul>
  <li>Fill in any required <strong>parameters</strong> before loading the report.</li>
  <li><strong>Search</strong> filters the loaded rows.</li>
  <li>In Grouping and subtotals, set the levels, field and calculation (sum, mean, count,
minimum or maximum). Sort by label or subtotal, choose the order and apply the grouping.
Clear returns to the flat grid.</li>
  <li>For a margin percentage, choose Ratio of sums (%). Select the percentage column, set
Numerator to margin and Denominator to revenue. Each group and the grand total use 100 ×
total margin / total revenue. A missing or zero denominator leaves the result blank.
Grouped report exports include the totals. Sheet exports contain the detail rows.</li>
  <li><span class="hlp-btn">Load data</span> runs the query. The <strong>row limit</strong>
defaults to 50,000. If results are partial, totals, charts and exports cover only loaded
rows. Narrow the query or raise the limit. Use <span class="hlp-btn">Cancel loading</span>
to stop the query.</li>
  <li>Open <span class="hlp-btn">Views</span> to save the search and grouping or restore a
<a href="#views">saved view</a>.</li>
  <li>Choose <span class="hlp-btn">Snapshot HTML</span> or <span class="hlp-btn">Snapshot
Excel</span> to <a href="#snapshots">save a copy of the results</a>.</li>
  <li><span class="hlp-btn">Export CSV</span> uses the search results and respects column
filters and sorting in the flat grid.</li>
  <li>Choose <span class="hlp-btn">Definition</span> to edit the query and its parameters in the
<a href="#definition">JSON definition</a>.</li>
  <li><span class="hlp-btn">Analyze</span> updates <a href="#analysis">charts and statistics</a>
as you change parameters, filters or the selection.</li>
</ul>
</section>

<section id="analysis">
<h2>Analyze: live charts and statistics</h2>
<p>Choose <span class="hlp-btn">Analyze</span> on a sheet or report to chart the current
rows, calculate statistics or add a formula.</p>
<h3>Compare data and analysis</h3>
<ul>
  <li>Drag the divider to resize the grid and the analysis. In narrow windows, use
<span class="hlp-btn">Back to data</span> to return to the grid.</li>
  <li><span class="hlp-btn">Open in another window</span> shows the same analysis on a second
screen or in a browser tab. Your edits, filters and selection stay in place.</li>
</ul>
<h3>Rows included in the analysis</h3>
<ul>
  <li>Choose all filtered rows, the current page or selected rows. Check the scope and row count
under the analysis name.</li>
  <li>The analysis follows query parameters, search, column filters and sort order. If a row
limit applies, it uses only the rows loaded.</li>
  <li>A sheet edit appears immediately in the analysis with the label <strong>Preview</strong>.
Saving or discarding the edit clears the label. Previewing a change leaves the database
untouched and sends no webhook.</li>
</ul>
<h3>Refresh the analysis</h3>
<ul>
  <li>Saving changes in DBVisual refreshes the open analyses.</li>
  <li>DBVisual checks for external changes every 10 seconds by default. Change the interval in
<strong>Reread every (s)</strong>. Set it to zero to disable polling.</li>
  <li><strong>Stale</strong> means the last read failed. The previous result and the reason
remain visible while DBVisual retries.</li>
  <li>Closing the source sheet or report ends the <em>live link</em>. Reopen the source and
select the saved analysis to reconnect.</li>
</ul>
<h3>Charts</h3>
<p>Use <strong>Show chart data</strong> to inspect the plotted values. Select a point, bar,
slice or histogram bin to see the source rows and exclusions. Chart details list units,
formulas, filters and aggregations.</p>
<ul>
  <li>Choose columns, bars, lines, XY scatter, histogram or pie. Set the X axis and a value for
each series. Split by a field to compare groups. Plot individual values or their sum,
mean, median, minimum, maximum or count.</li>
  <li>In <span class="hlp-btn">Chart elements</span>, set titles, units and axis scales. Show or
hide the legend, gridlines, labels, trend lines and error bars.</li>
  <li>Open the gear beside a series to name it and adjust its <strong>trend</strong>,
<strong>uncertainty</strong> and <strong>labels</strong>. Choose a linear, logarithmic,
exponential, power or polynomial fit, or a moving average. Where available, display the
equation and R².</li>
  <li>Set error bars from a fixed amount, percentage, column or pair of bounds. Sample standard
deviation, standard error and confidence intervals for the mean require repeated
measurements. A note explains missing bars.</li>
  <li>Label all points, the last point, the extremes or individual records. A selected label
follows its record through sorting and filtering.</li>
</ul>
<h3>Statistics</h3>
<p>Select fields or use all numeric fields. Check valid, missing and invalid counts, sum,
range, mean, median, sample standard deviation and percentiles, optionally by group. Empty
cells count as missing.</p>
<h3>Formulas</h3>
<ul>
  <li>Choose <span class="hlp-btn">Add calculated column</span>, name it and enter an expression
using fields from the same row. Set the unit if needed. Check the preview against the
first rows.</li>
  <li>You can plot, summarize and export the column. Saving the analysis keeps the formula
without changing the database table.</li>
  <li>Missing input leaves the result empty. Division by zero or an argument outside a
function’s domain marks the row invalid and shows the reason.</li>
  <li>With <strong>Vary an input</strong>, set two endpoints for one input. The plot shows how
the formula responds across that range. The endpoints have no statistical interpretation.</li>
</ul>
<h3>Save and export</h3>
<ul>
  <li><span class="hlp-btn">Save analysis</span> stores the settings, search, filters and sort
order with the sheet or report. It also stores selected keys, when available. Reopening
reads the current rows.</li>
  <li>Open the arrow beside <span class="hlp-btn">Analyze</span> to restore or delete a saved
analysis or start a <strong>New analysis</strong>. Choosing
<span class="hlp-btn">Analyze</span> directly keeps the current filters.</li>
  <li>Before exporting rows, check the selection, count and unsaved edits. Download CSV, copy
TSV or save an HTML or Excel snapshot. The export includes calculated columns in the
displayed row order.</li>
  <li>HTML and Excel also record the scope, search, filters, sorting, formulas and statistics.
The file captures the result at the start of the export.</li>
  <li>Download plotted points with <span class="hlp-btn">Chart data (CSV)</span>. Use
<span class="hlp-btn">Image (PNG)</span> or <span class="hlp-btn">Image (SVG)</span> for
the chart itself.</li>
  <li>Exports preserve exact amounts and protect text that a spreadsheet might interpret as a
formula.</li>
</ul>
</section>

<section id="notebooks">
<h2>Notebooks (Python)</h2>
<p>In <code>/notebooks</code>, combine Python cells with Markdown notes. Each notebook runs
in its own local process. The desktop app includes Python.</p>
<h3>List</h3>
<ul>
  <li>Choose <span class="hlp-btn">New notebook</span> or <span class="hlp-btn">Import
notebook</span> for a Jupyter <code>.ipynb</code> file (format 4). From the list,
<span class="hlp-btn">Open</span>, rename, export as <code>.ipynb</code> or delete a
notebook.</li>
  <li>Opening or importing a notebook leaves the cells idle. Import keeps text, images and
tables from previous runs.</li>
  <li>Choose <span class="hlp-btn">Open in notebook</span> from an
<a href="#analysis">analysis</a> to keep its rows, filters and unsaved edits.</li>
</ul>
<h3>Cells</h3>
<ul>
  <li>Shift+Enter runs the cell and moves to the next one. Ctrl+Enter runs it in place.
On macOS, Command+Enter also runs it in place. Alt+Enter runs it and inserts
a Python cell below. Ctrl+Space completes names and dbv calls.</li>
  <li>Use Go to cell to search by number or by text in the first line. The numbered button
beside an outdated result takes you to the first cell to rerun. Navigation leaves the
code idle.</li>
  <li>Select a cell. Choose <span class="hlp-btn">Run through this cell</span> to run from the
top up to and including that cell. Choose <span class="hlp-btn">Run from this cell</span>
to run from there to the end. Use <span class="hlp-btn">Restart and execute all
cells</span> to clear variables and recalculate everything.</li>
  <li>Duplicate, move or convert the active cell. Undo and redo apply to structural edits. On
reopening, recover or discard the local draft. Recovery restores code without running it.</li>
  <li>A published result can contain up to 50,000 rows. A larger result raises an error. Browse
a published table 200 rows at a time. A table preview shows only the first 200 rows.</li>
  <li><span class="hlp-btn">Run cell</span> executes the active cell. <span class="hlp-btn">Run
all</span> stops at the first error. Brackets show execution order. <code>[*]</code> marks
the running cell.</li>
  <li>Variables and data lists the current variables and input fields.
<span class="hlp-btn">Restart kernel</span> clears variables.
<span class="hlp-btn">Interrupt</span> stops the running cell. If it keeps running,
restart the kernel.</li>
  <li>Expand the output to see the last expression or the line that caused an error. For a
chart, switch between the plot and its table. Drag the bottom edge to adjust the height.</li>
  <li>Use the cell menu to switch between <strong>Python</strong> and <strong>Markdown</strong>
or delete the cell. Press Shift+Enter to preview Markdown and choose
<span class="hlp-btn">Edit text</span> to return to the editor.</li>
  <li><span class="hlp-btn">Save</span> (Ctrl+S, ⌘S on macOS) stores code and completed results. If the file
changed on disk, export your edits before reopening it. Confirm <span class="hlp-btn">Clear outputs</span>
to remove all results. Variables remain in memory until you restart the kernel. Save
again to remove published results from the file.</li>
  <li>The status beside the notebook name tells you whether the kernel is running, idle or busy.
Closing the notebook stops its kernel and clears the variables.</li>
</ul>
<h3>Read rows with <code>dbv</code></h3>
<p>Each notebook has a <code>dbv</code> object. The line above the cells shows which source
<code>dbv.read()</code> will read.</p>
<table>
  <tr><th>Python call</th><th>Result</th></tr>
  <tr><td><code>dbv.fields()</code></td><td>Lists names, types, units, keys and calculated fields.</td></tr>
  <tr><td><code>dbv.read(scope=None)</code></td><td>Reads the current analysis by default. Set <code>scope</code> to <code>"all"</code> for
all filtered rows, <code>"page"</code> for this page or <code>"selected"</code> for the
selection.</td></tr>
  <tr><td><code>dbv.publish(name, rows, x=None, y=None, kind="line")</code></td>
  <td>Publishes a table. Supply <code>x</code> and <code>y</code> to plot fields. Set
<code>kind</code> to line, column, bar, scatter, pie or histogram.</td></tr>
  <tr><td><code>dbv.publish_scalar(name, value, unit="")</code></td>
  <td>Publishes one value and its unit. In a sheet formula, choose <span class="hlp-btn">Insert
a notebook value</span> to reference it.</td></tr>
  <tr><td><code>dbv.apply(rows, table=..., key=[...])</code></td><td>Prepares a write proposal. Check the rows and confirm the write above the cells.</td></tr>
</table>
<p>Tables retain database types, including <code>Decimal</code> for exact decimals, dates and
times. Empty cells contain <code>None</code>. This example calculates transmittance in the
demo database.</p>
<pre><code># DBVisual Demo · op_spectrum
t = dbv.read()
print(t.fields, t.units, t.scope)
valid = t.where(lambda r: r["incident_mw"] and r["transmitted_mw"] is not None)
points = [{"nm": r["wavelength_nm"],
           "T_pct": 100 * r["transmitted_mw"] / r["incident_mw"]}
          for r in valid.rows]
if points:
    dbv.publish("T (%)", points, x="nm", y="T_pct", kind="scatter", source=t)
    mean = sum(r["T_pct"] for r in points) / len(points)
    dbv.publish_scalar("Mean T", mean, unit="%", source=t)</code></pre>
<h3 id="notebook-results">Reuse a result</h3>
<p>Results and write proposals become available when the cell succeeds. Saving mid-run leaves
them out. An error, interruption or edit to the running code discards them. Save again
after the run finishes.</p>
<p>If you change a discount, run the calculation again before publishing. If a dependency is
out of date, run through the publishing cell and save. Recalculate older results whose
origin cannot be verified. Reconnect a result if its fields, units or types change.</p>
<p>Under the result, choose <span class="hlp-btn">Save notebook and link to report</span>.
Name the report and save it. The report reads the saved result without running Python.
Choose <span class="hlp-btn">Dashboard</span> to select a field and an aggregation.</p>
<p>In Discount impact, select April 2026 and North with a 10% discount. Run all cells. Compare revenue of 900 EUR with cost of 600 EUR and a margin of 300 EUR. The two products named Desk lamp have different identifiers.</p>
<ul>
  <li>Decimal calculations use 76 significant digits.</li>
  <li>If the source or a dependency changes, select <strong>Run through this cell</strong> to
recalculate in order. <strong>Rerun when data changes</strong> works only after you run
that cell yourself in the current kernel.</li>
  <li>The desktop app includes the Python standard library. When running from source you can
also use installed packages, for example pandas with <code>t.to_pandas()</code> or
matplotlib for plots.</li>
</ul>
<h3>Review and write rows</h3>
<ul>
  <li>After <code>dbv.apply</code>, open <strong>Review write</strong> above the cells. Check
the target table, the primary key and each proposed value against the stored value.</li>
  <li><span class="hlp-btn">Write to database</span> saves all rows together. If a row has
changed or the database rejects a value, the whole write fails.
<span class="hlp-btn">Discard</span> removes the proposal.</li>
  <li>Use the table’s primary key to identify the rows.</li>
</ul>
<h3>Before running code</h3>
<p>Check the code before running it. Python has your user account’s permissions on this
computer. DBVisual passes rows through <code>dbv</code> and keeps connection passwords and
tokens out of the notebook process.</p>
</section>

<section id="masterdetail">
<h2>Master-detail</h2>
<p>Open <code>/master-detail</code> to edit a parent record and its related rows together,
such as an order and its line items.</p>
<h3>Link the tables</h3>
<ul>
  <li>Choose New, enter a name and select the application, connection, main table and one or
more detail tables.</li>
  <li>Save and open the definition. Deleting it leaves the tables intact.</li>
</ul>
<h3>Edit linked records</h3>
<ul>
  <li>Use the arrows to change records. If you have unsaved edits, DBVisual asks for
confirmation before you change records or leave the editor.</li>
  <li>Each detail table needs exactly one foreign key to the main table’s single-column primary
key. DBVisual loads 200 master records per page.</li>
  <li><span class="hlp-btn">New master</span> starts a blank parent record.</li>
  <li><span class="hlp-btn">Save all</span> commits the parent and details in one transaction.
New rows receive the new parent key.</li>
</ul>
</section>

<section id="applications">
<h2>Applications</h2>
<p>When creating a sheet, form or report, select an application or enter a new application
name. If you leave the choice empty, DBVisual uses Default. A REST token covers one
application.</p>
<p>In <span class="hlp-btn">Applications</span>, open, rename or delete a definition. Use the
braces icon to edit its JSON. Deleting an application removes its definitions, views,
webhooks and REST token after confirmation. The database tables remain intact.</p>
</section>

<section id="measures">
<h2>Measures</h2>
<p>In Applications, open Measures and select a saved sheet or report. For a margin percentage,
choose Group or total and enter the formula below. Preview the included rows and keys before
saving. A missing or zero revenue total leaves the percentage blank. In a notebook, use the
saved measure’s ID in the second example.</p>
<pre>100 * sum(margin) / sum(revenue)</pre>
<pre>dbv.measure(measure_id)</pre>
</section>

<section id="x">
<h2>Import Excel</h2>
<p>Choose Import Excel on Home or in Database. Select a worksheet and include the header row in the
range. Use Add range for another block or sheet. Check the column types and map every field of a
composite key. Review the SQL and row counts before loading. To update existing records, reopen
a saved mapping and choose Update by key.</p>
</section>

<section id="wc">
<h2>Create application from Excel</h2>
<p>In Worksheet map, choose a tab. Use ← to find the sheets that supply its inputs and → to see
which sheets use its results. DBVisual reads formulas on hidden worksheets. It skips VBA and
Excel 4.0 macros. Cells that depend on them remain unresolved.</p>
<p>For each set of inputs, recalculate in Excel and enter the expected values by cell address in
Compare with Excel, for example {"Sales!D5":75.6}. Values saved in the file may be out of date.
After an edit, reopen the saved import, recalculate and review the differences before updating
reports and charts. Select a measure to draft a notebook.</p>
</section>

<section id="dash">
<h2>Explain change</h2>
<p>In a result form, select a date field and a comparison period. Use Break down by key to see how
much each product contributed to the change, even if two products share a name. Select a point
on the chart to filter linked blocks. Clear or undo the selection before exporting a different
view.</p>
</section>

<section id="rc">
<h2>Compare</h2>
<p>Match records by a unique key. Without a key, compare how often each row occurs. If the observed
values are in grams and the reference is in kilograms, use a factor of 0.001. Enter the absolute
tolerance in kilograms. For a relative tolerance of 1%, enter 0.01. Check the direction and
destination units before applying corrections. Confirm deletions separately.</p>
</section>

<section id="pkg">
<h2>Export application</h2>
<p>Choose a start page, menu and language. Review the definitions before export. To include sample
data, use one unfiltered SQLite source with primary keys and at most 200 rows per table. Inspect
the fields and records before sharing the package.</p>
<p>Install sample data in a separate database. Check keys and column types before mapping each
source to a local connection. Enable editing only if needed. Keep the same connection on upgrade
to retain your records. Start Runtime with --runtime followed by the installed application ID.
It uses the language chosen at export.</p>
</section>

<section id="auto">
<h2>Local automation</h2>
<p>Rules run while DBVisual is open. Choose the event, the condition and the action, then select
Test rule. For example, check a workbook when it changes, refresh a measure and export a CSV to
a new path. Existing files are never overwritten.</p>
<p>For a saved record, select the editor that commits the change and the source to read afterwards.
Daily schedules skip a time lost to a clock change and run only once, at the first occurrence,
if a time repeats.</p>
<p>After an interruption, pause the rule and inspect the database and output file. Close the
interrupted run without repeating it and test the rule before enabling it again. A file marked
as reviewed stays excluded after its entry leaves the run history.</p>
</section>

<section id="ap">
<h2>Build application</h2>
<p>Select the fields to share. Review the request and its destination before sending. In the
proposed application, check the grouping key and the denominator of each ratio. Choose which
objects to save. Saving leaves notebooks idle and rules paused.</p>
<p>If a join field has no uniqueness constraint, check the matching rows locally. A sale that
matches two rows can count twice in a sum. If DBVisual finds a repeated key, review the question
and both join fields before sending them to the assistant.</p>
</section>

<section id="definition">
<h2>Definition reference</h2>
<p>Open <span class="hlp-btn">Definition</span> to edit the JSON. Use the names returned by
the query, including aliases. DBVisual validates the definition before saving.</p>
<table>
  <tr><th>Object type</th><th>Setting</th><th>Example</th></tr>
  <tr><td>Sheet</td><td><code>rules</code> validates individual fields</td>
  <td><code>{"email": {"required": true, "fmt": "email"}}</code></td></tr>
  <tr><td>Sheet</td><td><code>formulas</code> defines calculated columns</td>
  <td><code>{"total": "qty * price"}</code></td></tr>
  <tr><td>Sheet</td><td><code>totals</code> shows a sum, average or count</td>
  <td><code>{"total": "sum"}</code></td></tr>
  <tr><td>Sheet</td><td><code>attachment_fields</code> lists text columns used for attachments</td>
  <td><code>["documents"]</code></td></tr>
  <tr><td>Form</td><td><code>fields[].input</code></td>
  <td><code>auto, text, multiline, number, date, time, datetime, checkbox,
  dropdown, attachment</code></td></tr>
  <tr><td>Form</td><td><code>fields[].default</code>, <code>fields[].rule</code></td>
  <td><code>{"min": 0, "max": 100}</code></td></tr>
  <tr><td>Form</td><td><code>fields[].available</code> supplies the options in a dropdown list</td>
  <td><code>{"source": "table", "table": "customers", "value_col": "id",
  "label_col": "name"}</code></td></tr>
  <tr><td>Form</td><td><code>submit_rules</code>, <code>form_rules</code></td>
  <td><code>{"kind": "at_least_one", "fields": ["phone", "email"],
  "message": "Enter a phone or an email."}</code></td></tr>
  <tr><td>Report</td><td><code>params</code> defines the query parameters</td>
  <td><code>[{"name": "city", "label": "City", "required": true}]</code></td></tr>
</table>
<p>Field validation uses <code>required</code>, <code>min</code>, <code>max</code>,
<code>min_len</code>, <code>max_len</code>, <code>allowed_chars</code>,
<code>forbidden_chars</code>, <code>regex</code> and <code>fmt</code> (email, phone, zip,
url, credit_card). For <code>date_not_before</code> and <code>date_not_after</code> use an
ISO date or <code>today</code>. Set the error text with <code>message</code>. Expressions
accept <code>+ - * / // % **</code>, comparisons, <code>and</code>, <code>or</code> and
<code>a if condition else b</code>. Available functions include abs, round, min, max, sum,
len, int, float, sqrt, exp, log, ln, log10, pow, coalesce and is_missing.</p>
<p>Form rules can show, hide, enable and disable controls. Formulas convert decimal strings
such as <code>12</code>, <code>-3</code> and <code>12.5</code> to numbers. Values such as
<code>007</code>, <code>1e3</code>, <code>nan</code> and <code>Infinity</code> stay as
text. Formula arithmetic uses floating point. Use totals or aggregates for exact amounts.</p>
</section>

<section id="settings">
<h2>Settings</h2>
<p>In <strong>Language</strong>, choose English, Italian, French, German, Spanish, Portuguese
or System. System follows the primary desktop or browser language. Regional variants use
the base language. An unsupported language defaults to English. A saved choice applies
immediately to open windows, preserving edits, number and date formats and CSV options.
Help works offline.</p>
<p>In Settings, choose <strong>Compact</strong>, Standard or Large for the grid. The default
uses 13 px text and 28 px rows. Choose System to follow the current theme, or select Light
or Dark.</p>
<h3 id="rest-api">Local REST API</h3>
<p>Select an <strong>application</strong> and choose <strong>Issue or rotate token</strong>.
Copy the application ID and bearer token before closing the dialog. The token grants
access to read and edit the application’s definitions. A new token replaces the old one.
Use <strong>Revoke token</strong> to stop access. See the
<a href="https://github.com/stefanofante/visualdb/blob/master/docs/rest-api.md"
target="_blank" rel="noopener noreferrer">REST
API reference</a> for examples.</p>
<h3>AI and sharing</h3>
<nav>
  <a href="#ai">AI assistant</a> ·
  <a href="#mcp">External clients (MCP)</a> ·
  <a href="#sharing">Shared forms</a>
</nav>
<h3 id="sharing">Shared forms</h3>
<p>In Settings → Shared forms, choose a private address and port, supply a certificate and
private key in PEM format and start the HTTPS service. The desktop and REST API stay on
loopback.</p>
<p>Choose Publish revision for a SQLite record form. Set the recipient, expiry, visible
fields and row condition. Viewers can read records. Editors can update designated fields.
Label designers can change labels. CSV export needs its own permission.</p>
<p>Check the recipient view before confirming. Keep the token private. Revoke one grant to
stop that recipient’s access or stop the service to disconnect everyone.</p>
<h3>Identity / RLS</h3>
<ul>
  <li>Enter your email under <strong>Current identity</strong> and choose
<span class="hlp-btn">Save identity</span>. After a change, reopen any sheet or form that
uses row-level security. Editors opened under the previous identity cannot load or save
records.</li>
</ul>
<h3>General</h3>
<ul>
  <li>Under <strong>Preferred startup mode</strong>, select Desktop or Web and choose
<span class="hlp-btn">Save</span>.</li>
  <li>The <strong>user data folder</strong> contains metadata, attachments, the local
credentials vault, snapshots and the desktop log <code>dbvisual.log</code>. Attachments
and snapshots are unencrypted.</li>
</ul>
</section>

<section id="about">
<h2>About</h2>
<p>Open <strong>About</strong> for the version, author, license and project links.
<strong>Diagnostics</strong> lists installed drivers, versions and folders. Use
<span class="hlp-btn">Copy</span> or <span class="hlp-btn">Save as text</span> to include
these details in a report. Diagnostics omit connection details and passwords.</p>
</section>

<section id="views">
<h2>Saved views</h2>
<p><span class="hlp-btn">Views</span> saves a search and grouping for a sheet or report.
Reports also retain the subtotal field, aggregation and group order. Column filters,
widths and individual sort settings are excluded.</p>
<ul>
  <li>A <strong>private</strong> view appears under the identity that saved it. An empty
identity matches other empty identities.</li>
  <li><strong>Shared</strong> makes the view visible to all identities on this installation.</li>
  <li>Select <strong>Locked</strong> to prevent changes or deletion. Use the padlock to unlock
the view before editing or deleting it.</li>
  <li>Choose <span class="hlp-btn">Save current</span> to store the view and
<span class="hlp-btn">Load</span> to apply it. The trash icon deletes an unlocked view.</li>
</ul>
</section>

<section id="snapshots">
<h2>Save a report as HTML or Excel</h2>
<p>Set the report parameters and choose <strong>Load data</strong>. Use
<span class="hlp-btn">Snapshot HTML</span> or <span class="hlp-btn">Snapshot Excel</span>
to download the report. DBVisual also keeps a copy in <code>snapshots/</code> in the user
data folder. The export follows the search, column filters and sort order. For grouped
reports, the search and grouping settings determine which rows appear.</p>
<ul>
  <li>Open the <strong>HTML</strong> file in a browser to read the report and group subtotals
without connecting to the database.</li>
  <li>The <strong>Excel</strong> workbook (<code>.xlsx</code>) contains the detail rows. Grouped
reports also include group headings and subtotals.</li>
</ul>
<p>DBVisual exports a date or time with a time zone to Excel as ISO text with its offset. It
also writes UUIDs, JSON, arrays, binary data and other unsupported values as text. It
removes invalid control characters and adapts section titles to Excel’s naming rules. A
result column keeps its values even if its name matches a grouping field.</p>
</section>

<section id="webhooks">
<h2>Webhooks</h2>
<p>Choose <span class="hlp-btn">Webhook</span> in a sheet or form to send a JSON notification
by HTTP POST after a record is added, changed or deleted.</p>
<ul>
  <li>Choose <span class="hlp-btn">Add webhook</span> to register a destination. To change or
remove an existing destination, use the icons beside its name. Choose
<span class="hlp-btn">Close</span> to return to the editor.</li>
  <li>Enter a <strong>Name</strong> and <strong>URL (secret)</strong>. Under
<strong>Events</strong>, select creation, update or deletion. Keep the default body or
write a template using <code>{{field}}</code>, <code>{{field:formatted}}</code> or
<code>{{field:bare}}</code>.</li>
  <li>Choose <span class="hlp-btn">Test</span> to send a sample and check the response. Choose
<span class="hlp-btn">Save</span> to store the configuration. The URL must begin with
<code>http://</code> or <code>https://</code>. DBVisual stores it with the other
credentials.</li>
</ul>
<p>Notifications are sent in the background, one at a time and in the order the
changes were saved, after the save has succeeded. Delivery is best effort: a
failed request is logged and not repeated later, and notifications still waiting
when DBVisual is closed abruptly are lost.</p>
</section>

<section id="rls">
<h2>Row-level security (PostgreSQL)</h2>
<p>For a sheet or form with <strong>Row-level security</strong> enabled, enter
an email in <strong>Settings → Identity / Row-Level Security</strong>.
DBVisual requires a value to open the editor. Anyone using this installation can
change the email. DBVisual passes it to PostgreSQL as <code>app.current_user_email</code>
without verifying who entered it.</p>
<p>PostgreSQL enforces the table's policies using the connection role. Use a
role subject to those policies. Superusers and roles with <code>BYPASSRLS</code>
bypass them. A table owner normally does too unless the table has
<code>FORCE ROW LEVEL SECURITY</code> enabled.</p>

<p>Reports and master-detail do not pass the local RLS identity. Their queries run
with the saved database role only. A policy that depends on <code>app.current_user_email</code>
can return no rows or raise an error when that setting is absent. Use an RLS-enabled
sheet or form when the policy needs the declared identity.</p>
</section>

<section id="ai">
<h2>AI assistant (optional, off by default)</h2>
<p>Open AI assistant beside Help or choose Describe a report in New report. Draft your request, choose a database and configure a provider. Test the connection and save to resume the draft. The test can incur a charge.</p>
<p>Choose an API provider (Anthropic, OpenAI, Google, DeepSeek), local Ollama or a compatible endpoint. Check the destination and model. ChatGPT sign-in requires a supported Codex runtime and an eligible account. Codex manages sign-in and limits. DBVisual cannot read your ChatGPT history.</p>
<p>Choose the tables and columns, then review the destination, question, conversation history
and any selected code. Sending saved rows requires separate approval each time. The limit
is 20 rows and 8 KiB per request.</p>
<p>Choose Send once. Cancel request stops the response but cannot recall data already sent.
Use New conversation to change topics.</p>
<p>Review the proposed SQL, formula or Python code. Edit the proposal and check its
destination. Confirm each schema change separately. Saving a notebook or inserting a cell
leaves the code unexecuted.</p>
<h3 id="mcp">External clients (MCP)</h3>
<p>In Settings → AI &amp; MCP, enable stdio for a client that starts its own process or
Streamable HTTP for a client on this computer. Test the connection. The test checks the
protocol without granting access to your database.</p>
<p>Choose Authorize client and select a database, tables, columns and saved objects. Set
permissions, a row limit and an expiry. Enable Send values to client only if the client needs
the contents of the rows. Copy the token into the client’s private configuration.</p>
<p>To read a saved SQLite result, share both the notebook and its source. MCP rejects failed
or outdated results. It reports the total row count and flags partial responses. Review
proposals locally. Check the operation log and revoke a grant to block further requests.</p>
</section>

<section id="security">
<h2>Security and data storage</h2>
<p>The desktop and web interfaces accept connections only from this computer. Use 127.0.0.1
or localhost. The server rejects [::1] in the Host header. Web mode uses port 8080 by
default. Desktop mode picks a free port unless you specify one. If pywebview is missing,
DBVisual prints a warning and starts in web mode.</p>
<ul>
  <li>Choose a role with the permissions needed for the task. DBVisual uses the role saved in
the connection.</li>
  <li>DBVisual keeps passwords, passphrases, API keys and webhook URLs in the operating system’s
keyring or in an encrypted local vault. The Fernet key is stored beside the vault. Anyone
with access to that folder can use the key to decrypt the stored credentials.</li>
  <li><strong>Settings → General</strong> shows the user data folder. It holds
  application definitions, attachments and report snapshots. HTML and Excel
  snapshots can be read by anyone who has the file.</li>
</ul>
</section>

<section id="packaging">
<h2>Desktop packages and Python source</h2>
<p>For Windows and macOS packages, see <a href="#install">Install DBVisual</a>. To run from
Python source, follow the installation and startup steps in the project README.</p>
</section>

<section id="faq">
<h2>Troubleshooting</h2>
<ul>
  <li><strong>Has a database file moved?</strong> Close it in all windows, then use Edit
connection to locate the original file. Open a replacement or restored copy separately to
keep the original definitions and permissions separate.</li>
  <li><strong>The connection test reports a missing driver.</strong> Check which driver your
database needs under <a href="#dbconfig">Database configuration</a> and install it on this
computer.</li>
  <li><strong>Another user changed a row.</strong> Compare the original value, your edit
  and the current database value. Choose which value to keep, then retry the save.</li>
  <li><strong>RLS does not filter rows.</strong> Check the connection role, table policies and
identity in Settings. Reports and master-detail do not pass the local RLS identity. A
policy that needs this value can hide rows or fail. See <a href="#rls">Row-level
security</a>.</li>
  <li><strong>Encrypted SQLite is unavailable.</strong> The standard installer supports
  ordinary SQLite files. See <a href="#dbconfig">Database configuration</a> for SQLCipher.</li>
  <li><strong>Where are my files?</strong> Check the SQLite connection for the database path. A
CSV import creates a table in the selected database. Settings → General shows the separate
folder for definitions, attachments and snapshots.</li>
</ul>
</section>

</div>
"""


_TOOLBAR_STYLE = """
@media (max-width: 560px) {
  .hlp-toolbar.row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-content: center;
    row-gap: 0;
    height: auto;
    min-height: 56px;
    padding: 5px 10px;
  }
  .hlp-toolbar .hlp-title { font-size: 16px; line-height: 1.25; }
  .hlp-toolbar a { font-size: 13px; line-height: 1.35; overflow-wrap: anywhere; }
  .hlp-toolbar .q-btn { grid-column: 2; grid-row: 1 / 3; max-width: 44vw; }
  .hlp-toolbar .q-btn__content { flex-wrap: nowrap; }
  .hlp-toolbar .q-icon { margin-right: 5px; }
}
"""


def _toolbar(on_back: Callable[[], None]) -> None:
    ui.add_css(_TOOLBAR_STYLE)
    with ui.row().classes(
        "hlp-toolbar w-full shrink-0 flex-nowrap items-center justify-between gap-2 bg-primary "
        "px-4 text-white h-14"
    ):
        ui.label(tr("help.dbvisual_help_5a654b")).classes("hlp-title text-xl font-bold")
        ui.link(
            tr("help.online_user_guide_b81fe4"),
            "https://github.com/stefanofante/visualdb/wiki",
            new_tab=True,
        ).classes("text-white underline")
        ui.button(
            tr("help.back_to_app_8a68b2"), icon="arrow_back", on_click=on_back
        ).props("outline no-caps color=white")


def help_dialog() -> ui.dialog:
    """Keep the current editor and its unsaved values mounted beneath the manual."""
    with (
        ui.dialog().props("maximized") as dialog,
        ui.card().classes(
            "w-full h-full flex flex-col flex-nowrap p-0 gap-0 overflow-hidden"
        ),
    ):
        dialog.props["aria-label"] = tr("help.dbvisual_help_5a654b")
        _toolbar(dialog.close)
        frame = ui.element("iframe").classes("w-full grow min-h-0 border-0")
        frame.props["src"] = "/help?embedded=true"
        frame.props["title"] = tr("help.user_guide")
    return dialog


@ui.page("/help")
def help_page(embedded: bool = False) -> None:
    """Render the same guide in the app or at its bookmarked URL."""
    ui.add_css(_STYLE)
    from dbvisual.app.appearance import install

    install()
    ui.query(".nicegui-content").classes("p-0 gap-0")
    if not embedded:
        ui.colors(primary="#2563eb")
        with ui.header().classes("p-0"):
            _toolbar(lambda: ui.navigate.to("/connections"))
    layout = "hlp" if embedded else "hlp standalone"
    manual = ui.html(
        HelpHTML(
            f'<div class="{layout}"><div class="hlp-shell">'
            f'<aside class="hlp-sidebar">{_NAV}</aside>'
            f'<details class="hlp-mobile-index"><summary>Guide topics</summary>{_NAV}</details>'
            f"{_CONTENT}</div></div>"
        )
    ).classes("w-full")
    manual.props[":onVnodeBeforeUpdate"] = _KEEP_READING_POSITION
