# /// script
# requires-python = ">=3.9"
# dependencies = ["PyYAML>=6"]
# ///
"""Convert Claude skills (SKILL.md) into skills the Gemini web app accepts.

Upload rules: https://support.google.com/gemini/answer/18977944
Claude syntax: https://code.claude.com/docs/en/skills
"""

from __future__ import annotations

import argparse
import fnmatch
import http.client
import io
import os
import posixpath
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple

import yaml

__version__ = "0.1.0"

Files = Dict[str, bytes]

NAME_LIMIT = 64
DESCRIPTION_LIMIT = 1024
FILE_LIMIT = 100
TOTAL_LIMIT = 100 * 1024 * 1024
SKILL_MD_LIMIT = 10 * 1024 * 1024
INPUT_LIMIT = 500 * 1024 * 1024

SUPPORTED = set(
    ".docx .pdf .rtf .tex .log .md .rst .txt .markdown .odt "
    ".csv .ods .xlsx .odp .pptx "
    ".jpg .png .svg .gif .heic .ico .jpeg .tif .webp "
    ".py .sh .ipynb .js .css .html .htm "
    ".json .toml .xml .yaml .yml".split()
)
RUNNABLE = {".py", ".sh", ".js"}
MARKDOWN = {".md", ".markdown"}
ARCHIVES = {".zip", ".skill", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".7z", ".rar"}
JUNK_NAMES = {"__pycache__", "__macosx", "node_modules", "venv", "thumbs.db", "desktop.ini"}
JUNK_SUFFIXES = {".pyc", ".pyo"}
HEAVY_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__"}

KEPT_FIELDS = {"name", "description", "when_to_use"}
LOST_BEHAVIOR = {
    "context": "it ran in a separate subagent; in Gemini it runs in the current chat",
    "hooks": "its hooks do not run in Gemini",
    "paths": "it activated on matching file paths; Gemini decides from the description",
    "disallowed-tools": "its tool restrictions are not enforced in Gemini",
}

LEFTOVERS: List[Tuple[str, str]] = [
    (
        "Claude Code tool names (say what to do instead of naming a tool)",
        r"\b(?:AskUserQuestion|TodoWrite|WebFetch|WebSearch|NotebookEdit|MultiEdit|ExitPlanMode"
        r"|TaskCreate|TaskUpdate|BashOutput)\b"
        r"|\b(?:Bash|Read|Write|Edit|Grep|Glob|Task|Agent|Skill)`? tool\b",
    ),
    ("Subagents (rewrite as steps in one chat)", r"(?i)\bsub-?agents?\b"),
    ("MCP servers or tools (not part of an uploaded skill)", r"\bmcp__\w+|\bMCP\b"),
    (
        "Claude-specific paths or variables",
        r"\.claude/|\bCLAUDE\.md\b|/mnt/(?:skills|user-data)\b|/home/claude\b|\$\{?CLAUDE_\w+",
    ),
    (
        "Commands that need the user's computer or internet access",
        r"\b(?:npx|curl|wget)\s+[\w\"'$@-]"
        r"|\b(?:npm|pnpm|yarn|pip3?|uv|brew|apt|apt-get)\s+(?:install|add|run|ci|i)\b"
        r"|\bgit\s+(?:add|commit|push|pull|clone|diff|status|checkout|log|rebase|merge)\b"
        r"|\bgh\s+(?:pr|issue|repo|api|run)\b|\bdocker\s+(?:run|build|compose)\b|\bclaude\s+-p\b",
    ),
    ("Claude mentioned by name (change it where it means the assistant)", r"\bClaude\b"),
]
NETWORK_CODE = re.compile(
    r"^\s*(?:import|from)\s+(?:requests|httpx|aiohttp|urllib3|websockets?|anthropic|openai"
    r"|boto3|playwright|selenium)\b"
    r"|\burllib\.request\b|\bhttp\.client\b|\bfetch\(|\baxios\b|require\(['\"](?:node:)?https?['\"]\)"
    r"|\b(?:curl|wget)\s+[-\w\"'$]|\b(?:pip3?|npm|pnpm|yarn)\s+install\b|\bnpx\s|\bgit\s+clone\b",
    re.MULTILINE,
)
FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?)^---[ \t]*(?:\n|\Z)", re.DOTALL | re.MULTILINE)


class GeminifyError(Exception):
    pass


@dataclass
class Report:
    changes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


@dataclass
class Source:
    fallback_name: str
    files: Files
    links: List[str] = field(default_factory=list)
    root: str = ""  # where the skill sits inside its archive


@dataclass
class GitHubLink:
    repo: str  # "owner/name"
    rest: List[str] = field(default_factory=list)  # branch, tag or commit, then the path


# Reading


def is_link(path: Path) -> bool:
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)


def is_skill_md(rel: str) -> bool:
    return rel.lower() == "skill.md"


