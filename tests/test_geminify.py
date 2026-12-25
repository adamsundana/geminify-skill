import os
import urllib.error
import zipfile

import pytest
import yaml

import geminify
from geminify import DESCRIPTION_LIMIT, Source, convert, main


def run(skill_md, files=None, **options):
    contents = {"SKILL.md": skill_md.encode("utf-8")}
    for rel, data in (files or {}).items():
        contents[rel] = data if isinstance(data, bytes) else data.encode("utf-8")
    name, result, report = convert(Source("folder-name", contents), **options)
    _, frontmatter, body = result["SKILL.md"].decode("utf-8").split("---\n", 2)
    return yaml.safe_load(frontmatter), body, result, report


def skill(body="Do the work.", **fields):
    fields = {"name": "demo", "description": "Does work.", **fields}
    return f"---\n{yaml.safe_dump(fields)}---\n\n{body}\n"


def make_skill(folder, text=None):
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text or skill(), encoding="utf-8")
    return folder


# Frontmatter


def test_keeps_only_name_and_description():
    fields, _, files, report = run(
        skill(**{"allowed-tools": "Read Grep", "model": "opus", "license": "Apache-2.0"})
    )
    assert fields == {"name": "demo", "description": "Does work."}
    assert b"Apache-2.0" in files["SKILL-LICENSE.txt"]
    assert not report.errors


@pytest.mark.parametrize(
    "given, expected",
    [
        ("My Cool_Skill", "my-cool-skill"),
        ("PDFTools--v2-", "pdftools-v2"),
        ("codeReview", "code-review"),
        ("a" * 63 + "-bc", "a" * 63),
    ],
)
def test_name_becomes_kebab_case(given, expected):
    assert run(skill(name=given))[0]["name"] == expected


def test_missing_frontmatter_uses_folder_name_and_first_line():
    fields, body, _, report = run("# Write haiku\n\nThree lines.\n")
    assert fields == {"name": "folder-name", "description": "Write haiku"}
    assert "Three lines." in body
    assert not report.errors


def test_repairs_unquoted_colon_in_description():
    fields, _, _, report = run("---\nname: demo\ndescription: Reviews code. Use when: asked\n---\nGo.\n")
    assert fields["description"] == "Reviews code. Use when: asked"
    assert any("repaired" in w for w in report.warnings)


def test_long_description_is_shortened_and_kept_in_full():
    long = "Sorts many kinds of files. " * 60
    fields, body, _, report = run(skill(description=long, **{"disable-model-invocation": True}))
    assert len(fields["description"]) <= DESCRIPTION_LIMIT
    assert fields["description"].endswith("Use only when the user explicitly asks for this skill.")
    assert long.strip() in body
    assert not report.errors


def test_empty_instructions_block_the_upload():
    assert any("no instructions" in e for e in run(skill(body=""))[3].errors)


# Claude syntax


def test_arguments_become_placeholders():
    _, body, _, _ = run(skill("Fix $ARGUMENTS on $branch.", arguments="issue branch"))
    assert "Fix [USER_INPUT] on [BRANCH]." in body
    assert "ask the user for it" in body


def test_numbered_arguments_but_not_prices_or_code():
    _, body, _, _ = run(skill("Move $0 to $1 for $5 or \\$1.50.\n\n```sh\necho $1\n```"))
    assert "Move [USER_INPUT_1] to [USER_INPUT_2] for $5 or $1.50." in body
    assert "echo $1" in body


def test_dollar_amounts_alone_are_untouched():
    text = "Costs $5, $1,000 or $20."
    assert run(skill(text))[1].strip() == text


def test_auto_run_commands_become_instructions():
    text = "Diff: !`git diff`\nData: !`python ${CLAUDE_SKILL_DIR}/scripts/a.py`\n\n```!\nnode -v\n```\n\nWow!`x`"
    _, body, _, _ = run(skill(text), {"scripts/a.py": "print(1)"})
    assert "(ask the user for the output of `git diff`)" in body
    assert "(run `python scripts/a.py` and use its output)" in body
    assert "Ask the user for the output of these commands:\n\n```sh\nnode -v\n```" in body
    assert "Wow!`x`" in body


def test_file_mentions_lose_the_at_sign_only_for_bundled_files():
    _, body, _, _ = run(skill("See @guide.md and ask @maria."), {"guide.md": "Hi"})
    assert "See guide.md and ask @maria." in body


# Files


