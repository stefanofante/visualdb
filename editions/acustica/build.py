"""Build the offline ACUSTICA installer using 64-bit Windows Python 3.12."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import zipfile

EDITION = Path(__file__).resolve().parent
REPO = EDITION.parents[1]
VERSION = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

def run(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True)

def build(work):
    payload = work / "payload"
    payload.mkdir()
    embedded = work / "python.zip"
    urllib.request.urlretrieve("https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip", embedded)
    if hashlib.sha256(embedded.read_bytes()).hexdigest() != "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3":
        raise RuntimeError("Unexpected embedded Python archive")
    with zipfile.ZipFile(embedded) as z:
        z.extractall(payload)
    (payload / "python312._pth").write_text("python312.zip\n.\nLib/site-packages\nimport site\n")
    site = payload / "Lib/site-packages"
    run(sys.executable, "-m", "pip", "install", "--no-compile", "--no-deps", "--only-binary=:all:", "--target", str(site), "-r", str(EDITION / "windows-requirements.txt"))
    run(sys.executable, "-m", "pip", "install", "--no-compile", "--no-deps", "--target", str(site), str(REPO))
    run("git", "apply", "--unsafe-paths", "--ignore-space-change", str(EDITION / "desktop.patch"), cwd=site)
    for f in (EDITION / "locales").glob("*.json"):
        target = site / "dbvisual/locales" / f.name
        data = json.loads(target.read_text(encoding="utf-8"))
        data.update(json.loads(f.read_text(encoding="utf-8")))
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for item in ("ACUSTICA.sqlite", "previsione_r2.sql", "acustica.py", "lingua_acustica.py", "previsione.py", "guida_modelli.md", "etichette.json"):
        shutil.copyfile(EDITION / item, payload / item)
    check = ("from acustica import setup,install_math; from pathlib import Path; import tempfile; from dbvisual import __version__,i18n;"
             f"assert __version__ == '{VERSION}' and not i18n.check_catalogs(); "
             "install_math(); d=setup(Path(tempfile.mkdtemp())); assert sum(k=='form' for k,n in d)==26 and sum(k=='report' for k,n in d)==28")
    run(str(payload / "python.exe"), "-c", check, cwd=payload)
    shutil.copyfile(EDITION / "edition.nsi", work / "edition.nsi")
    nsis = Path(os.environ["ProgramFiles(x86)"]) / "NSIS/makensis.exe"
    run(str(nsis), f"/DVERSION={VERSION}", "edition.nsi", cwd=work)
    output = REPO / "dist"
    output.mkdir(exist_ok=True)
    name = f"DBVisual-ACUSTICA-{VERSION}-r2-win-x64-setup.exe"
    installed = work / "installed"
    run(str(work / name), "/S", f"/D={installed}", cwd=work)
    environment = dict(os.environ, LOCALAPPDATA=str(work / "profile"), BROWSER="echo")
    process = subprocess.Popen([str(installed / "python.exe"), str(installed / "acustica.py")], env=environment)
    try:
        port_file = Path(environment["LOCALAPPDATA"]) / "DBVisual-ACUSTICA/port"
        for attempt in range(90):
            if process.poll() is not None:
                raise RuntimeError(f"ACUSTICA exited with status {process.returncode}")
            try:
                port = int(port_file.read_text())
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/acustica", timeout=3) as response:
                    if response.status == 200 and b"DBVisual ACUSTICA" in response.read():
                        break
            except (OSError, ValueError):
                pass
            time.sleep(1)
        else:
            raise TimeoutError("The installed ACUSTICA interface did not open")
    finally:
        process.terminate()
        process.wait(timeout=30)
    shutil.copyfile(work / name, output / name)

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        build(Path(work))