def has_skill_md(folder: Path) -> bool:
    try:
        return any(is_skill_md(p.name) and p.is_file() for p in folder.iterdir())
    except OSError:
        return False


def find_skill_dirs(folder: Path, skip: Optional[Path]) -> Iterator[Path]:
    if skip and folder.resolve() == skip:
        return
    if has_skill_md(folder):
        yield folder
        return
    try:
        children = sorted(p for p in folder.iterdir() if p.is_dir())
    except OSError:
        return
    for child in children:
        # A link is followed only when it is itself a skill, so cycles cannot occur.
        if child.name not in HEAVY_DIRS and (not is_link(child) or has_skill_md(child)):
            yield from find_skill_dirs(child, skip)


def read_folder(folder: Path, skip: Optional[Path] = None) -> Source:
    source = Source(folder.resolve().name, {})
    total = 0
    for current, dirs, names in os.walk(folder):
        here = Path(current)
        kept = []
        for name in dirs:
            path = here / name
            if is_link(path):
                source.links.append(path.relative_to(folder).as_posix())
            elif name not in HEAVY_DIRS and path.resolve() != skip:
                kept.append(name)
        dirs[:] = kept
        for name in names:
            path = here / name
            rel = path.relative_to(folder).as_posix()
            if is_link(path):
                source.links.append(rel)
                continue
            total += path.stat().st_size
            if total > INPUT_LIMIT:
                raise GeminifyError(f"{folder} holds more than 500 MB; point at a single skill folder")
            source.files[rel] = path.read_bytes()
    return source


def skill_roots(paths: Iterable[str]) -> List[str]:
    """Return the folders that hold a SKILL.md, leaving out skills nested in another skill."""
    roots: List[str] = []
    found = {posixpath.dirname(rel) for rel in paths if is_skill_md(posixpath.basename(rel))}
    for root in sorted(found, key=lambda r: (len(r), r)):
        if not any(r == "" or root.startswith(r + "/") for r in roots):
            roots.append(root)
    return roots


