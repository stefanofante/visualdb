# Desktop packages

## Published packages for 1.2.5.0

[DBVisual v1.2.5.0 · 15 December 2026](https://github.com/stefanofante/visualdb/releases/tag/v1.2.5.0)

| Edition | Download | Bytes |
| --- | --- | ---: |
| Standard | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-Windows-x64-Setup.exe) | 356660100 |
| Standard | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-macOS-arm64.dmg) | 84347752 |
| ACUSTICA | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe) | 357679711 |
| ACUSTICA | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg) | 85148201 |

In 1.2.5.0, Standard and ACUSTICA have separate installers. From 1.2.6.0
onward, DBVisual includes the ACUSTICA catalogue under **Home → Open demo
database**. The Windows and macOS packages include Python, NiceGUI, SQLite,
DuckDB and the drivers in `all-drivers`. SQL Server requires a system ODBC
driver. SQLCipher requires a separate driver.
For Linux, [run DBVisual from source](../README.md#install-from-source-venv) in web mode.

## Download and verify

For the published packages above, run
`python scripts/download_installers.py --tag v1.2.5.0` with Python 3.11 or later.
With no options the script uses the version in `pyproject.toml` and writes
the packages to `installers/<tag>/`. Choose `--platform windows` or
`--platform macos` for one platform. Versions 1.2.4.x and 1.2.5.x also support
`--edition standard` and `--edition acustica` for the separate installers.
The script stops if a requested package is absent. It verifies size and SHA-256
before replacing an existing file. To inspect a build name offline, use
`python scripts/download_installers.py --print-name windows`. Build names use
four version components and an optional `-rc.N` suffix.

### SHA-256 for v1.2.5.0

```text
1c5da984e8c64b177888503f92135db6ebfb46e87996526df9ecfd571bca865e  DBVisual-1.2.5.0-Windows-x64-Setup.exe
09b2102015eba105a381ca6868e41787e50695ffa8b5d5219a9d92ce874778b4  DBVisual-1.2.5.0-macOS-arm64.dmg
bf3a7ad81210e222c34596fd69a7ebe1685d97d681f3dd80653b99c250d76033  DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe
0f52a7f7cec8716531bbad75240bc9fd03ee2b6e4a86e9c7112fba4970359686  DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg
```

For a manual check, run `Get-FileHash -Algorithm SHA256 <file>` in PowerShell
or `shasum -a 256 <file>` on macOS. Compare the digest with the line for that
filename. On both Mac images, Finder can show `0.0.0` from the bundle metadata.
Use **About** in DBVisual to identify the application version.

## Building a candidate

To build a candidate without publishing, run **Actions → Desktop candidates**
on `master`. Leave `candidate_version` empty to build the version in
`pyproject.toml`. To preview a later version, enter a newer four-part number.
That override applies only to the disposable runner checkout. The build tests
the unmodified source first. The freezer checks installed package metadata
against `pyproject.toml` before bundling DBVisual.

Each Windows x64 and macOS ARM64 build produces a single package. One job
installs it on a fresh runner. Another installs the public 1.2.5.0 packages,
writes a test database in each profile, then upgrades DBVisual. Both jobs
record the size and SHA-256, check the installed metadata and open the demo
catalogue and all ten ACUSTICA workbooks. On Windows they also uninstall
DBVisual. The upgrade test checks both user profiles for the original data.
Hosted runners include development tools. These checks do not establish
behaviour on a machine without Python or after an operating system reboot.

| Target | Artifact | Installation |
| --- | --- | --- |
| Windows 10/11 x64 | `DBVisual-<version>-Windows-x64-Setup.exe` | Double-click the installer. It installs for the current user and creates a Start menu entry. The installer includes Microsoft's offline WebView2 runtime and runs it if needed. |
| macOS Apple Silicon | `DBVisual-<version>-macOS-arm64.dmg` | Open the image, drag DBVisual into Applications and open it from there. |

`<version>` is the four-part version of the build. On macOS, `1.2.6.0` maps
to `CFBundleShortVersionString` `1.2.6` and `CFBundleVersion` `102.6.0`.
The first build component is 100 × major + minor. The remaining two
components retain patch and revision. `DBVisualVersion` stores all four parts.
After signing the edited bundle ad hoc, the build checks its signature, icon,
identifier, executable name and ARM64 architecture. The same checks run again
after copying the application from the disk image.

Candidates use no publisher signing identity or Apple notarization. Windows
SmartScreen or macOS Gatekeeper may require a manual decision on a downloaded
candidate. Ordinary build commits only produce candidates. Only a qualifying push on `release` can publish tested installers.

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
workflow uses `ditto` and `hdiutil` on the generated app. The build writes its packages
under `dist/`.

## What each kind of test covers

| Evidence | Where it runs | What it proves |
| --- | --- | --- |
| `pytest` | Source tests and both packaging runners | Services, database behaviour on SQLite and DuckDB, and every page with NiceGUI's simulated user (no browser). Tests against PostgreSQL, MySQL, SQL Server, Oracle and SQLCipher are skipped unless their connection is configured. |
| `scripts/browser_acceptance.py` | Source tests, Windows and macOS, in Chromium | The application run from source in a real browser: grid filters and sorting, date and time pickers, the relationship diagram, live analysis in two windows, exported files compared with the grid, a notebook with its kernel, the sample database and its examples. |
| `scripts/smoke_desktop.py` | Packaging runners, Chromium on Windows and WebKit on macOS | The frozen executable in web mode: pages, menu, help and the web file picker. |
| `dist/environment/` | Packaging runners | `requirements-*.txt` lists every bundled Python distribution at its resolved version, and `diagnostics-*.txt` is what the frozen application reports about itself. Both are uploaded as the `environment-*` artifact of the build. |
| [Check published desktop installers](../.github/workflows/installed.yml) | Manual run on master, Windows x64 and macOS ARM64 | Downloads and verifies the published packages, installs or copies them, launches DBVisual, exercises the sample database and Python notebook, and opens all ten ACUSTICA workbooks. |
| Installed-product acceptance | A person, on each installed package | Check the native controls, system Open dialog, keychain and upgrades on the supported systems. |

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
- `editions/acustica/ACUSTICA.sqlite`, the ten source extracts in
  `workbook-data/`, labels and language catalogues. The room and tonal examples
  also use the existing SQL snapshots in `dbvisual/demo/assets/workbooks/`.
- The packaged application starts its own kernel with `--notebook-kernel`.
  No Jupyter package is bundled.

## Installed-product acceptance

1. Install DBVisual on Windows 10 and 11 x64 and an Apple Silicon Mac without
   system Python. Launch it from Start or Applications. Reboot the computer
   and open the application again.
2. Create a SQLite database, save the connection, restart DBVisual and
   browse its schema. Repeat with a copy of an existing test database.
3. Save a form and a sheet. Edit a row from both, then save one edit.
   When saving the second edit, check that the conflict dialog preserves
   the draft. Resolve the conflict and test deleting a row.
4. Upload an attachment and cancel. Upload it again, save the record and
   restart DBVisual. Download the file, compare its contents and remove it.
5. Export a grouped report to HTML and Excel. Open both exports and check
   the subtotals against the report.
6. Upgrade from 1.2.5.0. Verify the saved connections,
   credentials, definitions and attachments in the data folder shown in
   Settings.
7. In **New connection**, choose **Browse…**. Cancel the file dialog, reopen
   it and select a file. Open **Help** and return to the same page.
8. Disconnect the network. **Home → Open demo database** lists
   seven examples. Select **Room treatment → Open data**. Change a coefficient
   and check that the chart updates before saving. Save, restart DBVisual
   and reopen the example to verify the new value.
9. Open the **Tonal component** notebook. Check that opening it leaves the
   cells idle. Choose **Run all**. In a separate cell run `import time`
   followed by `time.sleep(60)`. Choose **Interrupt**, then **Restart kernel**.
   Close the notebook and check that the kernel process exits. On macOS,
   check the Dock for a second icon during execution.
10. In an analysis, choose **Open in another window**. Move that window to
    another monitor and edit a record in the first window. Verify that the
    analysis updates and that closing it leaves the editor open.
11. In **About → Diagnostics**, compare the application and package versions
    with the build’s `diagnostics-*.txt` file. Check the local ODBC drivers,
    WebView2 on Windows and the system keychain. Save a connection with a
    password. Restart DBVisual and open the schema.
12. Choose **Home → Open demo database → ACUSTICA**. Open all ten workbooks.
    Save a change, reopen the workbook and confirm that the new value persists.
    Check that the other workbooks and an existing ACUSTICA profile are unchanged.

## Publish a tagged release

Give the commit the subject `Release vX.Y.Z.W`, substituting
the actual version. From that commit on `master`, run `git push origin HEAD:release`
to promote it. After both native builds and all four installation jobs succeed,
the publishing job checks the version, release notes and two files from the same run. It creates
the tag at that commit, attaches the packages and compares the published SHA-256
digests with the binaries. Both installation jobs for a platform must have
tested those exact bytes. An existing tag or release stops publication.
The publication job accepts stable four-part versions only.
