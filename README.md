# geminify-skill

Convert Claude skills (`SKILL.md`) into clean, ready-to-use Gemini Web App skills.

Claude and Gemini both use `SKILL.md`, but Gemini refuses uploads that contain unsupported files, invalid frontmatter or more than 100 files. Many Claude skills also use syntax that only Claude Code understands. This repo has two tools for that:

- `geminify`, a command that fixes the format, checks Google's upload rules and creates a zip.
- An agent skill that runs the command, then rewrites the instructions that depend on Claude's tools.

This is an independent project. It is not affiliated with Google or Anthropic.

## Convert in the browser

Open **https://adamsundana.github.io/geminify-skill/**, paste a GitHub link and download the zip. Nothing to install. The page can also open a `.zip` or `.skill` file, and it prepares a prompt you can give to Gemini to rewrite the parts that depend on Claude's tools.

The conversion runs in your browser with [Pyodide](https://pyodide.org), using the same script as the command below.

## Convert on the command line

With [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git installed, nothing else needs setting up:

```sh
uvx --from git+https://github.com/adamsundana/geminify-skill geminify convert path/to/my-skill
```

Or install it with pip (Python 3.9 or later):

```sh
pip install git+https://github.com/adamsundana/geminify-skill
geminify convert path/to/my-skill
```

The input can be a skill folder, a `SKILL.md` file, a `.skill` file, a `.zip` or a link to a public GitHub repository:

```sh
geminify convert https://github.com/owner/repo
geminify convert https://github.com/owner/repo/tree/main/skills/my-skill
```

If a repository holds several skills, the command lists a link to each one. Pick one, or add `--all`. For a private repository, use **Code > Download ZIP** on GitHub and convert that file.

Your original stays unchanged. The result goes to `gemini-skills/`:

```text
gemini-skills/
├── my-skill/       edit this if the report asks for a review
└── my-skill.zip    upload this
```

If you edit the folder, check it and rebuild the zip:

```sh
geminify pack gemini-skills/my-skill
```

## Upload it to Gemini

1. Open [gemini.google.com](https://gemini.google.com) and click **Customize**, then **Skills**.
2. Click **Create**, then **Upload**, and choose the zip.
3. Review the skill and click **Create**.

Try it with a real request afterwards. The tool checks the upload rules, but it cannot tell how well Gemini follows the instructions.

## Rewrite with an agent

The command does not rewrite prose. It lists the lines that mention things such as subagents, MCP servers or `git` commands, and an agent can take it from there.

Copy [`skills/geminify-skill`](skills/geminify-skill) into `~/.claude/skills/`, then ask Claude Code:

```text
Convert the skill in ./my-skill for Gemini
```

## What changes

| Claude skill | Gemini skill |
| - | - |
| Name with capitals, spaces or underscores | kebab-case, up to 64 characters |
| Description over 1,024 characters | Shortened, with the full text kept in the instructions |
| `when_to_use` | Merged into the description |
| `allowed-tools`, `model`, `hooks` and other fields | Removed, with a warning when behavior is lost |
| `$ARGUMENTS`, `$0`, `$name` | Placeholders such as `[USER_INPUT]`, with a note to ask if one is missing |
| `` !`git diff` `` (runs before Claude reads the skill) | A step that asks the user for the output |
| `${CLAUDE_SKILL_DIR}/scripts/a.py` | `scripts/a.py` |
| Unsupported text files such as `.ts`, `.sql`, `.xsd` | Renamed to `.ts.txt` and so on, with references updated |
| Fonts, archives, audio, video and other binaries | Removed and listed in the report |
| Hidden files, caches and `.env` files | Left out |

The accepted file types come from [Google's help page](https://support.google.com/gemini/answer/17094296). It lists more types than the upload dialog, which names only PDF, CSV, PY, TXT and MD.

## Limits

Some skills cannot work in Gemini, even after a clean upload. Gemini blocks scripts that need the internet, and an uploaded skill cannot run commands on your computer. Skills built around those need a different approach, or should stay in Claude.

The warnings come from text patterns, so expect a few false alarms and read each line before you change it.

Converting a skill does not change its license. Check that you may modify and share it before you publish the result. Upload only skills you trust.

## Options

| Command | What it does |
| - | - |
| `geminify convert <input>` | Convert a skill and create the zip |
| `geminify check <folder or zip>` | Check a skill without changing it |
| `geminify pack <folder>` | Check a converted folder and rebuild its zip |

| Option for `convert` | What it does |
| - | - |
| `-o`, `--output` | Output folder (default: `gemini-skills`) |
| `--name` | Set the skill name |
| `--all` | Convert every skill found in the input |
| `--exclude GLOB` | Leave out matching files. Can be repeated |
| `--force` | Replace an earlier conversion, including your edits to it |

The exit code is `0` when the result meets the upload rules, `1` when something blocks the upload, and `2` when the command could not run.

## Development

```sh
uv run pytest
```

To try the web page locally:

```sh
uv run python web/build.py
python -m http.server -d _site
```

Pushing to `main` publishes it. This needs **Settings > Pages > Source** set to **GitHub Actions** once.

If Google changes its rules, the limits and file types are at the top of [`geminify.py`](skills/geminify-skill/scripts/geminify.py). Bug reports are most useful with the `SKILL.md` that failed and the message Gemini showed.

## License

[MIT](LICENSE)
