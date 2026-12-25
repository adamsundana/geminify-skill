---
name: geminify-skill
description: Converts Claude skills (SKILL.md folders, .skill or .zip files, GitHub links) into skills the Gemini web app accepts, then rewrites Claude-only instructions so they work in Gemini. Use when the user wants to convert, port, migrate or upload a Claude skill to Gemini, or fix a skill that Gemini refuses to upload.
license: MIT
---

# Geminify a skill

A script handles the file format. You handle the meaning: instructions that assume Claude's tools have to be rewritten by someone who understands them.

## 1. Convert

Run the script from this skill's folder. Use the full path if you are working elsewhere.

```sh
uv run scripts/geminify.py convert <path-to-skill> -o <output-folder>
```

Without `uv`, run `python -m pip install PyYAML` once and replace `uv run` with `python`.

- The input can be a skill folder, a `SKILL.md`, a `.skill`, a `.zip` or a link to a public GitHub repository or a folder in it. The original is never changed.
- If the script lists several skills, ask the user which one they want, or add `--all`.
- If the output already exists, ask before using `--force`. It deletes earlier edits.

## 2. Judge whether the skill fits Gemini

Read the converted `SKILL.md` and the script's report. Tell the user before rewriting if the skill's main job needs something Gemini cannot do:

- run commands, or read and edit files, on the user's computer
- reach the internet or an API from a script
- use an MCP server or start subagents

Some of these skills still have a useful core. A deploy skill cannot deploy from Gemini, but it can still produce a release checklist. Offer that and let the user decide.

## 3. Rewrite what is left

Edit only the converted folder. Read [references/rewriting.md](references/rewriting.md), then go through each item under "Review before uploading".

- Keep the author's rules, examples, tone and language. Change only what does not work in Gemini.
- Change "Claude" when it means the assistant. Keep it when it is the topic, such as a product name or an API.
- A warning can be a false alarm. Read the line before changing it.
- Do not claim that Gemini has a feature unless the user or Google's documentation confirms it.

If the script reports more than 100 files, merge related reference files or rerun with `--exclude`. Ask the user before leaving out content.

## 4. Check and zip

```sh
uv run scripts/geminify.py pack <output-folder>/<skill-name>
```

This checks the folder again and replaces the zip. Fix every error. Warnings that you reviewed and kept on purpose can stay.

## 5. Report

Tell the user:

- where the zip is
- what you rewrote, and what no longer works in Gemini
- how to upload it: at gemini.google.com, open **Customize**, then **Skills**, then **Create**, then **Upload**
- to try it in Gemini with one real request, because the script checks the upload rules and not how well Gemini follows the skill