def test_unsupported_text_is_renamed_and_references_follow():
    _, body, files, report = run(
        skill("Read [schema](db/schema.sql) and `./db/schema.sql`, not my-db/schema.sql."),
        {
            "db/schema.sql": "select 1",
            "db/notes.md": "See schema.sql.",
            "load.py": "open('db/schema.sql')",
        },
    )
    assert "[schema](db/schema.sql.txt) and `./db/schema.sql.txt`, not my-db/schema.sql." in body
    assert files["db/schema.sql.txt"] == b"select 1"
    assert files["db/notes.md"] == b"See schema.sql.txt."
    assert files["load.py"] == b"open('db/schema.sql.txt')"
    assert not report.errors


def test_references_can_be_relative_to_a_parent_folder():
    _, _, files, report = run(
        skill(), {"audio/docs/a.md": "Run scripts/mix.mjs.", "audio/scripts/mix.mjs": "x"}
    )
    assert files["audio/docs/a.md"] == b"Run scripts/mix.mjs.txt."
    assert not any("not in the package" in w for w in report.warnings)


def test_extensionless_names_are_replaced_only_when_marked_as_files():
    _, body, _, _ = run(skill("LICENSE terms are in `LICENSE`."), {"LICENSE": "MIT"})
    assert "LICENSE terms are in `LICENSE.txt`." in body


def test_rename_never_overwrites_an_existing_file():
    _, _, files, _ = run(skill(), {"a.ts": "new", "a.ts.txt": "old"})
    assert (files["a.ts.txt"], files["a.ts.2.txt"]) == (b"old", b"new")


def test_junk_secrets_and_binaries_are_left_out():
    _, _, files, report = run(
        skill(),
        {
            ".env": "KEY=1", "prod.env": "KEY=2", ".DS_Store": b"\0", "__pycache__/a.pyc": b"\0",
            "font.ttf": b"\0\1", "old.zip": b"PK", "ok.csv": "a,b",
        },
    )
    assert set(files) == {"SKILL.md", "ok.csv"}
    assert any("font.ttf" in w and "old.zip" in w for w in report.warnings)


def test_exclude_brings_a_skill_under_the_file_limit():
    extra = {f"refs/{n}.md": "x" for n in range(100)}
    assert any("101 files" in e for e in run(skill(), extra)[3].errors)
    assert not run(skill(), extra, exclude=["refs/9*"])[3].errors


# Review warnings


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Use the `Read` tool.", "tool names"),
        ("Start a subagent.", "Subagents"),
        ("Call mcp__jira__get.", "MCP"),
        ("Follow CLAUDE.md.", "Claude-specific paths"),
        ("Run git push.", "Commands"),
        ("See references/gone.md.", "not in the package"),
    ],
)
def test_flags_instructions_gemini_cannot_follow(text, expected):
    assert any(expected in w and "SKILL.md" in w for w in run(skill(text))[3].warnings)


def test_flags_scripts_that_use_the_internet():
    report = run(skill(), {"get.py": "import requests\n", "local.py": "import json\n"})[3]
    warning = next(w for w in report.warnings if "internet" in w)
    assert "get.py" in warning and "local.py" not in warning


# Command line


def test_convert_check_and_pack(tmp_path):
    source, out = make_skill(tmp_path / "in" / "demo"), tmp_path / "out"
    before = (source / "SKILL.md").read_bytes()
    assert main(["convert", str(source), "-o", str(out)]) == 0
    with zipfile.ZipFile(out / "demo.zip") as archive:
        assert archive.namelist() == ["SKILL.md"]
    assert main(["check", str(out / "demo.zip")]) == 0
    assert main(["convert", str(source), "-o", str(out)]) == 2

    (out / "demo" / "SKILL.md").write_text(skill("Edited."), encoding="utf-8")
    assert main(["pack", str(out / "demo")]) == 0
    with zipfile.ZipFile(out / "demo.zip") as archive:
        assert b"Edited." in archive.read("SKILL.md")
    assert (source / "SKILL.md").read_bytes() == before