def read_archive(path: Path, inside: str = "") -> List[Source]:
    """Read every skill in a zip or .skill file, without unpacking anything to disk.

    With `inside`, only that folder of the archive is read.
    """
    files: Files = {}
    links: List[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            entries = [e for e in archive.infolist() if not e.is_dir()]
            if inside:
                entries = [e for e in entries if e.filename.startswith(inside + "/")]
            if sum(e.file_size for e in entries) > INPUT_LIMIT:
                raise GeminifyError(f"{path.name} unpacks to more than 500 MB")
            for entry in entries:
                rel = entry.filename.replace("\\", "/")
                parts = rel.split("/")
                if ":" in rel or any(p in ("", ".", "..") for p in parts):
                    raise GeminifyError(f"{path.name} contains an unsafe path: {entry.filename}")
                if stat.S_ISLNK(entry.external_attr >> 16):
                    links.append(rel)
                elif "__MACOSX" not in parts:
                    files[rel] = archive.read(entry)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise GeminifyError(f"cannot read {path.name} as a zip archive: {exc}") from exc

    sources = []
    for root in skill_roots(files):
        prefix = root + "/" if root else ""
        subset = {rel[len(prefix):]: data for rel, data in files.items() if rel.startswith(prefix)}
        skipped = [rel[len(prefix):] for rel in links if rel.startswith(prefix)]
        sources.append(Source(posixpath.basename(root) or path.stem, subset, skipped, root))
    return sources


def parse_github(value: str) -> Optional[GitHubLink]:
    """Return the parts of a GitHub link, or None when the input is a local path."""
    if re.match(r"(?i)(?:www\.)?github\.com/", value) and not Path(value).exists():
        value = "https://" + value
    if not re.match(r"(?i)https?://", value):
        return None
    url = urllib.parse.urlsplit(value)
    parts = [urllib.parse.unquote(p) for p in url.path.split("/") if p]
    if url.netloc.lower() not in ("github.com", "www.github.com") or len(parts) < 2:
        raise GeminifyError(f"not a link to a GitHub repository: {value}")
    owner, name, *rest = parts
    if name.endswith(".git"):
        name = name[: -len(".git")]
    if not all(re.fullmatch(r"[\w.-]+", p) and p.strip(".") for p in (owner, name)):
        raise GeminifyError(f"not a link to a GitHub repository: {value}")
    link = GitHubLink(f"{owner}/{name}")
    if not rest:
        return link
    kind, rest = rest[0], rest[1:]
    if kind == "blob" and len(rest) > 1 and is_skill_md(rest[-1]):
        rest = rest[:-1]
    elif kind != "tree" or not rest:
        raise GeminifyError("link to a repository, a folder in it or a SKILL.md file, not to another GitHub page")
    if any(p in (".", "..") for p in rest):
        raise GeminifyError(f"not a link to a GitHub repository: {value}")
    link.rest = rest
    return link


def download(url: str, target: Path) -> bool:
    """Save a URL to a file. Return False when it does not exist."""
    request = urllib.request.Request(url, headers={"User-Agent": "geminify"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as output:
            total = 0
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                total += len(chunk)
                if total > INPUT_LIMIT:
                    raise GeminifyError("the repository is larger than 500 MB; download only the skill folder")
                output.write(chunk)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise GeminifyError(f"GitHub refused the download: {exc}") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise GeminifyError(
            f"cannot download from GitHub: {exc}. You can also use Code > Download ZIP on GitHub and convert that file"
        ) from exc
    return True


def read_github(link: GitHubLink) -> Tuple[List[Source], List[str]]:
    """Download a repository and read its skills. Also return a link to each skill."""
    base = f"https://github.com/{link.repo}"
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "repository.zip"
        # A branch name can contain slashes, so the link does not show where the path starts.
        for size in range(1, max(len(link.rest), 1) + 1):
            ref = "/".join(link.rest[:size]) or "HEAD"
            if download(f"{base}/archive/{urllib.parse.quote(ref)}.zip", path):
                break
        else:
            raise GeminifyError(
                f"{base} was not found, or the branch in the link does not exist. If the repository is private, "
                "use Code > Download ZIP on GitHub and convert that file"
            )
        folder = "/".join(link.rest[size:])
        try:
            with zipfile.ZipFile(path) as archive:
                top = next(iter(archive.namelist()), "").split("/")[0]
        except zipfile.BadZipFile as exc:
            raise GeminifyError(f"GitHub did not return a zip archive for {base}") from exc
        sources = read_archive(path, f"{top}/{folder}".rstrip("/"))
    labels = []
    for source in sources:
        inner = source.root[len(top) + 1:]
        if not inner:
            source.fallback_name = link.repo.split("/")[1]
        labels.append(f"{base}/tree/{urllib.parse.quote(f'{ref}/{inner}'.rstrip('/'))}")
    return sources, labels


def load(given: str, convert_all: bool, skip: Path) -> Iterator[Source]:
    path, link = Path(given).expanduser(), parse_github(given)
    if not link and not path.exists():
        raise GeminifyError(f"no such file or folder: {path}")
    loaders: List[Callable[[], Source]]
    if link:
        sources, labels = read_github(link)
        loaders = [lambda s=s: s for s in sources]
    elif path.is_file():
        if path.suffix.lower() in MARKDOWN:
            named = path.resolve().parent.name if is_skill_md(path.name) else path.stem
            yield Source(named, {"SKILL.md": path.read_bytes()})
            return
        sources = read_archive(path)
        labels = [s.fallback_name for s in sources]
        loaders = [lambda s=s: s for s in sources]
    else:
        if path.resolve() == skip:
            raise GeminifyError("the output folder is the same as the input; choose another with -o")
        folders = list(find_skill_dirs(path, skip))
        labels = [str(f) for f in folders]
        loaders = [lambda f=f: read_folder(f, skip) for f in folders]
    if not labels:
        raise GeminifyError(f"no SKILL.md found in {given}")
    if len(labels) > 1 and not convert_all:
        names = "\n".join(f"  {label}" for label in labels)
        raise GeminifyError(
            f"found {len(labels)} skills, and Gemini takes one per upload. "
            f"Convert one of these, or add --all:\n{names}"
        )
    for loader in loaders:
        yield loader()


# Helpers


def suffix(rel: str) -> str:
    return posixpath.splitext(rel)[1].lower()


def decode(data: bytes) -> Optional[str]:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


def listing(items: List[str], limit: int = 4) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" and {len(items) - limit} more" if len(items) > limit else "")


def is_env(rel: str) -> bool:
    return posixpath.basename(rel).lower().endswith(".env")


def is_junk(rel: str) -> bool:
    parts = rel.split("/")
    return (
        any(p.startswith(".") or p.lower() in JUNK_NAMES for p in parts)
        or suffix(rel) in JUNK_SUFFIXES
        or is_env(rel)
    )


def folder_chain(folder: str) -> List[str]:
    """Return the folder and its parents up to the skill root, which is an empty string."""
    chain = [folder]
    while chain[-1]:
        chain.append(posixpath.dirname(chain[-1]))
    return chain


def split_fences(text: str) -> List[Tuple[bool, str]]:
    """Split Markdown into (is_code, text) parts. Fence lines belong to the code part."""
    parts: List[Tuple[bool, str]] = []
    buffer: List[str] = []
    fence = ""
    for line in text.splitlines(keepends=True):
        match = re.match(r"\s*(?:[-*+>]\s+)?(`{3,}(?=[^`]*$)|~{3,})(.*)", line)
        if not fence and match:
            parts.append((False, "".join(buffer)))
            buffer, fence = [line], match.group(1)
        elif fence and match and match.group(1).startswith(fence) and not match.group(2).strip():
            parts.append((True, "".join(buffer) + line))
            buffer, fence = [], ""
        else:
            buffer.append(line)
    parts.append((bool(fence), "".join(buffer)))
    return [part for part in parts if part[1]]


def prose_of(text: str) -> str:
    return "".join(part for code, part in split_fences(text) if not code)


def edit_prose(text: str, change: Callable[[str], str]) -> str:
    return "".join(part if code else change(part) for code, part in split_fences(text))


# Frontmatter


def parse_frontmatter(text: str) -> Tuple[Optional[dict], str, bool]:
    """Return (fields, body, repaired). Fields is None when there is no frontmatter."""
    match = FRONTMATTER.match(text)
    if not match:
        return None, text, False
    raw, body = match.group(1), text[match.end():]
    try:
        fields = yaml.safe_load(raw)
        if fields is None:
            return {}, body, False
        if isinstance(fields, dict):
            return {str(k): v for k, v in fields.items()}, body, False
    except (yaml.YAMLError, ValueError):
        pass
    # Usually an unquoted colon in the description. Parse each top-level field alone.
    fields = {}
    for chunk in re.split(r"^(?=[A-Za-z_][\w-]*:(?:\s|$))", raw, flags=re.MULTILINE):
        if ":" not in chunk:
            continue
        key, value = chunk.split(":", 1)
        try:
            fields[key] = yaml.safe_load(chunk)[key]
        except (yaml.YAMLError, ValueError, TypeError, KeyError):
            fields[key] = " ".join(value.split()).strip("\"'")
    return fields, body, True


def kebab(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", value).lower()
    value = "".join(c if c.isalnum() else "-" for c in value)
    return re.sub(r"-+", "-", value).strip("-")[:NAME_LIMIT].rstrip("-")


def flatten(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value)
    return " ".join(str(value).split())


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit + 1]
    sentence = max(cut.rfind(mark) for mark in (". ", "! ", "? "))
    if sentence >= limit // 2:
        return cut[: sentence + 1]
    space = cut.rfind(" ")
    return cut[: space if space > 0 else limit].rstrip(" ,;:")


def truthy(value: object) -> bool:
    return str(value).strip().lower() in {"true", "yes", "on", "1"}


def dump_frontmatter(name: str, description: str) -> str:
    fields = {"name": name, "description": description}
    dumped = yaml.safe_dump(fields, allow_unicode=True, sort_keys=False, width=10**6)
    return f"---\n{dumped}---\n"


def build_description(fields: dict, body: str, report: Report) -> Tuple[str, str]:
    """Return the description and the body, which receives any text that did not fit."""
    description = flatten(fields.get("description"))
    if not description:
        lines = (line.strip("#>*- \t") for line in body.splitlines())
        description = flatten(next((line for line in lines if line), ""))
        if description:
            report.warnings.append(
                "The skill had no description, so its first line is used. "
                "Write one that says what it does and when to use it."
            )
    when = flatten(fields.get("when_to_use"))
    if when:
        description = f"{description.rstrip('.')}. {when}" if description else when
        report.changes.append("Merged when_to_use into the description")
    manual = ""
    if truthy(fields.get("disable-model-invocation")):
        manual = "Use only when the user explicitly asks for this skill."
        report.changes.append("Turned disable-model-invocation into a sentence in the description")
        report.warnings.append(
            "The original skill never started on its own. Gemini has no such setting, so "
            "deactivate the skill on the Skills page if it starts when you do not want it."
        )
    # Two characters are reserved for the full stop and space that join the sentence.
    short = shorten(description, DESCRIPTION_LIMIT - (len(manual) + 2 if manual else 0))
    if short != description:
        body = f"{body.rstrip()}\n\n## When to use this skill\n\n{description}\n"
        report.warnings.append(
            f"The description was {len(description)} characters (limit {DESCRIPTION_LIMIT}). "
            "It is shortened, and the full text is at the end of SKILL.md."
        )
    if manual and short:
        short += " " if short[-1] in ".!?" else ". "
    return short + manual, body


# Body


def convert_arguments(body: str, fields: dict, report: Report) -> str:
    names = flatten(fields.get("arguments")).split()
    digit = r"(?<![\\\w$])\$(\d)(?![\d.,]*\d|\w|%)"
    digits = {int(d) for d in re.findall(digit, prose_of(body))}
    if not ("$ARGUMENTS" in body or names or fields.get("argument-hint") or {0, 1} <= digits):
        return body

    used: List[str] = []

    def token(label: str) -> str:
        placeholder = f"[{label}]"
        if placeholder not in used:
            used.append(placeholder)
        return placeholder

    def numbered(match: "re.Match[str]") -> str:
        index = int(match.group(1))
        return token(names[index].upper() if index < len(names) else f"USER_INPUT_{index + 1}")

    body = re.sub(r"(?<!\\)\$ARGUMENTS\[(\d+)\]", numbered, body)
    body = re.sub(r"(?<!\\)\$ARGUMENTS\b", lambda _: token("USER_INPUT"), body)
    for name in names:
        body = re.sub(rf"(?<!\\)\${re.escape(name)}\b", lambda _, n=name: token(n.upper()), body)
    # $5 can be a price, so only an unbroken run from $0 or $1 counts as arguments.
    run = set()
    index = 0 if 0 in digits else 1
    while index in digits:
        run.add(index)
        index += 1
    body = edit_prose(
        body,
        lambda text: re.sub(
            digit, lambda m: numbered(m) if int(m.group(1)) in run else m.group(0), text
        ),
    )
    body = edit_prose(body, lambda text: re.sub(r"(?<!\\)\\\$(?=\d|ARGUMENTS\b)", "$", text))
    if any(code and re.search(digit, part) for code, part in split_fences(body)):
        report.warnings.append(
            "A code block contains $0, $1 or similar. It may be shell syntax or a Claude "
            "argument, so it is unchanged."
        )
    if used:
        note = (
            f"Placeholders in this skill ({', '.join(used)}) stand for details in the user's "
            "request. If one is missing, ask the user for it."
        )
        hint = flatten(fields.get("argument-hint"))
        if hint:
            note += f" Expected input: `{hint}`."
        body = f"{note}\n\n{body.lstrip()}"
        report.changes.append(f"Replaced argument variables with {', '.join(used)}")
    return body


def convert_injections(body: str, files: Files, report: Report) -> str:
    """Replace !`command` syntax, which Claude Code runs before the model sees the skill."""
    count = 0
    scripts = [rel for rel in files if suffix(rel) in RUNNABLE]

    def bundled(command: str) -> bool:
        return any(re.search(rf"(?<![\w/.-]){re.escape(rel)}(?!\w)", command) for rel in scripts)

    def inline(match: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        command = match.group(1)
        if bundled(command):
            return f"(run `{command}` and use its output)"
        return f"(ask the user for the output of `{command}`)"

    parts = []
    for code, part in split_fences(body):
        block = re.match(r"([ \t]*)(`{3,}|~{3,})!.*\n", part) if code else None
        if block:
            count += 1
            commands = part[block.end():]
            lead = (
                "Run these commands and use their output"
                if bundled(commands)
                else "Ask the user for the output of these commands"
            )
            indent = block.group(1)
            part = f"{indent}{lead}:\n\n{indent}{block.group(2)}sh\n{commands}"
        elif not code:
            part = re.sub(r"(?<!\S)!`([^`\n]+)`", inline, part)
        parts.append(part)
    if count:
        report.changes.append(f"Replaced {count} auto-run command(s) with a written instruction")
        report.warnings.append(
            "Claude Code ran commands and inserted their output. Gemini cannot run commands on "
            "the user's computer, so check that the replacement steps make sense."
        )
    return "".join(parts)


def convert_paths(text: str, known: Files) -> str:
    text = re.sub(r"\$(?:\{CLAUDE_SKILL_DIR\}|CLAUDE_SKILL_DIR\b)[/\\]", "", text)
    text = re.sub(r"\$(?:\{CLAUDE_SKILL_DIR\}|CLAUDE_SKILL_DIR\b)", ".", text)

    def mention(match: "re.Match[str]") -> str:
        path = posixpath.normpath(match.group(1).rstrip("."))
        return match.group(1) if path in known else match.group(0)

    return edit_prose(text, lambda t: re.sub(r"(?<![\w/@`])@([\w./-]+)", mention, t))


def update_references(text: str, folder: str, renamed: Dict[str, str]) -> str:
    targets: Dict[str, str] = {}
    for base in reversed(folder_chain(folder)):  # The nearest folder wins
        for old, new in renamed.items():
            targets[posixpath.relpath(old, base or ".")] = posixpath.relpath(new, base or ".")
    if not targets:
        return text
    options = "|".join(re.escape(t) for t in sorted(targets, key=len, reverse=True))

    def swap(match: "re.Match[str]") -> str:
        old = match.group(2)
        # A bare word such as LICENSE is a file reference only when it is marked up as one.
        if "/" not in old and not suffix(old):
            around = text[max(match.start() - 1, 0):match.start()] + text[match.end():match.end() + 1]
            if around not in ("``", "()", '""', "''"):
                return match.group(0)
        return match.group(1) + targets[old]

    return re.sub(rf"(?<![\w/.-])((?:\./)?)({options})(?![\w/-]|\.\w)", swap, text)


def update_code(files: Files, renamed: Dict[str, str], report: Report) -> None:
    """Point quoted file names in scripts, and in the renamed files, at the new names."""
    names: Dict[str, str] = {}
    for old, new in renamed.items():
        if suffix(old):
            names[posixpath.basename(old)] = posixpath.basename(new)
    if not names:
        return
    options = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    quoted = re.compile(rf"(?<![\w.-])({options})(?=[\"'])")
    updated = []
    for rel in files:
        if suffix(rel) in RUNNABLE or rel in renamed.values():
            old_text = decode(files[rel]) or ""
            new_text = quoted.sub(lambda m: names[m.group(1)], old_text)
            if new_text != old_text:
                files[rel] = new_text.encode("utf-8")
                updated.append(rel)
    if updated:
        report.changes.append(f"Updated renamed file names inside {listing(updated)}")


# Checks


def locate(pattern: str, texts: Dict[str, str]) -> List[str]:
    regex = re.compile(pattern)
    return [
        f"{rel}:{number}"
        for rel, text in texts.items()
        for number, line in enumerate(text.split("\n"), 1)
        if regex.search(line)
    ]


def missing_references(texts: Dict[str, str], files: Files) -> List[str]:
    known = set(files)
    for rel in files:
        while posixpath.dirname(rel):
            rel = posixpath.dirname(rel)
            known.add(rel)
    missing: List[str] = []
    for rel, text in texts.items():
        here = posixpath.dirname(rel)
        prose = prose_of(text)
        paths = re.findall(r"\]\(<?([^)#\s>]+)", prose)
        paths += re.findall(r"(?<![\w/.-])((?:scripts|references|assets)/[\w./-]+\.\w+)", prose)
        for path in paths:
            if re.match(r"[a-z][a-z0-9+.-]*:|/", path, re.IGNORECASE) or not re.search(r"\w[./]", path):
                continue  # A URL, a site path, or a stand-in such as [text](url)
            options = {posixpath.normpath(posixpath.join(base, path)) for base in folder_chain(here)}
            entry = f"{path} (in {rel})"
            if not options & known and entry not in missing:
                missing.append(entry)
    return missing


def check(files: Files) -> Report:
    """Validate a package against Gemini's upload rules and look for Claude leftovers."""
    report = Report()
    if "SKILL.md" not in files:
        report.errors.append("SKILL.md is missing from the main folder")
        return report
    text = decode(files["SKILL.md"])
    if text is None:
        report.errors.append("SKILL.md is not UTF-8 text")
        return report
    if len(files["SKILL.md"]) > SKILL_MD_LIMIT:
        report.errors.append("SKILL.md is over 10 MB")
    fields, body, repaired = parse_frontmatter(text)
    if fields is None:
        report.errors.append("SKILL.md does not start with frontmatter between --- lines")
        fields = {}
    elif repaired:
        report.errors.append("The SKILL.md frontmatter is not valid YAML")
    name, description = fields.get("name"), fields.get("description")
    if not isinstance(name, str) or not name or name != kebab(name):
        report.errors.append(f"The name must be kebab-case, up to {NAME_LIMIT} characters: {name!r}")
    elif not name.isascii():
        report.warnings.append(f"The name has non-ASCII letters ({name}). Use --name if Gemini rejects it.")
    if not isinstance(description, str) or not description.strip():
        report.errors.append("The description is missing")
    elif len(description) > DESCRIPTION_LIMIT:
        report.errors.append(f"The description is {len(description)} characters (limit {DESCRIPTION_LIMIT})")
    if not body.strip():
        report.errors.append("SKILL.md has no instructions after the frontmatter")

    if len(files) > FILE_LIMIT:
        report.errors.append(
            f"The skill has {len(files)} files (limit {FILE_LIMIT}). "
            "Leave some out with --exclude, or merge reference files."
        )
    if sum(len(data) for data in files.values()) > TOTAL_LIMIT:
        report.errors.append("The skill is over 100 MB")
    unsupported = [rel for rel in files if suffix(rel) not in SUPPORTED and not is_env(rel)]
    if unsupported:
        report.errors.append(f"Gemini does not support these files: {listing(unsupported)}")
    secrets = [rel for rel in files if is_env(rel)]
    if secrets:
        report.warnings.append(f"May contain secrets, remove before sharing: {listing(secrets)}")

    texts = {"SKILL.md": text}
    for rel, data in files.items():
        content = decode(data) if suffix(rel) in MARKDOWN else None
        if content is not None:
            texts.setdefault(rel, content)
    for label, pattern in LEFTOVERS:
        places = locate(pattern, texts)
        if places:
            report.warnings.append(f"{label}: {listing(places)}")
    missing = missing_references(texts, files)
    if missing:
        report.warnings.append(f"Mentioned but not in the package: {listing(missing)}")
    network = [
        rel
        for rel, data in files.items()
        if suffix(rel) in RUNNABLE and NETWORK_CODE.search(decode(data) or "")
    ]
    if network:
        report.warnings.append(
            f"Scripts that may need the internet, which Gemini blocks: {listing(network)}"
        )
    return report


# Conversion


def sort_files(
    source: Source, exclude: List[str], report: Report
) -> Tuple[Files, Dict[str, str], List[str]]:
    """Return kept files, a map of renamed paths, and content files that were left out."""
    kept: Files = {}
    renamed: Dict[str, str] = {}
    junk: List[str] = []
    excluded: List[str] = []
    dropped: List[str] = []
    for rel, data in sorted(source.files.items()):
        if is_skill_md(rel):
            continue
        if any(fnmatch.fnmatch(rel, pattern) for pattern in exclude):
            excluded.append(rel)
        elif is_junk(rel):
            junk.append(rel)
        elif suffix(rel) in SUPPORTED:
            kept[rel] = data
        elif suffix(rel) not in ARCHIVES and decode(data) is not None:
            target, number = f"{rel}.txt", 2
            while target in source.files:
                target, number = f"{rel}.{number}.txt", number + 1
            kept[target] = data
            renamed[rel] = target
        else:
            dropped.append(rel)
    if renamed:
        report.changes.append(
            f"Added .txt to {len(renamed)} unsupported text file(s): {listing(list(renamed))}"
        )
    if junk:
        report.changes.append(f"Left out {len(junk)} hidden, cache or .env file(s): {listing(junk)}")
    if excluded:
        report.changes.append(f"Left out {len(excluded)} file(s) matching --exclude: {listing(excluded)}")
    if dropped:
        report.warnings.append(f"Removed {len(dropped)} file(s) Gemini cannot take: {listing(dropped)}")
    if source.links:
        report.warnings.append(f"Skipped symbolic links: {listing(source.links)}")
    return kept, renamed, excluded + dropped


def convert(
    source: Source, name: Optional[str] = None, exclude: Optional[List[str]] = None
) -> Tuple[str, Files, Report]:
    report = Report()
    entry = next((rel for rel in source.files if is_skill_md(rel)), None)
    if entry is None:
        raise GeminifyError("no SKILL.md found")
    text = decode(source.files[entry])
    if text is None:
        raise GeminifyError(f"{entry} in {source.fallback_name} is not UTF-8 text")
    if entry != "SKILL.md":
        report.changes.append(f"Renamed {entry} to SKILL.md")

    fields, body, repaired = parse_frontmatter(text.lstrip())
    if fields is None:
        fields = {}
        report.changes.append("Added the missing frontmatter")
    if repaired:
        report.warnings.append(
            "The frontmatter was not valid YAML and was repaired. Check the name and description."
        )

    original_name = name or flatten(fields.get("name")) or source.fallback_name
    new_name = kebab(original_name)
    if not new_name:
        raise GeminifyError(f"cannot make a valid name from {original_name!r}; pass --name")
    if new_name != original_name:
        report.changes.append(f"Changed the name from {original_name!r} to {new_name!r}")

    files, renamed, gone = sort_files(source, exclude or [], report)

    if body.strip():
        description, body = build_description(fields, body, report)
    else:
        description = flatten(fields.get("description"))
    body = convert_arguments(body, fields, report)
    body = convert_paths(body, source.files)
    body = convert_injections(body, files, report)
    body = update_references(body, "", renamed)
    for rel in files:
        old = decode(files[rel]) if suffix(rel) in MARKDOWN else None
        if old is not None:
            new = convert_paths(old, source.files)
            new = update_references(new, posixpath.dirname(rel), renamed)
            if new != old:
                files[rel] = new.encode("utf-8")

    removed = [key for key in fields if key not in KEPT_FIELDS]
    if removed:
        report.changes.append(f"Removed frontmatter Gemini does not use: {', '.join(removed)}")
    for key, meaning in LOST_BEHAVIOR.items():
        if fields.get(key):
            report.warnings.append(f"The original skill set {key}: {meaning}")
    if fields.get("compatibility"):
        report.warnings.append(f"Stated requirements: {flatten(fields['compatibility'])}")
    has_license = any(re.match(r"(?i)licen[cs]e|copying", posixpath.basename(rel)) for rel in files)
    if fields.get("license") and not has_license:
        notice = f"License stated in the original SKILL.md: {flatten(fields['license'])}\n"
        files["SKILL-LICENSE.txt"] = notice.encode("utf-8")
        report.changes.append("Moved the license field to SKILL-LICENSE.txt")

    update_code(files, renamed, report)
    unavailable = sorted({posixpath.basename(rel) for rel in [*renamed, *gone] if suffix(rel)})
    extensions = sorted({suffix(rel) for rel in renamed if suffix(rel)})
    for rel in files:
        if suffix(rel) in RUNNABLE:
            script = decode(files[rel]) or ""
            hits = [n for n in unavailable if re.search(rf"(?<![\w.-]){re.escape(n)}(?!\w|\.\w)", script)]
            hits += [f"*{e}" for e in extensions if re.search(rf"[\"'*]{re.escape(e)}[\"']", script)]
            if hits:
                report.warnings.append(
                    f"{rel} uses files that were renamed or removed: {listing(hits)}"
                )

    content = dump_frontmatter(new_name, description) + "\n" + body.strip() + "\n"
    result: Files = {"SKILL.md": content.encode("utf-8"), **files}
    checked = check(result)
    report.warnings += checked.warnings
    report.errors += checked.errors
    return new_name, result, report


# Writing


def zip_bytes(files: Files) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for rel, data in files.items():
            info = zipfile.ZipInfo(rel, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def write(
    out: Path, name: str, files: Files, original: Optional[Path], force: bool, with_zip: bool
) -> Tuple[Path, Optional[Path]]:
    folder, archive = out / name, out / f"{name}.zip"
    if original:
        source, target = original.resolve(), folder.resolve()
        if source in (target, archive.resolve()) or target in source.parents:
            raise GeminifyError(f"the output would replace the original at {original}; choose another folder with -o")
    existing = [p for p in (folder, archive) if p.exists()]
    if existing and not force:
        raise GeminifyError(f"{existing[0]} already exists; use --force to replace it")
    if folder.exists():
        if is_link(folder) or not has_skill_md(folder):
            raise GeminifyError(f"{folder} is not a skill folder, so it was not replaced")
        shutil.rmtree(folder)
    if archive.exists():
        archive.unlink()
    for rel, data in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if not with_zip:
        return folder, None
    archive.write_bytes(zip_bytes(files))
    return folder, archive


# Command line


def show(title: str, report: Report) -> None:
    print(title)
    for heading, lines in (
        ("Changed", report.changes),
        ("Review before uploading", report.warnings),
        ("Errors that block the upload", report.errors),
    ):
        if lines:
            print(f"  {heading}")
            for line in lines:
                print(f"    - {line}")


def run_convert(args: argparse.Namespace) -> int:
    if args.name and args.all:
        raise GeminifyError("--name works with a single skill, not with --all")
    out = Path(args.output).expanduser()
    original = None if parse_github(args.input) else Path(args.input).expanduser()
    failed = False
    done = set()
    for source in load(args.input, args.all, out.resolve()):
        try:
            name, files, report = convert(source, args.name, args.exclude)
            if name in done:
                raise GeminifyError(f"another skill is already named {name}; convert this one alone with --name")
            folder, archive = write(out, name, files, original, args.force, not report.errors)
        except GeminifyError as exc:
            if not args.all:
                raise
            print(f"{source.fallback_name}\n  Skipped: {exc}\n")
            failed = True
            continue
        done.add(name)
        show(name, report)
        print(f"  Folder: {folder}")
        if archive:
            print(f"  Zip:    {archive}")
        else:
            print("  Zip:    not created. Fix the errors in the folder, then run the pack command on it.")
            failed = True
        print()
    return int(failed)


def read_package(path: Path) -> Files:
    if path.is_dir():
        return read_folder(path).files
    if not path.is_file():
        raise GeminifyError(f"no such file or folder: {path}")
    sources = read_archive(path)
    with zipfile.ZipFile(path) as archive:
        at_root = "SKILL.md" in archive.namelist()
    return sources[0].files if at_root else {}


def run_check(args: argparse.Namespace) -> int:
    path = Path(args.input).expanduser()
    report = check(read_package(path))
    show(str(path), report)
    print("  Not ready to upload" if report.errors else "  Meets Gemini's documented upload rules")
    return int(bool(report.errors))


def run_pack(args: argparse.Namespace) -> int:
    folder = Path(args.input).expanduser()
    if not folder.is_dir():
        raise GeminifyError(f"not a folder: {folder}")
    folder = folder.resolve()
    files = read_folder(folder).files
    report = check(files)
    show(str(folder), report)
    if report.errors:
        print("  Zip:    not created")
        return 1
    archive = folder.parent / f"{folder.name}.zip"
    archive.write_bytes(zip_bytes(files))
    print(f"  Zip:    {archive}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="geminify", description="Convert Claude skills into skills the Gemini web app accepts."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("convert", help="convert a skill folder, SKILL.md, .skill, .zip or GitHub link")
    command.add_argument("input", help="skill folder, SKILL.md, .skill, .zip or GitHub link")
    command.add_argument("-o", "--output", default="gemini-skills", help="output folder (default: gemini-skills)")
    command.add_argument("--name", help="use this skill name instead of the original")
    command.add_argument("--all", action="store_true", help="convert every skill found in the input")
    command.add_argument(
        "--exclude", action="append", default=[], metavar="GLOB", help="leave out matching files; repeatable"
    )
    command.add_argument("--force", action="store_true", help="replace an earlier conversion")
    command.set_defaults(run=run_convert)

    command = commands.add_parser("check", help="check a converted folder or zip against Gemini's rules")
    command.add_argument("input", help="converted folder or .zip")
    command.set_defaults(run=run_check)

    command = commands.add_parser("pack", help="check a folder, then zip it, replacing the old zip")
    command.add_argument("input", help="converted folder")
    command.set_defaults(run=run_pack)

    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return args.run(args)
    except (GeminifyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
