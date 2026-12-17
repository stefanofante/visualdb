# Desktop packages

[DBVisual v1.2.5.0 · 15 December 2026](https://github.com/stefanofante/visualdb/releases/tag/v1.2.5.0)

| Edition | Download | Bytes |
| --- | --- | ---: |
| Standard | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-Windows-x64-Setup.exe) | 356660100 |
| Standard | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-macOS-arm64.dmg) | 84347752 |
| ACUSTICA | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe) | 357679711 |
| ACUSTICA | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg) | 85148201 |

**Standard** starts on Home with a demo database and seven examples. **ACUSTICA**
opens ten acoustics workbooks backed by individual SQLite databases. Choose
Windows 10 or 11 x64 or an Apple Silicon Mac. Both editions bundle Python,
NiceGUI, SQLite, DuckDB and the drivers in `all-drivers`. SQL Server still
requires a system ODBC driver. SQLCipher requires a separate driver.
For Linux, [run Standard from source](../README.md#install-from-source-venv) in web mode.

## Download and verify

Run `python scripts/download_installers.py` with Python 3.11 or later.
With no options it uses the version in `pyproject.toml`, downloads both platforms
and all published editions, and writes to `installers/<tag>/`. Use `--edition
standard` or `--edition acustica` and optionally `--platform windows` or
`--platform macos` to narrow the selection. Use `--tag v1.2.5.0` to select this release explicitly.

By default the script downloads both editions for both platforms.
The script stops if a requested package is absent. It verifies size and SHA-256
before replacing an existing file. To inspect a build name offline,
`python scripts/download_installers.py --print-name windows` still prints one
Standard filename. Add `--edition acustica` for ACUSTICA. Build names use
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
on `master` and enter a newer four-part version under `candidate_version`.
The override applies only to the disposable runner checkout. The Standard
build tests the unmodified source first. The freezer checks installed package
metadata against `pyproject.toml` before bundling either edition.

Both editions are installed on fresh Windows x64 and macOS ARM64 runners.
A second job for each platform installs 1.2.5.0 before applying the candidate.
Each job records the size and SHA-256 of both installers, checks installed
metadata and opens the applications. The job checks that its test database
survives the upgrade and, on Windows, removal of both applications. Hosted
runners include development tools. These checks do not establish behaviour
on a machine without Python or after an operating system reboot.

For local inspection, extract the two Standard and the `acustica-x64` and
`acustica-arm64` artifacts from the same run.

| Target | Artifact | Installation |
| --- | --- | --- |
| Standard · Windows 10/11 x64 | `DBVisual-<version>-Windows-x64-Setup.exe` | Double-click the installer. It installs for the current user and creates a Start menu entry. The installer includes Microsoft's offline WebView2 runtime and runs it if needed. |
| Standard · macOS Apple Silicon | `DBVisual-<version>-macOS-arm64.dmg` | Open the image, drag DBVisual into Applications and open it from there. |
| ACUSTICA · Windows 10/11 x64 | `DBVisual-ACUSTICA-<version>-Windows-x64-Setup.exe` | Run Setup and choose DBVisual ACUSTICA from Start. |
| ACUSTICA · macOS Apple Silicon | `DBVisual-ACUSTICA-<version>-macOS-arm64.dmg` | Drag DBVisual ACUSTICA into Applications. |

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
| [Check published desktop installers](../.github/workflows/installed.yml) | Manual run on master, Windows x64 and macOS ARM64 | Downloads and verifies the published packages, installs or copies them, launches both editions, exercises the Standard demo and Python notebook, and opens all ten ACUSTICA workbooks. |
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
8. **Home → Open demo database** with the network disconnected: the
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

Give the commit the subject `Release vX.Y.Z.W`, substituting
the actual version. From that commit on `master`, run `git push origin HEAD:release`
to promote it. After all four native builds and their clean-install and upgrade jobs succeed, the publishing job
checks the version, release notes and four files from the same run. It creates
the tag at that commit, attaches the packages and compares the published SHA-256
digests with the binaries. Both installation jobs for a platform must have
tested those exact bytes. An existing tag or release stops publication.
The publication job accepts stable four-part versions only.
