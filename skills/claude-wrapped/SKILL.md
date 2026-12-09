---
name: claude-wrapped
description: Generate a "Claude Wrapped" year-in-review from the user's local Claude Code history - an animated, story-style HTML page (prompts, streaks, peak hours, tokens, top projects, tools, languages, models, fun facts, a coding personality and a shareable poster). Use when the user asks for Claude Wrapped, a year in review, a recap or stats of their Claude Code usage, "how much did I use Claude", or a shareable summary card.
---

# Claude Wrapped

Builds a self-contained, animated HTML page from the session transcripts Claude Code keeps on
disk. Everything runs locally with the Python standard library: no network, no installs, no data
leaves the machine.

## Run it

The script is `scripts/wrapped.py` next to this file. Use whichever Python launcher exists
(`python3` on macOS/Linux, `python` or `py` on Windows; Python 3.8+).

```bash
python3 <skill-dir>/scripts/wrapped.py            # this calendar year, opens the page
```

Pick the period from what the user asked for:

| User asks for | Flags |
|---|---|
| this year / "my wrapped" | *(none)* |
| a specific year | `--year 2025` |
| last month, last 90 days | `--days 30`, `--days 90` |
| everything | `--all` |
| something to post or share | add `--redact` (project names become "Project A..", prompt words are dropped) |

Other flags: `--out <file.html>` (default `~/claude-wrapped-<period>.html`), `--json <file>` to also
dump the raw stats, `--no-open` to skip opening a browser, `--demo` to write the page with made-up
sample data.

Run it in the foreground; it normally takes a few seconds, up to a minute for many gigabytes of
history. It prints the output path and a one-line summary.

## After it runs

1. Tell the user where the page is and that it opened in their browser (tap or arrow keys to
   advance, hold or Space to pause; the last slide has **Save image** for a 1080x1920 poster).
2. Give a short, fun recap from the printed summary or the `--json` output: total prompts, active
   days and longest streak, peak hour, top project, top tool, tokens written, and the personality.
3. If the page says tool and token detail starts later than the period (Claude Code deletes old
   transcripts after `cleanupPeriodDays`, 30 days by default), explain why and suggest raising
   `cleanupPeriodDays` in `~/.claude/settings.json` so next year's Wrapped is complete. Only change
   the setting if the user asks.
4. Before the user shares it publicly, offer the `--redact` version. Tool names, including MCP
   server names, still appear in redacted pages.

## What it reads

- `~/.claude/projects/**/*.jsonl` (and `$CLAUDE_CONFIG_DIR/projects` if set): prompts, replies,
  token usage, tool calls, file edits, compactions, pull-request links.
- `~/.claude/history.jsonl`: prompts from older sessions whose transcripts were already cleaned up.

Prompts are counted from the user's own turns (tool results, system notes and slash-command output
are excluded). Tokens come from each reply's usage, counted once per message. "Hours together" adds
up the gaps between events in a session, capping idle gaps at 15 minutes.

## Troubleshooting

- **"No Claude Code activity found"**: the period has no transcripts. Try `--all` or `--days 365`.
- **Data folder elsewhere**: set `CLAUDE_CONFIG_DIR` to the folder that contains `projects/`.
- **Page looks static**: the user has reduced motion enabled; the page shows final states instead
  of animating, by design.
