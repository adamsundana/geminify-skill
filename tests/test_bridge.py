import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "web"))
import bridge  # noqa: E402

SKILL = "---\nname: demo\ndescription: Does work.\n---\n\nDo the work.\n"


def call(name, *args):
    return json.loads(getattr(bridge, name)(*args))


def test_links_and_errors_become_json():
    assert call("parse_link", "https://github.com/o/r/tree/main/a") == {"repo": "o/r", "rest": ["main", "a"]}
    assert "error" in call("parse_link", "hello")


def test_finds_skills_and_their_files():
    paths = ["README.md", "a/SKILL.md", "a/x.md", "ab/SKILL.md", "node_modules/p/SKILL.md"]
    assert call("find_skills", json.dumps(paths)) == [
        {"root": "a", "files": ["a/SKILL.md", "a/x.md"]},
        {"root": "ab", "files": ["ab/SKILL.md"]},
    ]


def test_convert_edit_and_zip(tmp_path):
    (tmp_path / "SKILL.md").write_text(SKILL, encoding="utf-8")
    assert call("convert_folder", "folder", str(tmp_path), "[]")["errors"] == []
    assert call("edit", "demo", "SKILL.md", "broken")["errors"]
    result = call("edit", "demo", "SKILL.md", SKILL.replace("Do the work", "Do it"))
    assert result["errors"] == []
    (tmp_path / "out.zip").write_bytes(bridge.zip_package())
    with zipfile.ZipFile(tmp_path / "out.zip") as archive:
        assert b"Do it" in archive.read("SKILL.md")


@pytest.mark.parametrize("count", [1, 2])
def test_archives(tmp_path, count):
    with zipfile.ZipFile(tmp_path / "in.zip", "w") as archive:
        for number in range(count):
            archive.writestr(f"repo-main/s{number}/SKILL.md", SKILL.replace("demo", f"s{number}"))
    assert len(call("open_archive", str(tmp_path / "in.zip"))) == count
    assert call("convert_archive", count - 1)["name"] == f"s{count - 1}"
