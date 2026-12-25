"""Build the web page into _site/. Needs PyYAML; run with: python web/build.py

Everything the page needs is copied into the site, so visitors load no code from other hosts.
"""

import base64
import hashlib
import io
import shutil
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import yaml

PYODIDE = "314.0.8"
PYODIDE_SHA512 = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
PYODIDE_FILES = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]

WEB = Path(__file__).resolve().parent
SKILL = WEB.parent / "skills" / "geminify-skill"
SITE = WEB.parent / "_site"


def main():
    shutil.rmtree(SITE, ignore_errors=True)
    (SITE / "pyodide").mkdir(parents=True)
    for name in ("index.html", "style.css", "app.js"):
        shutil.copy(WEB / name, SITE)
    shutil.copy(SKILL / "references" / "rewriting.md", SITE)

    with zipfile.ZipFile(SITE / "app.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(SKILL / "scripts" / "geminify.py", "geminify.py")
        archive.write(WEB / "bridge.py", "bridge.py")
        for path in sorted(Path(yaml.__file__).parent.glob("*.py")):
            archive.write(path, f"yaml/{path.name}")

    url = f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE}.tgz"
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != PYODIDE_SHA512:
        raise SystemExit("the Pyodide download does not match its checksum")
    with tarfile.open(fileobj=io.BytesIO(data)) as package:
        for name in PYODIDE_FILES:
            (SITE / "pyodide" / name).write_bytes(package.extractfile(f"package/{name}").read())
    print(f"Built {SITE}")


if __name__ == "__main__":
    main()