def test_reads_skill_archives_with_a_top_folder(tmp_path):
    archive = tmp_path / "demo.skill"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("demo/SKILL.md", skill("See guide.md."))
        z.writestr("demo/guide.md", "Hi")
    assert main(["check", str(archive)]) == 1
    assert main(["convert", str(archive), "-o", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "demo" / "guide.md").exists()


def test_rejects_archives_with_unsafe_paths(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("SKILL.md", skill())
        z.writestr("../evil.md", "x")
    assert main(["convert", str(archive), "-o", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "evil.md").exists()


def test_several_skills_need_all(tmp_path, capsys):
    for name in ("one", "two"):
        make_skill(tmp_path / "in" / name, skill(name=name))
    out = tmp_path / "out"
    assert main(["convert", str(tmp_path / "in"), "-o", str(out)]) == 2
    assert "--all" in capsys.readouterr().err
    assert main(["convert", str(tmp_path / "in"), "-o", str(out), "--all"]) == 0
    assert {p.name for p in out.glob("*.zip")} == {"one.zip", "two.zip"}


def test_force_never_deletes_the_original(tmp_path):
    source = make_skill(tmp_path / "demo")
    assert main(["convert", str(source), "-o", str(tmp_path), "--force"]) == 2
    assert (source / "SKILL.md").exists()


def test_blocked_skill_gets_no_zip(tmp_path):
    source = make_skill(tmp_path / "in", skill(body=""))
    out = tmp_path / "out"
    assert main(["convert", str(source), "-o", str(out)]) == 1
    assert (out / "demo" / "SKILL.md").exists() and not (out / "demo.zip").exists()


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs extra rights on Windows")
def test_links_are_not_followed(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    source = make_skill(tmp_path / "in")
    (source / "link.txt").symlink_to(secret)
    assert set(geminify.read_folder(source).files) == {"SKILL.md"}


# GitHub links


@pytest.fixture
def github(monkeypatch, tmp_path):
    """Serve a fake repository whose only branch is "feature/x", which HEAD points to."""
    requested = []

    def serve(files, symlinks=()):
        archive = tmp_path / "served.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("repo-feature-x/", "")
            for rel, text in files.items():
                z.writestr(f"repo-feature-x/{rel}", text)
            for rel in symlinks:
                info = zipfile.ZipInfo(f"repo-feature-x/{rel}")
                info.create_system = 3
                info.external_attr = 0o120000 << 16
                z.writestr(info, "../target")

        def urlopen(request, timeout):
            requested.append(request.full_url)
            if request.full_url.endswith(("/archive/HEAD.zip", "/archive/feature/x.zip")):
                return archive.open("rb")
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)

        monkeypatch.setattr(geminify.urllib.request, "urlopen", urlopen)
        monkeypatch.chdir(tmp_path)
        return requested

    return serve


@pytest.mark.parametrize("url", ["https://github.com/o/repo", "github.com/o/repo.git", "https://github.com/o/repo/?tab=readme"])
def test_converts_a_repository_link(github, tmp_path, url):
    requested = github({"SKILL.md": "# Write haiku\n\nThree lines.\n"})
    assert main(["convert", url]) == 0
    assert requested == ["https://github.com/o/repo/archive/HEAD.zip"]
    assert (tmp_path / "gemini-skills" / "repo.zip").exists()


@pytest.mark.parametrize("url", ["tree/feature/x/skills/one", "blob/feature/x/skills/one/SKILL.md"])
def test_folder_link_with_a_slash_in_the_branch(github, tmp_path, url):
    github({"skills/one/SKILL.md": skill(name="one"), "skills/one-more/SKILL.md": skill(name="one-more")})
    assert main(["convert", f"https://github.com/o/repo/{url}"]) == 0
    assert sorted(p.name for p in (tmp_path / "gemini-skills").iterdir()) == ["one", "one.zip"]


def test_repository_with_several_skills_lists_links(github, tmp_path, capsys):
    github({"skills/one/SKILL.md": skill(name="one"), "skills/my two/SKILL.md": skill(name="two")})
    assert main(["convert", "https://github.com/o/repo"]) == 2
    error = capsys.readouterr().err
    assert "https://github.com/o/repo/tree/HEAD/skills/one\n" in error
    assert "https://github.com/o/repo/tree/HEAD/skills/my%20two" in error
    assert main(["convert", "https://github.com/o/repo/tree/HEAD/skills/my%20two"]) == 0
    assert main(["convert", "https://github.com/o/repo", "--all", "--force"]) == 0


def test_symlinks_in_archives_are_left_out(github, tmp_path):
    github({"SKILL.md": skill()}, symlinks=["notes.md"])
    assert main(["convert", "https://github.com/o/repo"]) == 0
    assert not (tmp_path / "gemini-skills" / "demo" / "notes.md").exists()


@pytest.mark.parametrize(
    "url, message",
    [
        ("https://github.com/o/repo/tree/missing", "was not found"),
        ("https://github.com/o/repo/tree/HEAD/missing", "no SKILL.md found"),
        ("https://github.com/o/repo/issues/1", "not to another GitHub page"),
        ("https://github.com/o", "not a link to a GitHub repository"),
        ("https://example.com/o/repo", "not a link to a GitHub repository"),
    ],
)
def test_bad_links_explain_the_problem(github, capsys, url, message):
    github({"SKILL.md": skill()})
    assert main(["convert", url]) == 2
    assert message in capsys.readouterr().err
