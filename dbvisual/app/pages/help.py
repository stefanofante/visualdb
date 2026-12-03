"""In-app manual shared by the Help dialog and the standalone /help page."""

from __future__ import annotations

from dbvisual.i18n import t as tr
from dbvisual.i18n import HelpHTML

from collections.abc import Callable

from nicegui import ui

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
.hlp a:focus-visible, .hlp summary:focus-visible { outline: 2px solid #2563eb;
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
  <a href="#connections">Connections</a>
  <a href="#dbconfig">Database configuration</a>
  <a href="#database">Database (schema)</a>
  <a href="#sheets">Sheets</a>
  <a href="#form-editor">Forms</a>
  <a href="#reports">Reports</a>
  <a href="#analysis">Analyze: charts and statistics</a>
  <a href="#notebooks">Notebooks (Python)</a>
  <a href="#masterdetail">Master-detail</a>
  <a href="#applications">Applications</a>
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
  <a href="#security">Security &amp; data folder</a>
  <a href="#packaging">Packaging</a>
  <a href="#faq">Troubleshooting / FAQ</a>
</nav>
"""

_CONTENT = """
<div class="hlp-main">
<section id="firststeps">
<h1>First steps</h1>
<p><strong>Appearance:</strong> Settings offers Compact (default, 13 px cells and
28 px rows), Standard and Large independently of System (default), Light and Dark.
Changes apply immediately and are saved. System follows changes while the app is open.</p>
<p><strong>Menu help:</strong> hover or focus a navigation entry to read its purpose in
the bottom status bar. Leaving or closing the menu restores the previous message.</p>
<p><strong>Open records:</strong> Connections → Open database selects that database.
Choose View data on a table; no saved sheet is created. Back returns to the same
open database. Keyless tables are read-only. PostgreSQL identity is configured in
Settings → Identity / Row-Level Security.</p>
<p><strong>Understand a chart:</strong> the context lists actual columns, units,
formulas, aggregation, filters, valid contributors and exclusions. Show chart data
opens plotted values; click a point, bar, slice or histogram bin for its source-result
rows. Series settings is a separate command. Database links are shown only when
available; notebook results identify the cell and published result.</p>
<p><strong>CSV:</strong> a primary key is optional. Review the destination types:
SQLite proposes text for decimals it could not read back exactly. DuckDB retains
exact decimals. Fractional seconds and exported scientific notation can be reimported
with the same CSV format. Only the latest file/options can supply the preview or DDL.</p>

<p>Begin with a database file on your computer. Once connected, you can browse
its tables, build an editable sheet or create a report.</p>

<h3 id="run">Open the app</h3>
<p><strong>Windows:</strong> open Start, type <strong>DBVisual</strong> and select
the app. The installer creates the shortcut in the Start menu.
<strong>Mac:</strong> open DBVisual in Applications.</p>
<p>Start in <strong>Connections</strong>. If you see “No saved connections”,
choose one of the two procedures below to create a database or open an existing file.</p>
<p>Use <strong>Menu</strong> at the top left if the side menu is hidden. It highlights
your current section. Choose <strong>Database</strong> to manage tables or import CSV,
<strong>Sheet</strong> to edit records, or <strong>Report</strong> to read them.
To close the menu, click <strong>Close menu</strong> or press <kbd>Esc</kbd> while
the menu has focus.</p>
<p>Open <strong>Help</strong> from the header while you work. In a narrow window,
expand <strong>Guide topics</strong> to jump to a section. <strong>Back to app</strong>
closes Help and returns to your open page with your entries intact.
If you opened <code>/help</code> directly, it takes you to Connections.</p>

<h3 id="create-db">Create a database</h3>
<ol>
  <li>In <strong>Connections</strong>, click <strong>Create database</strong>.
  Choose <strong>SQLite</strong> or <strong>DuckDB</strong>.</li>
  <li>Enter a <strong>File name</strong> such as <em>Practice</em>. Keep the
  suggested folder, enter another folder path or use <strong>Choose folder</strong>
  in the desktop app. DBVisual adds the file extension if you omit it.</li>
  <li>Click <strong>Create</strong>. If a file already has that name, choose a new name.
  Your new connection appears in the list.
  From <strong>Database</strong> you can create a table or import a CSV.</li>
</ol>
<h3 id="sample">Try the sample database</h3>
<ol>
  <li>Open the side menu and choose <strong>Sample database</strong>, its last
  entry.
  The first time, DBVisual copies <code>DBVisual_Demo.sqlite</code> into your data
  folder and saves a connection named <strong>DBVisual Demo</strong>. No internet
  connection is needed.</li>
  <li>Choose an example. <strong>Open analysis</strong> shows its chart;
  <strong>Open notebook</strong> opens its Python notebook;
  <strong>Open data</strong> opens the sheet with its rows.</li>
  <li>The copy is yours: edit it freely. Choosing the entry again opens the
  same copy, with your changes. The examples are also listed under
  <strong>Applications → DBVisual Demo</strong>.</li>
</ol>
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
  <tr><td>Optical filters and calibration</td><td>Percent transmittance from
  incident and transmitted power, <strong>Vary an input</strong> on the incident
  power, a reading with no incident power shown as invalid, and a calibration
  line with uncertainties on both axes. Synthetic data.</td></tr>
  <tr><td>Sales, costs and margins</td><td>Sales revenue by area, production costs
  and gross margin by product. Click a slice or bar to inspect its keyed rows and formula operands.</td></tr>
  <tr><td>Purchases by supplier area</td><td>Separate material spending grouped by supplier area.</td></tr>
  <tr><td>Discount impact — Python notebook</td><td>Change discount, period and sales
  area in the first code cell, then Run all. For 10 units at EUR 50 and unit cost EUR 30,
  a 10% discount requires 14 units (+4); 20% requires 20 (+10); 40% cannot recover the
  margin by increasing volume. Extra units keep the same weighted average price and
  cost. Input sales, result table and chart are published together.</td></tr>
  <tr><td>Tonal component — Python notebook</td><td>A <a href="#notebooks">notebook</a>
  that compares each third-octave band with both neighbours and marks bands at
  least 5 dB above each. A screening aid only: it assigns no penalty. Synthetic
  data.</td></tr>
</table>

<h3 id="sqlite">Open a database file</h3>
<ol>
  <li>Save the database in a folder you can write to, such as a DBVisual folder
  under Documents. Extract the file first if it came in a ZIP archive.</li>
  <li>In <strong>Connections</strong>, choose <strong>New connection</strong>.
  Leave <strong>Database type</strong> on SQLite or choose DuckDB.</li>
  <li>Click <strong>Browse…</strong>. In the desktop app, select the file in the
  system file dialog and click <strong>Open</strong>. In web mode, choose a folder
  under <strong>Folders and files</strong> and click <strong>Open</strong> to enter it.
  Choose the file and click <strong>Open</strong> again. You can also paste its full
  path into <strong>Database file</strong>. The file stays in its folder.</li>
  <li>Keep the suggested <strong>Connection name</strong> or enter a unique name.
  Click <strong>Test</strong>. After “Connection succeeded.”, click <strong>Save</strong>.
  On the connection card, click <strong>Browse schema</strong> to see its tables.</li>
</ol>

<h3 id="csv">Import a CSV file</h3>
<ol>
  <li>Save the CSV anywhere convenient. Use a UTF-8 file with column names in
  the first row. Columns may be separated by commas, semicolons or tabs.</li>
  <li>Choose a destination database. If this is your first import,
  <a href="#create-db">create a database</a> first.</li>
  <li>Choose <strong>Database</strong>, select the
  saved connection and click <strong>Import CSV</strong>.</li>
  <li>Enter a <strong>New table name</strong> and choose your CSV file.</li>
  <li>Under <strong>How the file is written</strong> check the
  <strong>Column delimiter</strong>, the <strong>Decimal separator</strong> and
  the format of <strong>Dates</strong> and <strong>Times</strong>. DBVisual
  proposes the delimiter it finds in the first line; the rest is yours to say.
  A date such as 03/04/2026 is 3 April or 4 March according to what you choose.</li>
  <li>Read the preview: for every column it shows the type it will be stored as
  and the first values, as written and as they will be stored. Under
  <strong>Keep as text</strong> name the columns to store exactly as written.
  Codes such as <code>00123</code> are kept as text without asking.</li>
  <li>Choose the <strong>Primary key</strong>: the column that identifies a row.
  Only columns whose stored values are all present and different are offered.
  With a key the table can be edited in a sheet or a form.</li>
  <li>Click <strong>Review DDL</strong>, then <strong>Execute</strong>. The new
  table appears in the database. The original CSV stays in its folder.</li>
</ol>
<h3>Work with the data</h3>
<p>If you chose a primary key, open <a href="#sheets">Sheet</a> and choose
<strong>New sheet</strong>: choose or name an application, select the connection,
the imported table and its columns, then save and open your sheet to read and
edit the rows.</p>
<p>A table imported with <strong>No key (browse only)</strong> can be read but
not edited, because nothing identifies a single row. To see it, choose
<strong>Report</strong>, then <strong>New report</strong>: enter a name, select
the connection, the table and its columns in <strong>Query builder</strong>,
save the report, open it and click <strong>Load data</strong>.</p>
<h3>Numbers, dates and times</h3>
<p>DBVisual shows and accepts them in one form everywhere, whatever the
regional settings of your computer: <code>1234.50</code>, <code>2026-12-31</code>,
<code>13:30:00</code>. Other conventions are chosen where a file of another
program is read or written: in <strong>Import CSV</strong> and in the export of
a table on the <a href="#database">Database page</a>.</p>
</section>

<section id="install">
<h2>Install DBVisual</h2>
<p><strong>Windows 10 or 11 (64-bit):</strong> run the setup file and accept the
suggested folder. It installs for your Windows user. If Windows shows “Access
denied” for Program Files, run setup again and keep the suggested location.</p>
<p><strong>Mac with Apple Silicon:</strong> open the disk image, drag DBVisual to
Applications and open it from there. Both desktop packages include Python.</p>
</section>

<section id="overview">
<h2>Overview</h2>
<p>Connect once, then use the same database in several sheets, forms and reports.</p>
<ul>
  <li><strong>Connection</strong> - the file or server that holds your data.</li>
  <li><strong>Application</strong> - a logical group of definitions.</li>
  <li><strong>Definition</strong> - one saved form, sheet or report bound to a
  connection.</li>
</ul>
<p>A sheet or form edits one main table. Related columns show lookup values.
A <a href="#masterdetail">master-detail editor</a> can save changes in several
linked tables together.</p>
<p>On a list of sheets, forms, reports or master-detail editors, the trash icon
asks for confirmation and names the saved views and webhooks that are deleted
with the definition. The underlying database tables stay in place.</p>
</section>

<section id="concepts">
<h2>Key concepts</h2>
<ul>
  <li><strong>Main table</strong> holds the records you edit in a sheet or form.</li>
  <li><strong>Related tables</strong>: read-only lookups joined for display.</li>
  <li><strong>Optimistic locking</strong>: if a record changed since you loaded it,
  saving stops. Review the conflicting fields and choose which values to keep.</li>
  <li><strong>Identity</strong>: an email you declare on this computer. It is
  passed to PostgreSQL for row-level security and it decides which private saved
  views are listed. Nobody verifies it: it separates views, it does not
  authenticate a person.</li>
</ul>
</section>

<section id="connections">
<h2>Connections page</h2>
<p>Route <code>/connections</code>. Create and manage the databases dbvisual talks
to.</p>
<h3>Buttons and controls</h3>
<ul>
  <li><a href="#create-db">Create database</a> creates an empty SQLite or DuckDB file
  and saves its connection.</li>
  <li><span class="hlp-btn">New connection</span> - opens the connection dialog
  (see below).</li>
  <li>Set the PostgreSQL identity in <strong>Settings → Identity / Row-Level Security</strong>.
  It is required only for RLS-enabled sheets and forms; Connections has no identity panel.</li>
  <li>Per saved connection card:
    <ul>
      <li><span class="hlp-btn">Browse schema</span> - lists tables, columns
      (type/nullable/PK) and foreign keys.</li>
      <li><span class="hlp-btn">Remove connection</span> (trash icon) - asks for confirmation before removing the connection
      and its stored credentials. Sheets, forms and reports that use the connection
      lose access. The database file stays in place.</li>
    </ul>
  </li>
</ul>
<h3>New connection dialog</h3>
<ul>
  <li><strong>Connection name</strong> - a label for the connection.</li>
  <li><strong>Database type</strong> - PostgreSQL, MySQL/MariaDB, SQL Server, Oracle,
  SQLite, DuckDB, or SQLite encrypted (SQLCipher).</li>
  <li><strong>Host</strong>, <strong>Port</strong> - server address (not used for
  SQLite/DuckDB file databases).</li>
  <li><strong>Database file</strong> - click <strong>Browse…</strong> to select a local file.
  Server connections use <strong>Database name</strong>. On Windows, Database file also
  accepts a UNC path to a share available to your Windows account.</li>
  <li><strong>Username</strong>, <strong>Password</strong> - credentials; the
  password is stored as a secret.</li>
  <li><strong>File passphrase</strong> - only for
  encrypted file databases; also stored as a secret.</li>
  <li><strong>Schemas</strong> - one schema name per line; leave empty for the default schema.
  Selected schemas use schema-qualified table names. Reflection includes read-only views,
  including on DuckDB. Views can be queried but cannot be edited.</li>
  <li><span class="hlp-btn">Test</span> - tries to connect and reports success or
  the error.</li>
  <li><span class="hlp-btn">Save</span> - stores the connection.</li>
  <li><span class="hlp-btn">Cancel</span> - closes without saving.</li>
</ul>
<p>See <a href="#rls">Row-level security</a> for the role and policy settings.</p>
</section>

<section id="dbconfig">
<h2>Database configuration</h2>
<p>In <strong>New connection</strong>, choose the <strong>Database type</strong>.
The fields change with your selection.</p>
<table>
  <tr><th>Database type</th><th>Connection details</th></tr>
  <tr><td>SQLite</td><td>Use <strong>Browse…</strong> to select an existing database file.</td></tr>
  <tr><td>DuckDB</td><td>Use <strong>Browse…</strong> to select the file. Enter a passphrase only if the database is encrypted.</td></tr>
  <tr><td>PostgreSQL</td><td>Host, port (usually 5432), database, username and password.</td></tr>
  <tr><td>MySQL / MariaDB</td><td>Host, port (usually 3306), database, username and password.</td></tr>
  <tr><td>SQL Server</td><td>Host, port (usually 1433), database, username and password.
  Install a compatible ODBC driver on the computer.</td></tr>
  <tr><td>Oracle</td><td>Host, port (usually 1521), service or database, username and password.</td></tr>
  <tr><td>SQLite encrypted (SQLCipher)</td><td>Select the file with <strong>Browse…</strong>
  and enter its passphrase. This requires a build with the optional SQLCipher driver.</td></tr>
</table>
<p>Server connections also have <strong>Driver options</strong>: one
<code>key=value</code> per line, added to the connection URL. SQL Server usually
needs <code>driver=ODBC Driver 18 for SQL Server</code>.</p>
<p>Click <strong>Test</strong> to check the details, then <strong>Save</strong>.
A failed test says whether the driver is missing, the file is not a database of
that type, or the server refused the connection. The pencil icon on a saved
connection edits it; leave a password field empty to keep the stored one. A
saved connection opens an existing file only: if the file was moved, opening
fails instead of creating an empty database in its place.</p>
<p>SQLite connections enforce the foreign keys declared in the database. DuckDB
connections cannot read or write other files or URLs from SQL
(<code>read_csv</code>, <code>COPY</code>, <code>ATTACH</code> and extensions
are disabled); import CSV files from the Database page instead.</p>
</section>

<section id="database">
<h2>Database page (schema / DDL)</h2>
<p>Route <code>/schema</code>. Browse and change the schema of a connection. Every
change composes SQL and shows it for review; nothing runs automatically.</p>
<h3>Top controls</h3>
<ul>
  <li><strong>Open database</strong> names the database shown on the page. If
  your only saved connection is a file database, it is opened automatically.</li>
  <li>To work on another database, choose it under <strong>Open database</strong>:
  the one that was open is closed. <span class="hlp-btn">Close</span> closes the
  open database without opening another, so that its file can be moved, copied
  or replaced.</li>
  <li><span class="hlp-btn">Open another database</span> opens the dialog that
  adds a database file or a server which is not in the list yet. If you have no
  saved connections, follow <strong>Add a connection to open a database</strong>.</li>
  <li><span class="hlp-btn">Create table</span> - opens the create-table dialog.</li>
  <li><span class="hlp-btn">Import CSV</span> - create a table from a CSV file
  (<a href="#csv">step by step</a>). Choose how the file is written: delimiter,
  decimal separator, dates and times. Each column gets the type all its values
  can be read as: whole number, decimal number, date, time, otherwise text. The
  preview shows it before anything is created. Choose the
  <strong>Primary key</strong> among the columns whose stored values are all
  present and distinct. Without a key the table can be browsed, but a sheet
  cannot edit or page its rows.</li>
  <li>Per table, <span class="hlp-btn">Export CSV</span> and
  <span class="hlp-btn">Export for spreadsheet</span> ask for the format of the
  file. Left as proposed, values are written as stored.</li>
  <li><span class="hlp-btn">Relationship diagram</span> - a Mermaid diagram of
  foreign keys.</li>
</ul>
<h3>Per table (expand a table)</h3>
<ul>
  <li>Grid of columns: Column, Type, Nullable, PK.</li>
  <li><span class="hlp-btn">Add column</span> - opens the add-column dialog.</li>
  <li><span class="hlp-btn">Delete column</span> - opens the drop-column dialog
  (destructive).</li>
  <li><span class="hlp-btn">Export CSV</span> - downloads every row exactly as
  stored, for other programs or for importing again.</li>
  <li>Both exports write the whole table, however large, and can be stopped with
  <span class="hlp-btn">Stop</span>. So can a CSV import while it loads; a stopped
  import creates nothing.</li>
  <li><span class="hlp-btn">Export for spreadsheet</span> - the same rows for
  opening in Excel or LibreOffice: text beginning with <code>=</code>,
  <code>+</code>, <code>-</code> or <code>@</code> gets a leading apostrophe so
  it is shown as text instead of being run as a formula.</li>
  <li><span class="hlp-btn">Delete table</span> - drops the table (destructive).</li>
</ul>
<h3>Review and execute dialog</h3>
<p>Shows the exact SQL. Destructive operations show a warning and require ticking
<strong>I confirm I have read the SQL</strong>.</p>
<ul>
  <li><span class="hlp-btn">Execute</span> / <span class="hlp-btn">Execute
  (confirm)</span> - runs the statement in a transaction.</li>
  <li><span class="hlp-btn">Cancel</span> - discards it.</li>
</ul>
<h3>Create table dialog</h3>
<ul>
  <li>Enter the <strong>Table name</strong> and define each column's name and type.
  To identify records for editing, tick <strong>PK</strong> on the primary key
  column. Tick <strong>NOT NULL</strong> on any column that requires a value.</li>
  <li><span class="hlp-btn">Add column</span> - adds a column row.</li>
  <li><span class="hlp-btn">Generate with AI</span> - describe the table and let the
  AI propose the DDL (optional; needs the AI assistant enabled).</li>
  <li><span class="hlp-btn">Review DDL</span> - shows the SQL to confirm.</li>
  <li><span class="hlp-btn">Cancel</span> - closes.</li>
</ul>
<div class="hlp-note">You need a database user with DDL privileges. SQLite cannot
add or drop a foreign key via ALTER.</div>
</section>

<section id="sheets">
<h2>Sheets (editable Excel-like grid)</h2>
<p>Route <code>/sheets</code>. List of saved sheets.</p>
<h3>List page</h3>
<ul>
  <li><span class="hlp-btn">New sheet</span> - opens the create dialog.</li>
  <li>Per sheet: <span class="hlp-btn">Open</span>, rename (pencil), delete
  (trash).</li>
</ul>
<h3>New sheet dialog</h3>
<ul>
  <li><strong>Sheet name</strong>, <strong>Application</strong> (or
  <strong>...or new application</strong>), <strong>Connection</strong>.</li>
  <li><strong>Row-level security</strong> checkbox (PostgreSQL only).</li>
  <li><strong>Main table</strong>, <strong>Columns</strong>, <strong>Related tables
  (read-only)</strong>.</li>
  <li><span class="hlp-btn">Save</span> / <span class="hlp-btn">Cancel</span>.</li>
</ul>
<h3>Sheet editor - top bar</h3>
<ul>
  <li><span class="hlp-btn">Save</span> opens <strong>Review pending changes</strong>.
  Check the rows to be added, changed or deleted. Choose <strong>Save changes</strong>
  to commit them together or <strong>Keep editing</strong> to return to the grid.</li>
  <li><span class="hlp-btn">Analyze</span> - <a href="#analysis">live charts and
  statistics</a> of the sheet's rows, unsaved edits included.</li>
  <li><span class="hlp-btn">Views</span> - save/load/delete
  <a href="#views">saved views</a>.</li>
  <li><span class="hlp-btn">Webhook</span> - configure
  <a href="#webhooks">webhooks</a>.</li>
  <li><span class="hlp-btn">Definition</span> - edit the sheet's settings as JSON:
  validation rules, formulas, totals and attachment columns. See the
  <a href="#definition">definition reference</a>.</li>
  <li><span class="hlp-btn">← Sheets</span>, above the name of the sheet,
  returns to the list. It and the menu ask before discarding pending edits.
  Closing the window does not ask.</li>
</ul>
<h3 id="query-filters">Filters and pages in sheets and forms</h3>
<p>Open <strong>Query settings</strong> to define which fields to filter. Enter
the requested values, choose <strong>Rows per page</strong> and click
<strong>Apply filters</strong>. Use the page arrows to fetch more rows. Sheet search,
totals and exports work on the loaded page. To abandon pending changes, use
<strong>Discard edits</strong> and confirm.</p>
<h3>Grid toolbar</h3>
<ul>
  <li><strong>Search</strong> narrows the rows shown on this page.</li>
  <li><span class="hlp-btn">Add row</span> (plus) starts an empty row.</li>
  <li><span class="hlp-btn">Delete selected</span> (trash) marks rows for deletion
  when you save.</li>
  <li><span class="hlp-btn">Copy (TSV)</span> copies the rows as shown on the loaded page,
  with column filters and sort order applied, as tab-separated values for Excel.
  Unsaved edits are included and the confirmation reports the row count.</li>
  <li><span class="hlp-btn">Paste from Excel (TSV)</span> - opens a dialog to paste
  cells; tick <em>First row is a header</em> if needed, then
  <span class="hlp-btn">Import</span>. Empty cells become NULL. Boolean columns accept
  TRUE, FALSE, 1 and 0; invalid or fractional integer values are refused when saving.</li>
  <li><span class="hlp-btn">Export CSV for spreadsheets</span> - downloads the
  loaded rows as shown (column filters and sort applied). Text that a spreadsheet
  would run as a formula gets a leading apostrophe.</li>
  <li><span class="hlp-btn">Attachments</span> - manage files for the selected row
  (upload/download/delete) when the sheet has an attachment column.</li>
  <li><strong>Group by</strong> - sorts the rows by the chosen columns so equal
  values sit together.</li>
</ul>
<div class="hlp-note">Only main-table columns are editable; related columns are
read-only. If someone else changed a row, the save is refused. Review the original, local and database values. Choose which edits to keep, then click <strong>Apply choices and retry</strong>.</div>
</section>

<section id="form-editor">
<h2>Forms and visual layouts</h2>
<p>Route <code>/forms</code>. One record at a time with navigation.</p>
<p>Choose <strong>New form</strong>, a connection and query fields, and a purpose:
<strong>Record editor</strong> or <strong>Results and dashboard</strong>. Open the
saved form and select <strong>Edit layout</strong>.</p>
<h3>Visual form designer</h3>
<p>Drag an available field onto the page, or click it to add it. Select a block
to edit its label and properties. Drag blocks next to each other; drag their
bottom-right handle to resize. Arrow keys move the selected block; Shift with
Left or Right changes its width. The equivalent Move and Wider/Narrower buttons
work without dragging. Sections group related fields under a title.</p>
<p>Add Filter, Summary, Detail table or Chart blocks. Choose a saved sheet or
report as the data source and an existing saved analysis for formulas and charts.
Each block displays its source, field, aggregation and row scope. Link each
filter to its target blocks; an empty target list applies it to all blocks.
Dates use ISO order. Source parameter binds are optional; ordinary filters
operate on the loaded source snapshot. The source limit defaults to 50,000 rows;
if reached, every affected block visibly reports a partial result.</p>
<p><strong>Show source rows</strong> explains a summary; clicking a chart point
shows its contributing and excluded records. The detail table displays the same
filtered snapshot. <strong>Preview</strong> uses the final renderer with writes
disabled. <strong>Save layout</strong> saves only the definition and checks for
concurrent changes. <strong>Cancel</strong> leaves the previous layout intact.
Narrow windows stack blocks in the author's reading order.</p>
<p>Try <strong>Sample database → Sales, costs and margins → Open form: Sales and
margins</strong>. Select period start, period end and sales area. Revenue,
production cost, gross margin, margin by product and sales detail use the same
sales and the existing revenue and margin formulas. This is a normal saved form
under DBVisual Demo: open Edit layout to adapt it.</p>
<h3>List page</h3>
<ul>
  <li><span class="hlp-btn">New form</span>, then per form
  <span class="hlp-btn">Open</span> and delete.</li>
</ul>
<h3>Form editor toolbar</h3>
<ul>
  <li>Chevrons (&lt; &gt;) - previous / next record. The counter shows
  <em>Record N of M</em> (or <em>(new)</em>).</li>
  <li><span class="hlp-btn">New</span> - start a blank record.</li>
  <li><span class="hlp-btn">Save</span> validates the record and opens a review.
  <span class="hlp-btn">Delete</span> opens the review for deleting the current
  record. Choose <strong>Save changes</strong> to confirm or <strong>Keep editing</strong>
  to return to the form.</li>
  <li><strong>Edit layout</strong> opens the visual designer. Fields on the same
  row can share up to 12 columns and stack vertically in a narrow window.</li>
  <li>Use <a href="#query-filters">filters and page controls</a> to choose the records
  to work with. The record counter shows your position within the loaded page.</li>
  <li><span class="hlp-btn">Webhook</span> - configure webhooks.</li>
  <li><span class="hlp-btn">← Forms</span>, above the name of the form, returns
  to the list. It and the menu ask before discarding an unsaved record.</li>
  <li><span class="hlp-btn">Definition</span> - edit the form's settings as JSON
  (<a href="#definition">definition reference</a>).</li>
</ul>
<p>Date, time and date-time columns are typed in ISO form
(<code>2026-03-01</code>, <code>14:30:00</code>, <code>2026-03-01T14:30:00</code>)
or picked from the calendar and clock icons.</p>
<p>Fields honor defaults, input types, <em>available values</em> (label differs
from stored value), per-field validation, cross-field submit rules and conditional
form rules (show/hide/enable/disable), and attachment fields upload/download files. A new
form starts with one automatic field per column; these settings are added in the
<strong>Definition</strong> editor.</p>
</section>

<section id="reports">
<h2>Reports (read-only)</h2>
<p>Choose <strong>Report</strong> in the side menu to build a read-only view of your data.</p>
<h3>List page</h3>
<ul>
  <li><span class="hlp-btn">New report</span>, then <span class="hlp-btn">Open</span>,
  rename and delete per report.</li>
</ul>
<h3>New report dialog</h3>
<ul>
  <li><strong>Report name</strong>, <strong>Application</strong>,
  <strong>Connection</strong>.</li>
  <li>Source toggle: <strong>Query builder</strong> or <strong>Custom SQL
  (read-only)</strong>.</li>
  <li>For custom SQL: a textarea for one read-only query (<code>SELECT</code>,
  <code>WITH</code> or <code>VALUES</code>; DuckDB also supports <code>PIVOT</code>,
  <code>SUMMARIZE</code> and <code>DESCRIBE</code>),
  <span class="hlp-btn">Generate with AI</span> and
  <span class="hlp-btn">AI settings</span>.</li>
  <li>For the builder: <strong>Main table</strong>, <strong>Columns</strong>,
  <strong>Related tables</strong>.</li>
  <li><span class="hlp-btn">Save</span> / <span class="hlp-btn">Cancel</span>.</li>
</ul>
<p>Custom SQL uses <code>:name</code> for declared parameters in the report's
<code>params</code> list. Only declared parameters outside quoted text are bound.
Colons in JSON literals, PostgreSQL array slices and casts are preserved without
manual escaping. A trailing semicolon followed by a comment is accepted.</p>
<h3>Report viewer</h3>
<ul>
  <li><strong>Parameter</strong> inputs (if the report declares any).</li>
  <li><strong>Search</strong> - full-text filter over the loaded rows.</li>
  <li><strong>Grouping and subtotals</strong> panel: <strong>Group by (levels)</strong>,
  <strong>Subtotal field</strong>, <strong>Aggregate</strong> (sum/avg/count/min/max),
  <strong>Sort groups by</strong> (Caption or Subtotal), <strong>Descending</strong>,
  then <span class="hlp-btn">Apply grouping</span> or <span class="hlp-btn">Clear</span>.</li>
  <li><span class="hlp-btn">Load data</span> - runs the report. It loads at most
  the number of rows chosen under <strong>Row limit</strong> (50,000 unless you change
  it). When the query has more rows, a message says so: totals, charts and exports
  then cover only the rows shown, so narrow the report with parameters or raise the
  limit. <span class="hlp-btn">Cancel loading</span> stops a long query.</li>
  <li><span class="hlp-btn">Views</span> - <a href="#views">saved views</a>.</li>
  <li><span class="hlp-btn">Snapshot HTML</span> / <span class="hlp-btn">Snapshot
  Excel</span> - export a <a href="#snapshots">point-in-time snapshot</a>.</li>
  <li><span class="hlp-btn">← Reports</span>, above the name of the report -
  returns to the report list.</li>
  <li><span class="hlp-btn">Export CSV</span> - a spreadsheet-safe CSV of the rows
  shown. Like the snapshots, it follows the search box and, in the plain grid,
  the column filters and sort order you set.</li>
  <li><span class="hlp-btn">Definition</span> - edit the query and its parameters
  as JSON (<a href="#definition">definition reference</a>).</li>
  <li><span class="hlp-btn">Analyze</span> - <a href="#analysis">live charts and
  statistics</a> of the rows loaded. They follow parameters, search, column
  filters and selection without a Generate step.</li>
</ul>
</section>

<section id="analysis">
<h2>Analyze: live charts and statistics</h2>
<p><span class="hlp-btn">Analyze</span> on a sheet or a report opens the analysis
of the rows you are looking at. There is nothing to generate or reload: the
chart, the statistics and the calculated columns follow the data.</p>
<h3>Where it opens</h3>
<ul>
  <li>Beside the grid on a wide window. On a narrow one it takes the page and
  <span class="hlp-btn">Back to data</span> returns to the grid.</li>
  <li><span class="hlp-btn">Open in another window</span> shows the same analysis
  in a second window (a browser tab in web mode), for example on another monitor.
  Both show the same result.</li>
  <li>Opening, closing or moving the analysis never changes the editor: unsaved
  edits, filters and selection stay as they are.</li>
</ul>
<h3>Which rows are analysed</h3>
<ul>
  <li>The line under the name always says it, for example
  <em>All filtered rows · 1,204 rows</em>. <strong>Rows analysed</strong> chooses
  between <strong>All filtered rows</strong>, <strong>Current page</strong> and
  <strong>Selected rows</strong>.</li>
  <li>Parameters, the search box and the column filters and sort order of the
  grid apply to the analysis as they apply to the grid.</li>
  <li>On a sheet, an edit you have not saved is included at once and the
  analysis is marked <strong>Preview</strong>. Save or discard and the mark goes
  away. A preview is never written to the database and triggers no webhook.</li>
  <li>When the query has more rows than the row limit, the analysis says that it
  covers only the rows read.</li>
</ul>
<h3>Changes made elsewhere</h3>
<ul>
  <li>A save made in DBVisual updates every open analysis at once.</li>
  <li>Changes made by another program are found by rereading the data every
  <strong>Reread every (s)</strong> seconds (10 unless you change it; 0 switches
  it off). The time of the last reread is shown.</li>
  <li><strong>Stale</strong> means the last reread failed; the previous result
  stays on screen with the reason and the reread is tried again.</li>
  <li>Closing the sheet or report ends the link: a separate window then says
  <em>The live link ended</em>. Reopen the editor and choose the saved analysis.</li>
</ul>
<h3>Charts</h3>
<ul>
  <li><strong>Chart type</strong>: columns, horizontal bars, line / time series,
  XY scatter, histogram, pie. <strong>X axis / category</strong>,
  <strong>Split into series by</strong> and one or more series, each with its
  <strong>Value</strong> and how it is <strong>summarised</strong> (as is, sum,
  mean, median, minimum, maximum, count).</li>
  <li><span class="hlp-btn">Chart elements</span> shows or hides the title,
  legend, gridlines, data labels, trend lines and error bars, and sets axis
  titles, units and logarithmic scales.</li>
  <li>The settings of a series (the gear beside it) hold its legend name, its
  <strong>trend</strong> (linear, logarithmic, exponential, power, polynomial,
  moving average, with equation and R²), its <strong>uncertainty</strong> and its
  <strong>data labels</strong>.</li>
  <li>The uncertainty of a series always states what it means: a fixed amount, a
  percentage, a column of the data, lower and upper endpoints, the sample
  standard deviation, the standard error or a confidence interval of the mean.
  Standard deviation, standard error and confidence interval need repeated
  measurements per point; with a single one no bar is drawn and a note says why.</li>
  <li>Data labels can be shown for all points, the last point, the highest and
  lowest, or points you choose. A chosen label stays on its record when rows are
  sorted or filtered.</li>
</ul>
<h3>Statistics</h3>
<p>Count, valid, missing and invalid values, sum, minimum, maximum, mean, median,
sample standard deviation and the percentiles you list, for the fields you choose
(all numeric fields when none is chosen), optionally per group. Empty cells are
counted as missing and never as zero.</p>
<h3>Formulas</h3>
<ul>
  <li><span class="hlp-btn">Add calculated column</span> defines a column from an
  expression over the fields of a row, with a name and an optional unit. The
  dialog lists the fields and functions and shows the result on the first rows
  as you type.</li>
  <li>A calculated column can be charted, summarised and exported. It is saved
  with the analysis and never written to your database.</li>
  <li>An empty input gives an empty result. A division by zero or a value
  outside a function's domain marks that row as invalid, with the reason.</li>
  <li><strong>Vary an input</strong> recomputes one calculated column while a
  single input runs between two values. It shows how the result depends on that
  input; it is not a statistical interval.</li>
</ul>
<h3>Save and export</h3>
<ul>
  <li><span class="hlp-btn">Save analysis</span> stores the settings with the
  sheet or report: no rows are stored. The search text, the column filters and
  the sort order are saved too, and the selected rows when rows have a key.</li>
  <li>The arrow beside <span class="hlp-btn">Analyze</span> lists the saved
  analyses, starts a <strong>New analysis</strong> and deletes one. Choosing a
  saved analysis there shows the search, filters and sort it was saved with.
  The plain <span class="hlp-btn">Analyze</span> button leaves your filters as
  they are.</li>
  <li><span class="hlp-btn">Export rows</span> first states what will be
  exported - scope, number of rows and whether unsaved edits are included - then
  offers <strong>Rows (CSV)</strong>, <strong>Copy rows (TSV)</strong>,
  <strong>Snapshot (HTML)</strong> and <strong>Snapshot (Excel)</strong>. The
  table holds the rows analysed, in the order shown, with the calculated columns.</li>
  <li>The HTML and Excel snapshots also record the scope, search, column filters,
  sort order, the formula of each calculated column and the statistics. A file
  holds one result: a filter, an edit or a reread made while it is written does
  not change it.</li>
  <li><span class="hlp-btn">Chart data (CSV)</span> downloads the points drawn;
  <span class="hlp-btn">Image (PNG)</span> and <span class="hlp-btn">Image
  (SVG)</span> download the chart as shown.</li>
  <li>Amounts keep every digit. Text that a spreadsheet would run as a formula
  is written as plain text.</li>
</ul>
</section>

<section id="notebooks">
<h2>Notebooks (Python)</h2>
<p>Route <code>/notebooks</code>. A notebook is a list of Python and Markdown
cells that reads the rows of a sheet or report, calculates with them and shows
text, tables and charts under each cell. It runs on this computer, in a separate
process started by DBVisual: no cloud service, no Python to install.</p>
<h3>List</h3>
<ul>
  <li><span class="hlp-btn">New notebook</span>, <span class="hlp-btn">Import
  notebook</span> (a Jupyter <code>.ipynb</code> file, format 4), and per notebook
  <span class="hlp-btn">Open</span>, rename, export as <code>.ipynb</code>, delete.</li>
  <li>Opening or importing a notebook never runs its cells. Outputs of an
  imported notebook other than text, images and tables are not kept.</li>
  <li><span class="hlp-btn">Open in notebook</span> on an
  <a href="#analysis">analysis</a> opens a notebook, in another window, on the
  rows of that analysis: the same filters, scope and unsaved edits.</li>
</ul>
<h3>Cells</h3>
<ul>
  <li><span class="hlp-btn">Run cell</span> or <strong>Shift+Enter</strong> runs
  the cell; <span class="hlp-btn">Run all</span> runs them in order and stops at
  the first error. The number in brackets is the order in which a cell ran;
  <code>[*]</code> marks the running one.</li>
  <li>Variables stay available to later cells until
  <span class="hlp-btn">Restart kernel</span>, which starts a clean process.
  <span class="hlp-btn">Interrupt</span> stops the running cell and keeps the
  variables. If a cell does not react to Interrupt, restart the kernel.</li>
  <li>The value of the last line of a cell is shown under it. Errors are shown
  with the line of the cell that failed and stay visible.</li>
  <li>Each cell can be moved up or down, deleted, or switched between
  <strong>Python</strong> and <strong>Markdown</strong>. On a Markdown cell,
  Shift+Enter shows the formatted text and <span class="hlp-btn">Edit text</span>
  returns to the editor.</li>
  <li><span class="hlp-btn">Save</span> (Ctrl+S in a cell) stores cells and
  outputs. <span class="hlp-btn">Clear outputs</span> removes the outputs.</li>
  <li>The status beside the name shows the kernel: not started, starting, idle,
  busy or stopped. Closing the notebook ends the kernel.</li>
</ul>
<h3>Reading data: <code>dbv</code></h3>
<p>Every notebook has an object named <code>dbv</code>. The line
<em>Input (dbv.read)</em> above the cells says what it reads.</p>
<table>
  <tr><th>Call</th><th>Result</th></tr>
  <tr><td><code>dbv.fields()</code></td><td>The fields of the input: name, type,
  unit, whether part of the key, whether calculated.</td></tr>
  <tr><td><code>dbv.read(scope=None)</code></td><td>The rows as a table.
  <code>scope</code> is <code>"all"</code>, <code>"page"</code> or
  <code>"selected"</code>; without it the scope of the analysis is used.</td></tr>
  <tr><td><code>dbv.publish(name, rows, x=None, y=None, kind="line")</code></td>
  <td>Shows a table under the cell, with a chart when <code>x</code> and
  <code>y</code> are given. <code>kind</code>: line, column, bar, scatter, pie,
  histogram.</td></tr>
  <tr><td><code>dbv.apply(rows, table=..., key=[...])</code></td><td>Proposes to
  write rows to a table. Nothing is written until you confirm.</td></tr>
</table>
<p>A table keeps the types of the database: exact decimals
(<code>Decimal</code>), dates and times, and <code>None</code> for an empty
cell. Example:</p>
<pre><code>t = dbv.read()               # Table: 6 rows × 4 fields (id, name, hired, salary)
t.fields                     # ['id', 'name', 'hired', 'salary']
t.rows[0]                    # {'id': 1, 'name': 'Ann', 'hired': datetime.date(2024, 1, 2),
                             #  'salary': Decimal('1000.50')}
t["salary"]                  # the column as a list
sum(v for v in t["salary"] if v is not None)   # exact: Decimal('11251.60')
recent = t.where(lambda r: r["hired"] and r["hired"].year >= 2024)
t.keys, t.units, t.scope, t.preview            # row keys, units, scope, unsaved edits?
dbv.publish("Pay", t, x="name", y="salary", kind="column")</code></pre>
<ul>
  <li>Decimal arithmetic keeps 76 significant digits, so sums of large amounts
  stay exact.</li>
  <li>A cell that read the input is marked <strong>Stale</strong> when the input
  changes afterwards: run it again. <strong>Rerun when data changes</strong>, in
  the options of a cell, makes that cell run again by itself, once you have run
  it yourself in the current kernel.</li>
  <li>The packaged application offers the Python standard library. Started from
  source, a notebook can import what is installed in that environment; a pandas
  table (<code>t.to_pandas()</code>) or a matplotlib figure is then shown too.</li>
</ul>
<h3>Writing data</h3>
<ul>
  <li><code>dbv.apply</code> opens <strong>Review write</strong> above the
  cells: the table, the key, and every value to add or change beside the stored
  one.</li>
  <li><span class="hlp-btn">Write to database</span> saves all rows together.
  If one of them was changed meanwhile, or the database refuses a value, nothing
  is written. <span class="hlp-btn">Discard</span> drops the proposal.</li>
  <li>The key must be the primary key of the table.</li>
</ul>
<h3>Trust</h3>
<p>The code of a notebook is your own program and can do what you can do on
this computer. Run notebooks from sources you trust. The notebook process gets
no password or access token from DBVisual: it receives rows through
<code>dbv</code> only.</p>
</section>

<section id="masterdetail">
<h2>Master-detail</h2>
<p>Route <code>/master-detail</code>. A master form plus linked detail grids, saved
atomically.</p>
<h3>List and create</h3>
<ul>
  <li><span class="hlp-btn">New</span> - dialog with <strong>Name</strong>,
  <strong>Application</strong>, <strong>Connection</strong>, <strong>Master
  table</strong> and one or more <strong>Detail table</strong>s.</li>
  <li>Per item: <span class="hlp-btn">Open</span>, delete.</li>
</ul>
<h3>Editor toolbar</h3>
<ul>
  <li>Choosing another master record, starting a new one or leaving the editor
  asks for confirmation when the master or a detail grid has unsaved changes.</li>
  <li>Each detail table needs exactly one foreign key to the single-column primary
  key of the master table. Navigation loads 200 master records per page and
  fetches the neighbouring page when needed.</li>
  <li>Chevrons - previous / next master record.</li>
  <li><span class="hlp-btn">New master</span> - blank master.</li>
  <li><span class="hlp-btn">Save all</span> - commits master and all details in one
  transaction; a new master PK propagates to new detail rows.</li>
  <li><span class="hlp-btn">← Master-Detail</span>, above the name - returns to
  the list.</li>
</ul>
</section>

<section id="applications">
<h2>Applications</h2>
<p>An application groups related sheets, forms, reports and master-detail
definitions, and it is what a REST token gives access to. To create one, choose
<strong>New sheet</strong>, <strong>New form</strong> or <strong>New report</strong>,
enter its name under <strong>...or new application</strong> and save the
definition. With no application chosen, the definition goes into
<strong>Default</strong>.</p>
<p>The Applications page lists every application with its definitions. Per
definition: <span class="hlp-btn">Open</span>, edit as JSON (braces icon), rename
and delete. Per application: rename and delete. Deleting an application deletes
its definitions, their saved views and webhooks, and its REST token, after a
confirmation. Your database tables are never touched.</p>
</section>

<section id="definition">
<h2>Definition reference</h2>
<p>The <span class="hlp-btn">Definition</span> editor shows a definition as JSON and
checks it before saving. The builders write the query; these settings are added
by hand. Field names are the query's output names (the column name, or its alias).</p>
<table>
  <tr><th>Kind</th><th>Setting</th><th>Example</th></tr>
  <tr><td>Sheet</td><td><code>rules</code>: validation per field</td>
  <td><code>{"email": {"required": true, "fmt": "email"}}</code></td></tr>
  <tr><td>Sheet</td><td><code>formulas</code>: computed columns</td>
  <td><code>{"total": "qty * price"}</code></td></tr>
  <tr><td>Sheet</td><td><code>totals</code>: sum, avg or count row</td>
  <td><code>{"total": "sum"}</code></td></tr>
  <tr><td>Sheet</td><td><code>attachment_fields</code>: text columns holding files</td>
  <td><code>["documents"]</code></td></tr>
  <tr><td>Form</td><td><code>fields[].input</code></td>
  <td><code>auto, text, multiline, number, date, time, datetime, checkbox,
  dropdown, attachment</code></td></tr>
  <tr><td>Form</td><td><code>fields[].default</code>, <code>fields[].rule</code></td>
  <td><code>{"min": 0, "max": 100}</code></td></tr>
  <tr><td>Form</td><td><code>fields[].available</code>: dropdown values</td>
  <td><code>{"source": "table", "table": "customers", "value_col": "id",
  "label_col": "name"}</code></td></tr>
  <tr><td>Form</td><td><code>submit_rules</code>, <code>form_rules</code></td>
  <td><code>{"kind": "at_least_one", "fields": ["phone", "email"],
  "message": "Enter a phone or an email."}</code></td></tr>
  <tr><td>Report</td><td><code>params</code>: prompts bound in the query</td>
  <td><code>[{"name": "city", "label": "City", "required": true}]</code></td></tr>
</table>
<p>Rule keys: <code>required</code>, <code>min</code>, <code>max</code>,
<code>min_len</code>, <code>max_len</code>, <code>allowed_chars</code>,
<code>forbidden_chars</code>, <code>regex</code>, <code>fmt</code> (email, phone, zip,
url, credit_card), <code>date_not_before</code>, <code>date_not_after</code> (an ISO
date or <code>today</code>) and <code>message</code>. Formulas use column names with
<code>+ - * / // % **</code>, comparisons, <code>and</code>/<code>or</code>,
<code>a if condition else b</code> and the functions abs, round, min, max, sum,
len, int, float, sqrt, exp, log, ln, log10, pow, coalesce and is_missing.</p>
<p>Form-rule actions are show, hide, enable and disable. Formula input strings become
numbers only in canonical decimal form, such as <code>12</code>, <code>-3</code> or
<code>12.5</code>. Codes such as <code>007</code>, exponent text such as <code>1e3</code>,
<code>nan</code> and <code>Infinity</code> remain text. Decimal inputs and formula arithmetic
remain floating-point; exact financial totals use the totals and aggregate functions.</p>
</section>

<section id="settings">
<p><strong>Language</strong> offers System, English, Italiano, Français, Deutsch,
Español and Português. System shows the detected language. Desktop uses the
primary operating-system UI language; web mode uses the browser's primary
language. Regional variants use the base language. Unsupported or undetectable
primary languages use English immediately, even when a secondary preference is
supported. A saved explicit choice takes precedence. Changes apply immediately
to open windows without discarding edits or executing notebook cells. Help is
available offline. Numbers, ISO dates, times and CSV options do not change.</p>
<h2>Settings</h2>
<h3 id="rest-api">Local REST API</h3>
<p>Choose an <strong>Application</strong> and click <strong>Issue or rotate token</strong>.
Copy the application ID and bearer token before closing the dialog. The token lets
a client read and change that application's definitions. Issuing another token replaces
the old one. <strong>Revoke token</strong> disables access for that application.
For endpoints and examples, see the
<a href="https://github.com/stefanofante/visualdb/blob/master/docs/rest-api.md"
target="_blank" rel="noopener noreferrer">REST API reference</a>.</p>
<h3>AI</h3>
<ul>
  <li><strong>Enable AI</strong> (off by default), <strong>Provider</strong>,
  <strong>Model</strong>, <strong>New API key</strong> (stored only as a secret;
  shown as <em>set / not set</em>, never the value).</li>
  <li><span class="hlp-btn">Save AI</span>, <span class="hlp-btn">Test</span>,
  <span class="hlp-btn">Delete key</span>.</li>
</ul>
<h3>Identity / RLS</h3>
<ul>
  <li><strong>Current identity (email)</strong> and
  <span class="hlp-btn">Save identity</span>. RLS-enabled forms and sheets require an
  identity. After changing it, reopen any RLS sheet or form that was already open:
  it refuses to load or save under the previous identity.</li>
</ul>
<h3>General</h3>
<ul>
  <li><strong>Preferred startup mode</strong> (Desktop / Web) and
  <span class="hlp-btn">Save</span>.</li>
  <li>The <strong>user data folder</strong> is shown read-only (where the metadata
  store, attachments, secrets vault, snapshots and the desktop app's log file
  <code>dbvisual.log</code> live). Attachments and snapshots are ordinary,
  unencrypted files.</li>
</ul>
</section>

<section id="about">
<h2>About</h2>
<p>Open <strong>About</strong> in the side menu to check the version you are
running. The page also lists the author, credits, license and project links.
<strong>Diagnostics</strong> lists the versions, database drivers, ODBC drivers
and folders of this installation; use <span class="hlp-btn">Copy</span> or
<span class="hlp-btn">Save as text</span> when reporting a problem. It contains
no connection details or passwords.</p>
</section>

<section id="views">
<h2>Saved views</h2>
<p><span class="hlp-btn">Views</span> saves the search text and grouping for a sheet
or report. A report view also saves the subtotal field, aggregation and group sort
order. Individual column filters, widths and sort order are outside the saved view.</p>
<ul>
  <li><strong>Private</strong> lists the view under the current identity. A view
  saved with an empty identity is visible when the identity is empty.</li>
  <li><strong>Shared</strong> makes the view visible to all identities on this installation.</li>
  <li><strong>Locked</strong> protects the saved view from changes and deletion.
  Use the padlock icon to lock or unlock it; the trash icon is disabled while a
  view is locked.</li>
  <li><span class="hlp-btn">Save current</span> stores the current configuration;
  <span class="hlp-btn">Load</span> applies a view; the trash icon deletes it.</li>
</ul>
</section>

<p>Sheet, form and master-detail page reads and saves run in worker threads.
Inputs and buttons are disabled and grids are inert during database work; other windows
can keep responding. Database-generated columns are read-only, and dotted column names
are treated as literal names.</p>

<section id="snapshots">
<h2>Snapshots (point-in-time)</h2>
<p>Excel writes a timezone-aware date or time as ISO text with its offset. UUIDs,
JSON, arrays, binary values and other unsupported values become text. Illegal control
characters are removed from text, and section titles are made valid worksheet names.
Grouped exports retain result columns even when their names match grouping metadata.</p>
<p>Click <strong>Load data</strong> to run the report with its parameters.
<span class="hlp-btn">Snapshot HTML</span> and <span class="hlp-btn">Snapshot Excel</span>
save a copy in the <code>snapshots/</code> folder in the user data directory and
start a download.
The files contain the rows the grid is showing. In the plain grid that means
after the search text and after the column filters and sort order you set; the
notification states how many rows were written. With grouping active the search
text and the grouping settings define the content. Snapshots are ordinary files:
anyone who has one can read it.</p>
<ul>
  <li><strong>HTML</strong> - a single self-contained file (no database needed),
  including group subtotals.</li>
  <li><strong>Excel</strong> - an <code>.xlsx</code> with detail rows and, when
  grouping is active, group header and subtotal rows.</li>
</ul>
</section>

<section id="webhooks">
<h2>Webhooks</h2>
<p>From a sheet or form, the <span class="hlp-btn">Webhook</span> button configures
non-blocking HTTP POST (JSON) calls on create/update/delete.</p>
<ul>
  <li><span class="hlp-btn">Add webhook</span>, then per webhook edit/delete;
  <span class="hlp-btn">Close</span>.</li>
  <li>Editor: <strong>Name</strong>, <strong>URL (secret)</strong>,
  <strong>Events</strong> (created/updated/deleted), body mode (default/custom) and
  a template with placeholders <code>{{field}}</code>,
  <code>{{field:formatted}}</code>, <code>{{field:bare}}</code>.</li>
  <li><span class="hlp-btn">Test</span> sends a sample and reports whether the
  endpoint accepted it; <span class="hlp-btn">Save</span> stores it; the URL must
  start with <code>http://</code> or <code>https://</code> and is kept as a secret.</li>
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
</section>

<p>Reports and master-detail do not pass the local RLS identity. Their queries run
with the saved database role only. A policy that depends on <code>app.current_user_email</code>
can return no rows or raise an error when that setting is absent. Use an RLS-enabled
sheet or form when the policy needs the declared identity.</p>

<section id="ai">
<h2>AI assistant (optional, off by default)</h2>
<p>The suggested Anthropic model is <code>claude-sonnet-5-5</code> and the Google
model is <code>gemini-flash-latest</code>. Models can be changed in Settings.</p>
<p>In <strong>New report</strong>, choose <strong>Custom SQL (read-only)</strong>,
select a connection and use <strong>Generate with AI</strong> to draft a query.
Review the SQL before saving the report. In <strong>Database → Create table</strong>,
the same button drafts SQL that can change the database schema. Read the SQL and
confirm in the review dialog to execute it.</p>
<div class="hlp-note">When using the AI, your request and part of the database
structure are sent to the chosen cloud provider: for a report query, all table and
column names; for Create table, the table names and their primary-key columns.
Row data is never sent. Only a single SELECT (reports) or a single CREATE TABLE
(Database) is accepted back. Per-token cost is on you.</div>
</section>

<section id="security">
<h2>Security &amp; data folder</h2>
<p>Both startup modes bind only to loopback addresses. Desktop chooses a free port
unless one is specified; web mode defaults to 8080. Without pywebview, desktop
startup prints a warning to stderr and starts web mode. The local HTTP server validates
Host headers. Use 127.0.0.1 or localhost: the installed middleware rejects IPv6 loopback
headers even though [::1] is configured.</p>
<ul>
  <li>DBVisual uses the database permissions of its saved connection.
  Choose a database role with the privileges needed for the work.</li>
  <li>DBVisual stores passwords, passphrases, API keys and webhook URLs in the
  OS keyring or in an encrypted local vault. The Fernet key is stored beside the vault;
  this protects against casual inspection, not someone with access to that folder.</li>
  <li><strong>Settings → General</strong> shows the user data folder. It holds
  application definitions, attachments and report snapshots. HTML and Excel
  snapshots can be read by anyone who has the file.</li>
</ul>
</section>

<section id="packaging">
<h2>Packaging (standalone executable)</h2>
<p>For the Windows installer and macOS disk image, see <a href="#install">Install
DBVisual</a>. If you are running from the Python source distribution, follow the
installation and launch instructions in the repository README.</p>
</section>

<section id="faq">
<h2>Troubleshooting / FAQ</h2>
<ul>
  <li><strong>Where is Browse… if my dialog says “Database / file path”?</strong>
  In the v1.2.1.0 desktop release, open <strong>New connection</strong>,
  enter a <strong>Name</strong>, choose SQLite or DuckDB under <strong>Dialect</strong>
  and paste the existing file's full path into <strong>Database / file path</strong>.
  Click <strong>Test</strong>, then <strong>Save</strong>. The <strong>About</strong>
  page shows your version.</li>
  <li><strong>Test connection fails with a missing driver</strong> - install the
  driver required for your database (see <a href="#dbconfig">Database configuration</a>).</li>
  <li><strong>Another user changed a row.</strong> Compare the original value, your edit
  and the current database value. Choose which value to keep, then retry the save.</li>
  <li><strong>RLS does not filter rows.</strong> Check the database role, the table's
  policies and the identity set in Settings. Reports and master-detail do not pass the
  local RLS identity; policies depending on that setting may hide rows or fail.
  See <a href="#rls">Row-level security</a>.</li>
  <li><strong>Encrypted SQLite is unavailable.</strong> The standard installer supports
  ordinary SQLite files. See <a href="#dbconfig">Database configuration</a> for SQLCipher.</li>
  <li><strong>Where are my files?</strong> Your SQLite database stays at the path in
  its connection. CSV imports create a table in the selected database. Settings shows
  the separate folder for DBVisual settings, attachments and snapshots.</li>
</ul>
</section>

</div>
"""


def _toolbar(on_back: Callable[[], None]) -> None:
    with ui.row().classes(
        "w-full shrink-0 flex-nowrap items-center justify-between gap-2 bg-primary "
        "px-4 text-white h-14"
    ):
        ui.label(tr("help.dbvisual_help_5a654b")).classes("text-xl font-bold")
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
        ui.dialog().props('maximized aria-label="DBVisual Help"') as dialog,
        ui.card().classes(
            "w-full h-full flex flex-col flex-nowrap p-0 gap-0 overflow-hidden"
        ),
    ):
        _toolbar(dialog.close)
        ui.element("iframe").props(
            'src="/help?embedded=true" title="User guide"'
        ).classes("w-full grow min-h-0 border-0")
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
    ui.html(
        HelpHTML(
            f'<div class="{layout}"><div class="hlp-shell">'
            f'<aside class="hlp-sidebar">{_NAV}</aside>'
            f'<details class="hlp-mobile-index"><summary>Guide topics</summary>{_NAV}</details>'
            f"{_CONTENT}</div></div>"
        )
    ).classes("w-full")
