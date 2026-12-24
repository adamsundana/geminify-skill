# Rewriting Claude instructions for Gemini

## Common replacements

| In the Claude skill | In the Gemini skill |
| - | - |
| "Use the Read tool to open `guide.md`" | "Read `guide.md`" |
| "Use AskUserQuestion to get the audience" | "Ask the user who the audience is, then wait for the answer" |
| "Use WebSearch to find recent figures" | "Search the web for recent figures. If you cannot, ask the user for a source" |
| "Track progress with TodoWrite" | "Copy this checklist and mark each step as you finish it" |
| "Launch three subagents to review the draft" | "Review the draft three times, once for each of these concerns: ..." |
| "Run `git diff` and summarize it" | "Ask the user to paste the diff, then summarize it" |
| "Save the result to `report.md`" | "Give the user the finished report" |
| "Follow the rules in CLAUDE.md" | Copy the rules that matter into the skill, or ask the user for them |
| "Run `/other-skill` first" | Include the needed steps, or name the other skill if the user has converted it too |
| "Fetch the ticket with the Jira MCP server" | "Ask the user to paste the ticket" |

## Scripts

Gemini accepts `.py`, `.sh` and `.js` files, and blocks scripts that need the internet.

- Keep scripts that only process local input.
- A script that downloads data cannot work. Ask the user for the data, or bundle a copy if its license allows that.
- Google does not list which packages are installed. Where a script needs one, add a fallback: "If the script fails, do the same steps yourself."
- Files with an added `.txt` ending, such as `schema.sql.txt`, can be read but not run directly.

## Name and description

Gemini reads only the name and description when it decides whether to use a skill.

- Start with what the skill does, in the third person: "Drafts release notes from a list of changes."
- Follow with "Use when ..." and the situations or words a user would type.
- Stay within 1,024 characters.
- Google suggests names that start with a verb, such as `draft-release-notes`. Renaming is optional, so ask the user first.

## Before you finish

- Every file the instructions mention is in the folder.
- No step depends on a tool, path or command that only exists in Claude.
- The skill says what to do when information is missing.
- The instructions still produce the result the original author wanted.

Sources: [upload rules](https://support.google.com/gemini/answer/18977944), [supported files](https://support.google.com/gemini/answer/17094296), [writing advice](https://support.google.com/gemini/answer/17102773).
