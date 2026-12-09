---
name: claude-wrapped
description: Generate a "Claude Wrapped" year-in-review from the user's local Claude Code history - an animated, story-style HTML page with guessing games, project trading cards, a language record crate, a month-by-month timeline, how much work each prompt handed off, a relationship status, the year as a book with chapters you can open, tap-in receipts, a generated soundtrack and a shareable receipt image. Use when the user asks for Claude Wrapped, a year in review, a recap or stats of their Claude Code usage, "how much did I use Claude", or a shareable summary card.
---

# Claude Wrapped

Builds a self-contained, animated HTML page from the session transcripts Claude Code keeps on
disk. Everything runs locally with the Python standard library: no network, no installs, no data
leaves the machine.

The page works without you, using built-in wording. Your part is to make it personal: read the
stats and write the book title, chapter names and a few lines in between (step 2 below).

## Run it

The script is `scripts/wrapped.py` next to this file. Use whichever Python launcher exists
(`python3` on macOS/Linux, `python` or `py` on Windows; Python 3.8+). Run each step in the
foreground; scanning takes a few seconds, up to a minute for many gigabytes of history.

**1. Collect the stats.** Write them to a temporary folder, not the user's project:

```bash
python3 <skill-dir>/scripts/wrapped.py --json <tmp>/wrapped-stats.json --no-open --quiet
```

Pick the period from what the user asked for and pass the same flags in step 3:

| User asks for | Flags |
|---|---|
| this year / "my wrapped" | *(none)* |
| a specific year | `--year 2025` |
| last month, last 90 days | `--days 30`, `--days 90` |
| everything | `--all` |
| something to post or share | add `--redact` (project names become "Project A..", session titles, sites and prompt words are dropped) |

**2. Write the copy.** Read `wrapped-stats.json` and write `<tmp>/wrapped-extras.json` with any of
these keys (all optional; anything left out keeps the built-in wording):

| Key | What to write | Based on |
|---|---|---|
| `bookTitle` | The year as a book title, 2 to 6 words | the whole year |
| `bookSubtitle` | One short line under the title | `book.subtitle` |
| `chapters` | `[{"month": "2026-03", "title": "...", "summary": "..."}]`: per month, a 2 to 5 word title and a one or two sentence summary of what the month was about | `eras` (projects, sessions, genres, busiest day, `samples`), `book.chapters` |
| `relationshipLine` | One sentence about the status | `relationship` |
| `personaLine` | One sentence for the working-style slide | `persona` |
| `firstPromptNote` | A sentence about the first prompt, looking back | `firstPrompt` |
| `handoffNote` | A sentence about how much each prompt handed off | `handoff` |
| `closingLine` | A short send-off, printed at the foot of the summary receipt | the whole year |

Each month in `eras` lists its top projects, longest sessions, busiest day and a few `samples`
(the opening prompts of its longest sessions). Use them to say what the month was actually about in
the chapter summaries (up to about 40 words each); the samples themselves never appear on the page.

Keep it warm and specific, under about 20 words a line, and grounded in the numbers. Tease, never
judge. Don't invent facts the stats don't show. With `--redact`, don't use project names, session
titles or prompt text in the copy: the point of redacting is that none of it appears on the page.

**3. Build the page** from the saved stats and your copy, then open it:

```bash
python3 <skill-dir>/scripts/wrapped.py --from-json <tmp>/wrapped-stats.json --extras <tmp>/wrapped-extras.json
```

Other flags: `--music <file>` to play the user's own audio file (mp3, m4a, ogg, wav, flac; up to
30 MB, embedded in the page) instead of the generated soundtrack, `--out <file.html>` (default
`~/claude-wrapped-<period>.html`), `--no-open` to skip
opening a browser, `--demo` to write the page with made-up sample data. Running the script once with
no flags does all three steps with the built-in wording.

## After it runs

1. Tell the user where the page is and that it opened in their browser. Tap or use the arrow keys
   to advance, hold or press Space to pause. Some slides ask a question first (1 to 4 on the
   keyboard). Music starts with the first tap; the sound icon next to the year or the M key mutes
   it. Slides with a **Receipt** button show a month-by-month breakdown. The last slide has
   **Save image** for a 1080x1920 receipt.
2. Give a short, fun recap: total prompts, longest streak, peak hour, top project and session,
   moves per prompt, relationship status and the working style.
3. If the page says tool and token detail starts later than the period (Claude Code deletes old
   transcripts after `cleanupPeriodDays`, 30 days by default), explain why and suggest raising
   `cleanupPeriodDays` in `~/.claude/settings.json` so next year's Wrapped is complete. Only change
   the setting if the user asks.
4. Before the user shares it publicly, offer the `--redact` version. Tool names, including MCP
   server and skill names, still appear in redacted pages.

## What it reads

- `~/.claude/projects/**/*.jsonl` (and `$CLAUDE_CONFIG_DIR/projects` if set): prompts, replies,
  token usage, tool calls, file edits, compactions, pull-request links, session titles.
- `~/.claude/history.jsonl`: prompts from older sessions whose transcripts were already cleaned up,
  and last year's prompt count for comparison.

Prompts are counted from the user's own turns (tool results, system notes and slash-command output
are excluded). Tokens come from each reply's usage, counted once per message. "Hours together" adds
up the gaps between events in a session, capping idle gaps at 15 minutes. Kinds of work come from
prompt keywords and the tools each session used. The hand-off divides tool calls by prompts; a
session that spans both halves of the period has its calls shared out over its prompts.

## Troubleshooting

- **"No Claude Code activity found"**: the period has no transcripts. Try `--all` or `--days 365`.
- **Data folder elsewhere**: set `CLAUDE_CONFIG_DIR` to the folder that contains `projects/`.
- **Page looks static**: the user has reduced motion enabled; the page shows final states instead
  of animating, by design.
- **A slide is missing**: slides without enough data are skipped (for example eras need three
  active months, the reading list needs three sites).
