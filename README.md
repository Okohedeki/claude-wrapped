# Claude Wrapped

Your year with Claude Code, as an animated story you tap through: prompts, streaks, the hour you
do your best work, tokens written, top projects, tools, languages and models, a few numbers you
didn't ask for, a coding personality, and a poster you can save as an image.

It's built from the session history Claude Code already keeps on your machine. One Python script,
standard library only, no network calls. The output is a single self-contained HTML file.

## What's in it

| Slide | Shows |
|---|---|
| Intro | Every prompt you sent as a dot in a year-long spiral (day by angle, hour by radius) |
| Prompts | Prompts, sessions and hours spent working with Claude |
| Calendar | Active days, longest streak, biggest day |
| Clock | Your activity by hour and your peak hour |
| Tokens | Tokens Claude wrote for you, and how much context it re-read |
| Projects | Top 5 projects by time spent |
| Tools | Most-used tools and your favorite shell command |
| Code | Lines written, files touched, languages |
| Models | Which models did the writing |
| Small print | Interruptions, compactions, subagents, pull requests, web searches |
| Words | Your most-typed words |
| Personality | An archetype from your hours and tool mix, compared with a typical mix |
| Poster | A summary card with **Save image** (1080x1920 PNG) |

Tap the right side (or press →) to advance, the left side (←) to go back, hold or press Space to
pause. Reduced-motion settings are respected.

## Install

### As a Claude Code plugin

```text
/plugin marketplace add <owner>/claude-wrapped
/plugin install claude-wrapped@claude-wrapped
```

Then ask Claude: *"make my Claude Wrapped"*.

### As a personal skill

Copy `skills/claude-wrapped` into your skills folder.

macOS / Linux:

```bash
git clone https://github.com/<owner>/claude-wrapped.git
mkdir -p ~/.claude/skills
cp -r claude-wrapped/skills/claude-wrapped ~/.claude/skills/
```

Windows (PowerShell):

```powershell
git clone https://github.com/<owner>/claude-wrapped.git
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item -Recurse claude-wrapped\skills\claude-wrapped "$HOME\.claude\skills\"
```

### Without Claude

The script runs on its own with Python 3.8+ on Windows, macOS and Linux:

```bash
python3 skills/claude-wrapped/scripts/wrapped.py          # this year (use `python` on Windows)
python3 skills/claude-wrapped/scripts/wrapped.py --year 2025
python3 skills/claude-wrapped/scripts/wrapped.py --days 90
python3 skills/claude-wrapped/scripts/wrapped.py --all
python3 skills/claude-wrapped/scripts/wrapped.py --redact  # hide project names and prompt words
python3 skills/claude-wrapped/scripts/wrapped.py --demo    # sample data, to preview the page
```

The page is written to `~/claude-wrapped-<period>.html` (change it with `--out`) and opened in
your browser. `--json stats.json` also saves the raw numbers.

## Where the data comes from

- `~/.claude/projects/**/*.jsonl`: session transcripts (prompts, replies, token usage, tool calls,
  edits). Set `CLAUDE_CONFIG_DIR` if yours live elsewhere.
- `~/.claude/history.jsonl`: prompt history, used for older sessions whose transcripts are gone.

Claude Code deletes transcripts older than `cleanupPeriodDays` (30 days by default). When that
happens the page still counts your older prompts from the history file, and notes the date its
tool and token details start. To keep a full year for next time, raise the setting in
`~/.claude/settings.json`:

```json
{ "cleanupPeriodDays": 400 }
```

## Privacy

Nothing is uploaded. The generated page embeds your stats, including project folder names and
your most-typed words, so check it before sharing, or generate it with `--redact`. Tool names,
including MCP server names, are kept in redacted pages.

## Customizing

All the visuals live in `skills/claude-wrapped/assets/template.html`. Open it directly in a browser
to see it with sample data. Each slide is one entry in the `SLIDES` list with an `html()` and an
optional canvas `scene()`. `?slide=4&t=6` jumps to slide 4 with its animation finished, which is
handy for screenshots.

## License

MIT
