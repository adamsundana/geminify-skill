"""The part of the web page that runs in Python, inside the visitor's browser.

Every function takes and returns plain strings, bytes and JSON, so the JavaScript side stays small.
"""

import json
from pathlib import Path

import geminify

archive_sources = []
package = {}


def guarded(function):
    """Return {"error": ...} as JSON for problems the visitor can act on."""

    def call(*args):
        try:
            return json.dumps(function(*args))
        except geminify.GeminifyError as exc:
            return json.dumps({"error": str(exc)})

    return call


@guarded
def parse_link(value):
    link = geminify.parse_github(value)
    if not link:
        raise geminify.GeminifyError("Paste a link that starts with https://github.com/")
    return {"repo": link.repo, "rest": link.rest}


@guarded
def find_skills(paths):
    kept = [p for p in json.loads(paths) if not geminify.HEAVY_DIRS.intersection(p.split("/"))]
    skills = []
    for root in geminify.skill_roots(kept):
        prefix = root + "/" if root else ""
        skills.append({"root": root, "files": [p for p in kept if p.startswith(prefix)]})
    return skills


@guarded
def open_archive(path):
    archive_sources[:] = geminify.read_archive(Path(path))
    return [{"root": s.root, "name": s.fallback_name, "count": len(s.files)} for s in archive_sources]


def summary(name, report):
    texts = {rel: geminify.decode(data) for rel, data in package.items()}
    return {
        "name": name,
        "count": len(package),
        "texts": {rel: text for rel, text in texts.items() if text is not None},
        "changes": report.changes,
        "warnings": report.warnings,
        "errors": report.errors,
    }


def convert(source):
    name, files, report = geminify.convert(source)
    package.clear()
    package.update(files)
    return summary(name, report)


@guarded
def convert_archive(index):
    return convert(archive_sources[index])


@guarded
def convert_folder(name, folder, links):
    source = geminify.read_folder(Path(folder))
    return convert(geminify.Source(name, source.files, json.loads(links)))


@guarded
def edit(name, rel, text):
    package[rel] = text.encode("utf-8")
    return summary(name, geminify.check(package))


def zip_package():
    return geminify.zip_bytes(package)
