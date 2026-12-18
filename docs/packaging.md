# Desktop packages

## DBVisual 1.2.6.0

[DBVisual 1.2.6.0 · 18 December 2026](https://github.com/stefanofante/visualdb/releases/tag/v1.2.6.0)

| Download | Bytes |
| --- | ---: |
| [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.6.0/DBVisual-1.2.6.0-Windows-x64-Setup.exe) | 357500761 |
| [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.6.0/DBVisual-1.2.6.0-macOS-arm64.dmg) | 81619524 |

Each package includes Python, NiceGUI, SQLite, DuckDB, the drivers in
`all-drivers` and all ten ACUSTICA workbooks. Open the catalogue from
**Home → Open demo database → ACUSTICA**. SQL Server requires a system ODBC
driver. SQLCipher requires a separate driver. On Linux,
[run DBVisual from source](../README.md#install-from-source-venv) in web mode.

### SHA-256 for v1.2.6.0

```text
80e09cad4ba3cf5892d212a4ad10c0f7e4f5aba5445b7aa465b43320e656b475  DBVisual-1.2.6.0-Windows-x64-Setup.exe
37849c041af27b8ee00243d4c65810ceff7776d0d9b952e3cface30ec7390580  DBVisual-1.2.6.0-macOS-arm64.dmg
```

## Download and verify

To download both packages from a checkout, run
`python scripts/download_installers.py --tag v1.2.6.0` with Python 3.11 or later.
Choose `--platform windows` or `--platform macos` for one package.
With no options the script uses the version in `pyproject.toml` and writes
the packages to `installers/<tag>/`. The script checks size and SHA-256
before replacing an existing file. To inspect a build name offline, use
`python scripts/download_installers.py --print-name windows`.

For a manual check, run `Get-FileHash -Algorithm SHA256 <file>` in PowerShell
or `shasum -a 256 <file>` on macOS. Match the digest to the file above.

## Previous release

[DBVisual v1.2.5.0 · 15 December 2026](https://github.com/stefanofante/visualdb/releases/tag/v1.2.5.0)

| Edition | Download | Bytes |
| --- | --- | ---: |
| Standard | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-Windows-x64-Setup.exe) | 356660100 |
| Standard | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-1.2.5.0-macOS-arm64.dmg) | 84347752 |
| ACUSTICA | [Windows x64 (.exe)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe) | 357679711 |
| ACUSTICA | [macOS ARM64 (.dmg)](https://github.com/stefanofante/visualdb/releases/download/v1.2.5.0/DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg) | 85148201 |

Version 1.2.5.0 used separate installers for Standard and ACUSTICA.
Run `python scripts/download_installers.py --tag v1.2.5.0` to fetch all four,
or add `--edition standard` or `--edition acustica` to choose one edition.
On the 1.2.5.0 Mac images, Finder can show `0.0.0` from the bundle metadata.
Use **About** in DBVisual to identify that version.

### SHA-256 for v1.2.5.0

```text
1c5da984e8c64b177888503f92135db6ebfb46e87996526df9ecfd571bca865e  DBVisual-1.2.5.0-Windows-x64-Setup.exe
09b2102015eba105a381ca6868e41787e50695ffa8b5d5219a9d92ce874778b4  DBVisual-1.2.5.0-macOS-arm64.dmg
bf3a7ad81210e222c34596fd69a7ebe1685d97d681f3dd80653b99c250d76033  DBVisual-ACUSTICA-1.2.5.0-Windows-x64-Setup.exe
0f52a7f7cec8716531bbad75240bc9fd03ee2b6e4a86e9c7112fba4970359686  DBVisual-ACUSTICA-1.2.5.0-macOS-arm64.dmg
```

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

## Installed application

On Windows, start DBVisual from the Start menu. On macOS, copy DBVisual to
Applications before opening it. Both packages include their own Python runtime.
The executable and the user data folder are separate. **Settings** shows the
data folder, which contains saved connections, definitions and attachments.
Upgrading DBVisual preserves this folder and any existing ACUSTICA profile.

**Home → Open demo database** lists seven examples and the ACUSTICA catalogue.
The first time you open a workbook, DBVisual prepares an editable copy.
Reopening the workbook restores your saved changes.

## Publish a tagged release

Give the commit the subject `Release vX.Y.Z.W`, substituting
the actual version. From that commit on `master`, run `git push origin HEAD:release`
to promote it. After both native builds and all four installation jobs succeed,
the publishing job checks the version, release notes and two files from the same run. It creates
the tag at that commit, attaches the packages and compares the published SHA-256
digests with the binaries. Both installation jobs for a platform must have
tested those exact bytes. An existing tag or release stops publication.
The publication job accepts stable four-part versions only.
