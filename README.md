# Claude Wrapped

Your year with Claude Code, as an animated story you tap through. Guess your prompt count, meet
your top projects as trading cards, flip through your languages like records, see how much each prompt set
Claude to work on, and finish with an itemized receipt you can save as an image, all to a soundtrack
the page composes as you go.

It's built from the session history Claude Code already keeps on your machine. One Python script,
standard library only, no network calls. The output is a single self-contained HTML file. When you
run it through Claude, Claude reads your stats and writes the personal bits: your year's book title,
its chapter names and a few lines along the way.

## What's in it

| Slide | Shows |
|---|---|
| Intro | Every prompt you sent as a dot in a year-long spiral (day by angle, hour by radius) |
| First prompt | The first thing you asked Claude this year, typed back to you |
| Prompts | Guess how many you sent, then see the real number |
| Calendar | Active days, longest streak, biggest day |
| Clock | Your activity by hour and your peak hour |
| Relationship status | You and Claude: going steady, long-distance, it's complicated... |
| Kinds of work | What you used Claude for (building, debugging, design...) and how it shifted month to month |
| Top sessions | Quiz: which session was your longest? Then the top 5 |
| Project cards | Your top 5 projects as trading cards, with rarity and a monthly sparkline |
| Language crate | Lines written, then flip through your languages like records |
| Tools | Most-used tools and your favorite shell command |
| Toolkit | Skills, MCP servers, slash commands and subagents you reached for |
| Tokens | Tokens Claude wrote for you, and how much context it re-read |
| Reading list | The sites Claude read most for you, on a bookshelf |
| Models | Which models did the writing |
| Month by month | Your main project each month, and how this year compares with last |
| The hand-off | How many tool calls each prompt set off, what they were, and whether you let go more over the year |
| Small print | Interruptions, compactions, subagents, pull requests, web searches |
| Words | Your most-typed words |
| Your year as a book | A title and a chapter for each month; tap a chapter to read what that month was about |
| Working style | An archetype from your hours and tool mix, on a radar against a typical mix |
| Receipt | Your year itemized on a printed slip, with a barcode of your weeks and **Save image** (1080x1920 PNG) |

## Sound

The page makes its own music with the Web Audio API: no audio files, no downloads. The key and tempo
come from your stats, and the track follows the story. It stays soft on quiet slides, builds on the
big reveals, ticks like a clock while you answer a quiz, chimes when you answer, and quiets down while
paused. Music starts with your first tap; the sound icon next to the year (or the M key) mutes it,
and the page remembers your choice.

To play a track of your own instead, pass `--music`; the file is embedded in the page:

```bash
python3 skills/claude-wrapped/scripts/wrapped.py --music ~/Music/my-song.mp3
```

## Controls

Slides marked with a **Receipt** button open a printed, month-by-month breakdown. Tap the right side
(or press →) to advance, the left side (←) to go back, hold or press Space to pause, M to mute. Reduced-motion
settings are respected.

## Install

### As a Claude Code plugin

```text
/plugin marketplace add Okohedeki/claude-wrapped
/plugin install claude-wrapped@claude-wrapped
```

Then ask Claude: *"make my Claude Wrapped"*. Claude collects your stats, writes the copy, and
opens the page.

### As a personal skill

Copy `skills/claude-wrapped` into your skills folder.

macOS / Linux:

```bash
git clone https://github.com/Okohedeki/claude-wrapped.git
mkdir -p ~/.claude/skills
cp -r claude-wrapped/skills/claude-wrapped ~/.claude/skills/
```

Windows (PowerShell):

```powershell
git clone https://github.com/Okohedeki/claude-wrapped.git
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
your browser, using built-in wording. To write your own, save the stats, write an extras file and
build from both:

```bash
python3 skills/claude-wrapped/scripts/wrapped.py --json stats.json --no-open
python3 skills/claude-wrapped/scripts/wrapped.py --from-json stats.json --extras extras.json
```

`extras.json` can set `bookTitle`, `bookSubtitle`, `chapters`, `relationshipLine`, `personaLine`,
`firstPromptNote`, `handoffNote` and `closingLine`. For example:

```json
{ "bookTitle": "The Long Refactor", "chapters": [{ "month": "2026-03", "title": "Spring cleaning",
  "summary": "Old modules out, tests in, and a build that finally ran in under a minute." }] }
```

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

Nothing is uploaded. The generated page embeds your stats, including project folder names, session
titles, your first prompt, the sites Claude read and your most-typed words, so check it before
sharing, or generate it with `--redact`. Tool names, including MCP server and skill names, are kept
in redacted pages. The stats file written with `--json` also holds a few prompt openers per month
for writing chapter summaries; they are never copied into the page.

## Customizing

All the visuals live in `skills/claude-wrapped/assets/template.html`. Open it directly in a browser
to see it with sample data. Each slide is one entry in the `SLIDES` list with an `html()`, an
optional canvas `scene()`, and optional `ask` (a question shown first) and `receipt` (a breakdown)
fields; `ORDER` sets the running order. `?slide=cards&t=6` jumps to a slide by number or id with its
animation finished, which is handy for screenshots.

## License

MIT
