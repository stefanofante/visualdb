# Desktop packages

The desktop build produces an installer for Windows x64 and a disk image
containing a native application for macOS on Apple Silicon. Both include
Python, NiceGUI, SQLite, DuckDB and the Python drivers in the all-drivers extra.
SQL Server connections require a compatible system ODBC driver. SQLCipher is
optional and is not bundled by the standard builds.

## Building a candidate

Push the commit to the `release` branch to build both installers. To rebuild the
current release branch manually, select **Actions → Desktop candidates → Run workflow**
and choose `release`. Development pushes to `master` run source tests for code,
packaging and workflow changes. The Windows and Mac packaging runners execute
the source suite, build a native application and start the frozen binary in
loopback web mode to check its UI routes. Download the two workflow artifacts
for the commit under test and extract the GitHub ZIP wrappers.

| Target | Artifact | Installation |
| --- | --- | --- |
| Windows 10/11 x64 | `DBVisual-<version>-Windows-x64-Setup.exe` | Double-click the installer. It installs for the current user and creates a Start menu entry. The installer includes Microsoft's offline WebView2 runtime and runs it if needed. |
| macOS Apple Silicon | `DBVisual-<version>-macOS-arm64.dmg` | Open the image, drag DBVisual into Applications and open it from there. |

`<version>` is the release tag without the leading `v`, including `-rc.N`
for a release candidate. Releases through 1.2.2.0 use unversioned filenames.

Candidates use no publisher signing identity or Apple notarization. Windows
SmartScreen or macOS Gatekeeper may require a manual decision on a downloaded
candidate. Ordinary build commits only produce candidates. A versioned release commit publishes the tested installers.

For a local build, use 64-bit Python 3.12 on the target platform. On macOS
install the ODBC driver manager with `brew install unixodbc` and verify that
the interpreter reports arm64. Windows needs Inno Setup 6.
From a virtual environment in the repository root run:

```text
python -m pip install ".[dev,all-drivers,packaging]"
python -m pytest
python scripts/build_desktop.py
python scripts/smoke_desktop.py
```

On Windows run `packaging/build-windows.ps1` in PowerShell. It downloads the
x64 standalone WebView2 installer and checks its Microsoft signature. Internet
access is needed on the build machine. On the Mac the disk-image step in the
workflow uses `ditto` and `hdiutil` on the generated app. Both installers are
written under `dist/`.

## What each kind of test covers

| Evidence | Where it runs | What it proves |
| --- | --- | --- |
| `pytest` | Source tests and both packaging runners | Services, database behaviour on SQLite and DuckDB, and every page with NiceGUI's simulated user (no browser). Tests against PostgreSQL, MySQL, SQL Server, Oracle and SQLCipher are skipped unless their connection is configured. |
| `scripts/browser_acceptance.py` | Source tests, Windows and macOS, in Chromium | The application run from source in a real browser: grid filters and sorting, date and time pickers, the relationship diagram, live analysis in two windows, exported files compared with the grid, a notebook with its kernel, the sample database and its examples. |
| `scripts/smoke_desktop.py` | Packaging runners, Chromium on Windows and WebKit on macOS | The frozen executable in web mode: pages, menu, help and the web file picker. |
| `dist/environment/` | Packaging runners | `requirements-*.txt` lists every bundled Python distribution at its resolved version, and `diagnostics-*.txt` is what the frozen application reports about itself. Both are uploaded as the `environment-*` artifact of the build. |
| Installed-product acceptance | A person, on each installed package | The native window, the system Open dialog, the keychain, upgrades. None of the automated tests opens the native window. |

The same report is available to a user from **About → Diagnostics** and from
`DBVisual --diagnostics`, which writes `diagnostics.txt` to the user data
folder. Errors of the windowed desktop application go to `dbvisual.log` in
that folder.

The Ubuntu source job additionally tests Python 3.11 and 3.13 against PostgreSQL and MySQL
services and runs `ruff check dbvisual --select E9,F`. External actions are pinned to SHAs.
The required PyInstaller hidden imports are maintained in `scripts/build_desktop.py`.

## What a package must contain

- `dbvisual/demo/assets/DBVisual_Demo.sqlite`, the sample database. The wheel
  takes it from `package-data`; `scripts/build_desktop.py` adds it to the
  frozen application and stops if it is missing. Rebuild it with
  `python -m dbvisual.demo.build` after changing the example data.
- The notebook kernel needs no extra file: a packaged application starts
  itself with `--notebook-kernel`. No Jupyter package is bundled.

## Installed-product acceptance

1. Install on Windows 10 x64 and on an Apple Silicon Mac with no system Python.
   Open the application from Start or Applications.
2. Create a SQLite database, save the connection, reopen the application and
   browse its schema. Repeat with an existing database used in production.
3. Save a form and a sheet, edit and delete a row, and confirm that a concurrent
   edit produces a conflict with the local draft still visible.
4. Upload, cancel, save, download and remove an attachment. Check the file
   contents after restarting the application.
5. Export grouped report data to HTML and Excel. Reopen both exports.
6. Install the next build over the existing installation and confirm that saved
   connections, secrets, definitions and attachments remain available in the
   per-user data directory shown in Settings.
7. In the native window: **New connection → Browse…** opens the system Open
   dialog; choose a file, cancel once, reopen and choose again. Open **Help** and
   return to the page.
8. **Database → Open database → Open demo database** with the network disconnected: the
   chooser lists seven examples. Open **Room treatment**, then **Open data**,
   change a coefficient and see the chart follow before saving. Quit, start
   again, click the button again: the change is still there.
9. Open the **Tonal component** notebook: no cell runs on opening. **Run all**,
    then **Interrupt** a cell running `import time; time.sleep(60)`, then
    **Restart kernel**. Close the notebook and check in the system process list
    that no second DBVisual process remains. On macOS, note whether a second
    Dock icon appears while a notebook runs.
10. On an analysis choose **Open in another window**: a second native window
    opens, can be moved to another monitor, follows edits made in the first
    window and can be closed on its own.
11. Open **About → Diagnostics** and compare it with the `diagnostics-*.txt` of
   the build: same versions, the ODBC drivers of this computer, a WebView2
   runtime on Windows and the system keychain backend. Save a connection with a
   password, quit, start again and browse its schema.

## Publish a tagged release

Set the new version in `pyproject.toml` and enter its date and changes in
`CHANGELOG.md`. Give the commit the subject `Release vX.Y.Z.W`, substituting
the actual version. From that commit on `master`, run `git push origin HEAD:release`
to promote it. After both native jobs succeed,
the publishing job checks the dated changelog, the package version and the two
artifacts from that run. It creates the public GitHub release and tag at the
same commit and attaches the installers. A tag ending in `-rc.N` produces a
prerelease. To publish an existing successful build of `release` manually, select
**Actions → Publish desktop release → Run workflow**, choose `release` and enter its tag.
