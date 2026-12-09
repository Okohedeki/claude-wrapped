#!/usr/bin/env python3
"""Claude Wrapped: turn your local Claude Code history into an animated year-in-review page.

Reads the session transcripts Claude Code keeps on disk (~/.claude/projects/**/*.jsonl),
computes stats for a period, and writes one self-contained HTML file. Nothing leaves your
machine: no network calls, no dependencies beyond the Python 3.8+ standard library.

    python wrapped.py                  # this year, opens the page when done
    python wrapped.py --year 2025
    python wrapped.py --days 90        # the last 90 days
    python wrapped.py --all            # everything on disk
    python wrapped.py --redact         # hide project names and your words (for sharing)
    python wrapped.py --demo           # sample data, to preview the page
"""
from __future__ import annotations

import argparse
import base64
import collections
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import sys
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "assets" / "template.html"

EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob", "LS", "LSP"}
SHELL_TOOLS = {"Bash", "PowerShell", "BashOutput", "KillShell", "Monitor"}
AGENT_TOOLS = {"Agent", "Task", "Workflow", "SendMessage"}
WEB_TOOLS = {"WebSearch", "WebFetch"}
BROWSER_SERVERS = ("browser", "chrome", "playwright", "puppeteer", "computer-use", "computer_use")
PLUMBING = {"ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput",
            "EnterPlanMode", "ExitPlanMode", "ScheduleWakeup", "ListMcpResourcesTool", "ReadMcpResourceTool"}
PLAN_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate", "EnterPlanMode", "ExitPlanMode"}

EXT_LANG = {
    "py": "Python", "ipynb": "Python", "js": "JavaScript", "mjs": "JavaScript", "cjs": "JavaScript",
    "jsx": "JavaScript", "ts": "TypeScript", "tsx": "TypeScript", "mts": "TypeScript",
    "html": "HTML", "htm": "HTML", "css": "CSS", "scss": "CSS", "sass": "CSS", "less": "CSS",
    "md": "Markdown", "mdx": "Markdown", "rst": "Docs", "txt": "Text", "json": "JSON",
    "jsonc": "JSON", "jsonl": "JSON", "yaml": "YAML", "yml": "YAML", "toml": "TOML",
    "ini": "Config", "cfg": "Config", "env": "Config", "rs": "Rust", "go": "Go",
    "java": "Java", "kt": "Kotlin", "kts": "Kotlin", "swift": "Swift", "m": "Obj-C",
    "c": "C", "h": "C", "cc": "C++", "cpp": "C++", "hpp": "C++", "cs": "C#", "rb": "Ruby",
    "php": "PHP", "sh": "Shell", "bash": "Shell", "zsh": "Shell", "ps1": "PowerShell",
    "psm1": "PowerShell", "bat": "Batch", "cmd": "Batch", "sql": "SQL", "lua": "Lua",
    "dart": "Dart", "vue": "Vue", "svelte": "Svelte", "astro": "Astro", "r": "R",
    "jl": "Julia", "scala": "Scala", "ex": "Elixir", "exs": "Elixir", "zig": "Zig",
    "glsl": "Shaders", "wgsl": "Shaders", "hlsl": "Shaders", "jsx_": "JavaScript",
    "csv": "Data", "tsv": "Data", "xml": "XML", "svg": "SVG", "gd": "GDScript",
    "tf": "Terraform", "dockerfile": "Docker", "makefile": "Make", "gradle": "Gradle",
}

STOPWORDS = set("""
a about above after again against all also am an and any are aren't as at be because been before
being below between both but by can can't cannot could couldn't did didn't do does doesn't doing
don't down during each few for from further get got had hadn't has hasn't have haven't having he
her here hers herself him himself his how i i'd i'll i'm i've if in into is isn't it it's its
itself just let's like me more most mustn't my myself no nor not now of off on once only or other
ought our ours ourselves out over own same shan't she should shouldn't so some such than that
that's the their theirs them themselves then there there's these they they'd they'll they're
they've this those through to too under until up very was wasn't we we'd we'll we're we've were
weren't what what's when when's where where's which while who who's whom why why's will with
won't would wouldn't you you'd you'll you're you've your yours yourself yourselves ok okay yes
yeah also one want need make sure use using used see know think going go well way really
right still even much many lot thing things something anything everything im dont thats its
can't ill ive youre hey hi us via etc e.g i.e it'll there'd let new now also make made may might
should shall would could will can need want get got please thanks thank
""".split())

SHELL_KEYWORDS = {"for", "if", "while", "do", "then", "export", "set", "test", "[", "{", "(", "true",
                  "false", "until", "case", "function", "local", "source", ".", "exec", "eval"}
WORD_JUNK = {"com", "www", "http", "https", "org", "io", "dev", "html", "png", "jpg", "json", "src"}
WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]{2,23}")
MODEL_FAMILIES = ("opus", "sonnet", "haiku", "fable", "mythos")


def claude_dirs() -> list[Path]:
    """Every place Claude Code may keep transcripts on this machine."""
    dirs = []
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        dirs += [Path(p) for p in env.split(os.pathsep) if p]
    home = Path.home()
    dirs += [home / ".claude", home / ".config" / "claude"]
    out, seen = [], set()
    for d in dirs:
        p = d / "projects"
        try:
            key = p.resolve()
        except OSError:
            continue
        if p.is_dir() and key not in seen:
            seen.add(key)
            out.append(p)
    return out


def parse_ts(s: str) -> float | None:
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


def prompt_text(content) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for c in content:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_result":
                return None
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
        return "\n".join(parts) if parts else None
    return None


def file_ext(path: str) -> str:
    name = re.split(r"[\\/]", path)[-1].lower()
    if name in ("dockerfile", "makefile"):
        return name
    return name.rsplit(".", 1)[-1] if "." in name else ""


def count_lines(s) -> int:
    if not isinstance(s, str) or not s:
        return 0
    return s.count("\n") + (0 if s.endswith("\n") else 1)


def scan_file(args) -> dict:
    """Worker: pull compact records out of one transcript file."""
    path, t0, t1 = args
    out = {"a": {}, "t": {}, "p": {}, "x": [], "pr": {}, "c": {}, "s": {}, "ti": {}}
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for line in fh:
            head = line[:120]
            if head.startswith('{"type":"pr-link"'):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                ts = parse_ts(d.get("timestamp", ""))
                if ts and t0 <= ts < t1 and d.get("prUrl"):
                    out["pr"][d["prUrl"]] = (ts, d.get("prRepository") or "")
                continue
            if head.startswith('{"type":"custom-title"') or head.startswith('{"type":"agent-name"'):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                title = d.get("customTitle") or d.get("agentName")
                if title and d.get("sessionId"):
                    rank = 2 if d.get("type") == "custom-title" else 1
                    prev = out["ti"].get(d["sessionId"])
                    if prev is None or rank >= prev[1]:
                        out["ti"][d["sessionId"]] = (str(title)[:80], rank)
                continue
            if head.startswith('{"type":"') and not head.startswith('{"type":"user"') \
                    and not head.startswith('{"type":"assistant"'):
                continue
            is_a = '"role":"assistant"' in line
            is_u = not is_a and '"role":"user"' in line
            is_c = not is_a and not is_u and '"compact_boundary"' in line
            if not (is_a or is_u or is_c):
                continue
            if is_u and '"tool_use_id"' in line and "[Request interrupted" not in line:
                continue  # tool results: bulky, not needed
            try:
                d = json.loads(line)
            except ValueError:
                continue
            typ = d.get("type")
            ts = parse_ts(d.get("timestamp", ""))
            if ts is None or not (t0 <= ts < t1):
                continue
            sid = d.get("sessionId") or ""
            side = bool(d.get("isSidechain"))
            if not side and sid:
                s = out["s"].setdefault(sid, [d.get("cwd") or "", d.get("entrypoint") or "", []])
                s[2].append(ts)
            if is_c and typ == "system":
                out["c"][d.get("uuid")] = ts
            elif typ == "assistant":
                m = d.get("message") or {}
                mid = m.get("id") or d.get("uuid")
                model = m.get("model") or ""
                u = m.get("usage") or {}
                if model and model != "<synthetic>":
                    prev = out["a"].get(mid)
                    rec = (ts, model, u.get("input_tokens") or 0, u.get("output_tokens") or 0,
                           u.get("cache_read_input_tokens") or 0,
                           u.get("cache_creation_input_tokens") or 0, sid, side,
                           (u.get("server_tool_use") or {}).get("web_search_requests") or 0)
                    if prev is None or rec[3] >= prev[3]:
                        out["a"][mid] = rec
                for c in m.get("content") or []:
                    if not isinstance(c, dict) or c.get("type") != "tool_use":
                        continue
                    name = c.get("name") or "?"
                    inp = c.get("input") or {}
                    ext, added, fpath, extra = "", 0, "", ""
                    if not isinstance(inp, dict):
                        inp = {}
                    fpath = inp.get("file_path") or inp.get("notebook_path") or ""
                    if name in EDIT_TOOLS and fpath:
                        ext = file_ext(fpath)
                        if name == "Write":
                            added = count_lines(inp.get("content"))
                        elif name == "MultiEdit":
                            added = sum(count_lines(e.get("new_string")) for e in inp.get("edits") or []
                                        if isinstance(e, dict))
                        elif name == "NotebookEdit":
                            added = count_lines(inp.get("new_source"))
                        else:
                            added = count_lines(inp.get("new_string"))
                    elif name in SHELL_TOOLS:
                        cmd = (inp.get("command") or "").strip()
                        first = re.split(r"[\s;|&]+", cmd, maxsplit=1)[0] if cmd else ""
                        first = re.split(r"[\\/]", first)[-1].lower()
                        if first in ("cd", "sudo", "env", "time") and cmd:
                            rest = re.split(r"&&|;|\|", cmd, maxsplit=1)
                            if len(rest) > 1:
                                first = re.split(r"\s+", rest[1].strip(), maxsplit=1)[0]
                                first = re.split(r"[\\/]", first)[-1].lower()
                        first = re.sub(r"\.(exe|cmd|bat)$", "", first)
                        if first in SHELL_KEYWORDS or not re.match(r"^[a-z0-9][\w.\-]*$", first):
                            first = ""
                        extra = first[:24]
                    elif name == "Skill":
                        extra = str(inp.get("skill") or "")[:48]
                    elif name in ("Agent", "Task"):
                        extra = str(inp.get("subagent_type") or "general")[:40]
                    elif name == "WebFetch":
                        mu = re.match(r"https?://(?:www\.)?([^/:?#]+)", str(inp.get("url") or ""))
                        extra = mu.group(1).lower()[:60] if mu else ""
                    tid = c.get("id") or f"{mid}:{name}:{ts}"
                    out["t"][tid] = (ts, name, ext, added, fpath if name in EDIT_TOOLS else "", extra, side, sid)
            elif typ == "user":
                if side or d.get("isMeta") or d.get("isCompactSummary") or d.get("isVisibleInTranscriptOnly"):
                    continue
                text = prompt_text((d.get("message") or {}).get("content"))
                if text is None:
                    if "[Request interrupted" in line:
                        out["x"].append((d.get("uuid"), ts))
                    continue
                text = text.strip()
                if text.startswith("[Request interrupted"):
                    out["x"].append((d.get("uuid"), ts))
                    continue
                cmd = None
                m = re.search(r"<command-name>/?([\w:\-]+)</command-name>", text)
                if m:
                    cmd = m.group(1)
                elif text.startswith("<") or text.startswith("Caveat:") or not text:
                    continue
                out["p"][d.get("uuid") or f"{sid}:{ts}"] = (ts, sid, d.get("cwd") or "",
                                                           None if cmd else text[:4000], cmd)
    return out


def project_name(cwd: str) -> str:
    if not cwd:
        return "unknown"
    p = cwd.replace("\\", "/").rstrip("/")
    low = p.lower()
    for marker in ("/.claude/worktrees/", "/.worktrees/", "/worktrees/"):
        i = low.find(marker)
        if i > 0:
            p = p[:i]
            low = p.lower()
            break
    home = str(Path.home()).replace("\\", "/").rstrip("/").lower()
    if any(k in low for k in ("/temp/", "/tmp/", "scratch", "/appdata/", "/var/folders/")) or \
            low.endswith(("/temp", "/tmp")):
        return "Scratch sessions"
    parts = [x for x in p.split("/") if x]
    # a session started in the home folder or at a drive root isn't a project: count it as a side quest
    if low == home or not parts or (len(parts) == 1 and parts[0].endswith(":")):
        return "Scratch sessions"
    return parts[-1]


def model_label(model: str) -> str:
    m = model.lower()
    fam = next((f for f in MODEL_FAMILIES if f in m), None)
    if not fam:
        return model[:24]
    nums = [n for n in re.findall(r"\d+", m) if len(n) < 6]
    ver = ".".join(nums[:2])
    return f"{fam.capitalize()} {ver}".strip()


def active_seconds(times: list[float], gap: float = 15 * 60, solo: float = 60) -> float:
    if not times:
        return 0.0
    times = sorted(times)
    total = solo
    for a, b in zip(times, times[1:]):
        d = b - a
        total += d if d <= gap else solo
    return total


def persona(st: dict) -> dict:
    hour = st["peakHour"]
    if 0 <= hour < 5:
        when, when_d = "Midnight", "you do your best thinking after midnight"
    elif hour < 10:
        when, when_d = "Sunrise", "you get it done before most people finish coffee"
    elif hour < 17:
        when, when_d = "Daylight", "you keep classic office hours, mostly"
    elif hour < 21:
        when, when_d = "Golden Hour", "your sessions light up after the workday"
    else:
        when, when_d = "Late Night", "you hit your stride when the house goes quiet"
    mix = st["toolMix"]
    total = sum(mix.values()) or 1
    # how far each style sits above a typical share
    baseline = {"build": 0.22, "read": 0.30, "shell": 0.30, "delegate": 0.02, "research": 0.03,
                "connect": 0.05, "explore": 0.05}
    roles = {
        "build": ("Builder", "you'd rather ship a draft than debate one"),
        "read": ("Detective", "you read the whole codebase before touching a line"),
        "shell": ("Operator", "the terminal is your instrument"),
        "delegate": ("Conductor", "you run a whole orchestra of agents"),
        "research": ("Scholar", "you look it up before you build it"),
        "connect": ("Integrator", "you wire Claude into everything you use"),
        "explore": ("Explorer", "you send Claude out to click around the real web"),
    }
    best = max(baseline, key=lambda k: (mix.get(k, 0) / total) / baseline[k])
    noun, noun_d = roles[best]
    traits = []
    avg = st["avgSessionMinutes"]
    traits.append("Marathoner" if avg >= 45 else "Sprinter" if avg < 12 else "Steady pacer")
    if st["politeness"] >= 0.08:
        traits.append("Impeccably polite")
    if st["interrupts"] >= max(20, st["prompts"] * 0.04):
        traits.append("Quick on the brakes")
    if st["longestStreak"] >= 14:
        traits.append("Streak keeper")
    if st["weekendShare"] >= 0.3:
        traits.append("Weekend warrior")
    if st["subagents"] >= 50:
        traits.append("Agent wrangler")
    if len(traits) < 3:
        traits.append(f"{st['topProjects'][0]['name'] if st['topProjects'] else 'Project'} loyalist")
    vs = {k: round((mix.get(k, 0) / total) / baseline[k], 3) for k in baseline}
    return {"title": f"The {when} {noun}", "line": f"{noun_d.capitalize()}, and {when_d}.",
            "traits": traits[:3], "style": best, "vsTypical": vs}


def stories(st: dict) -> dict:
    """Relationship status and a fallback book. Claude can rewrite the copy (--extras)."""
    span = max(1, st["spanDays"])
    show_rate = st["activeDays"] / span
    interrupt_rate = st["interrupts"] / max(1, st["prompts"])
    cards = st.get("projectCards") or []
    tot_h = max(0.1, st["activeHours"])
    a, b = (cards + [None, None])[:2]
    if show_rate >= 0.55:
        rel = ("Basically married", f"You showed up on {round(show_rate * 100)}% of days. Claude knows your coffee order by now.")
    elif interrupt_rate >= 0.06:
        rel = ("It's complicated", f"You cut Claude off {st['interrupts']:,} times, and came back every single time.")
    elif a and b and a["hours"] / tot_h >= 0.2 and b["hours"] / tot_h >= 0.15 and a["hours"] <= 1.6 * b["hours"]:
        rel = ("Love triangle", f"Your time was split between {a['name']} and {b['name']}, and neither one is giving up.")
    elif show_rate < 0.25 and st["avgSessionMinutes"] >= 60:
        rel = ("Long-distance", "You don't talk often, but when you do it's an all-nighter.")
    elif st["avgSessionMinutes"] < 15:
        rel = ("Situationship", f"{st['sessions']:,} quick sessions, no labels. It works for you.")
    else:
        rel = ("Going steady", f"{st['activeDays']} days together and a {st['longestStreak']}-day streak. Solid.")

    late = st["lateShare"] >= 0.3
    top = cards[0]["name"] if cards else "the Project"
    if late:
        title = f"{st['prompts']:,} Prompts After Midnight"
    elif st["longestStreak"] >= 14:
        title = f"The {st['longestStreak']}-Day Streak"
    else:
        title = f"A Year Inside {top}"
    genre = (st.get("genres") or [{"name": "building"}])[0]["name"].lower()
    chapters = []
    for e in st.get("eras") or []:
        if e["prompts"] or e["hours"]:
            name = e["project"] or "Odds and ends"
            if name == "Scratch sessions":
                name = "Side quests"
            chapters.append({"month": e["month"], "title": name, "genre": e["genre"]})
    return {
        "relationship": {"status": rel[0], "line": rel[1]},
        "book": {"title": title, "subtitle": f"A {genre} story in {len(chapters)} chapters", "chapters": chapters},
    }


def build_stats(t0: float, t1: float, label: str, redact: bool, workers: int, quiet: bool) -> dict:
    roots = claude_dirs()
    files = []
    for r in roots:
        for f in r.rglob("*.jsonl"):
            try:
                if f.stat().st_mtime >= t0:
                    files.append(str(f))
            except OSError:
                pass
    if not roots:
        raise SystemExit("Couldn't find Claude Code's data folder (~/.claude/projects). "
                         "Set CLAUDE_CONFIG_DIR if you keep it somewhere else.")
    files.sort(key=lambda f: -os.path.getsize(f))
    A, T, P, X, PR, C, S, TI = {}, {}, {}, {}, {}, {}, {}, {}
    start = time.time()
    done = 0
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(scan_file, [(f, t0, t1) for f in files], chunksize=4):
            for k, v in res["a"].items():
                if k not in A or v[3] >= A[k][3]:
                    A[k] = v
            for k, v in res["t"].items():
                T.setdefault(k, v)
            for k, v in res["p"].items():
                P.setdefault(k, v)
            for k, v in res["x"]:
                X.setdefault(k, v)
            PR.update(res["pr"])
            for k, v in res["ti"].items():
                if k not in TI or v[1] >= TI[k][1]:
                    TI[k] = v
            C.update(res["c"])
            for sid, (cwd, ent, times) in res["s"].items():
                s = S.setdefault(sid, [cwd, ent, set()])
                if not s[0]:
                    s[0] = cwd
                s[2].update(times)
            done += 1
            if not quiet and sys.stderr.isatty() and (done % 25 == 0 or done == len(files)):
                print(f"\r  reading transcripts {done}/{len(files)}", end="", file=sys.stderr, flush=True)
    if not quiet:
        print(f"{chr(13) if sys.stderr.isatty() else ''}  read {len(files)} transcripts in {time.time() - start:.1f}s",
              file=sys.stderr)

    # Older sessions whose transcripts were pruned still have their prompts in history.jsonl.
    hist_from = None
    known = set(S) | {p[1] for p in P.values()}
    for r in roots:
        hf = r.parent / "history.jsonl"
        if not hf.is_file():
            continue
        with open(hf, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                    ts = float(d.get("timestamp") or 0) / 1000
                except (ValueError, TypeError):
                    continue
                sid = d.get("sessionId") or ""
                if not (t0 <= ts < t1) or not sid or sid in known:
                    continue
                text = (d.get("display") or "").strip()
                if not text:
                    continue
                key = f"h:{sid}:{ts}"
                m = re.match(r"/([\w:\-]+)", text)
                P[key] = (ts, sid, d.get("project") or "", None if m else text[:4000], m.group(1) if m else None)
                s_ = S.setdefault(sid, [d.get("project") or "", "history", set()])
                s_[2].add(ts)
                hist_from = ts if hist_from is None else min(hist_from, ts)

    prompts = [p for p in P.values() if p[3] is not None]
    if not prompts and not A:
        raise SystemExit("No Claude Code activity found for that period in: "
                         + ", ".join(str(r) for r in roots))

    local = lambda ts: dt.datetime.fromtimestamp(ts)  # noqa: E731  machine-local time

    # sessions: keep the ones that had a human prompt or an assistant reply
    sess_prompts = collections.Counter(p[1] for p in prompts)
    sessions = {sid: s for sid, s in S.items() if s[2] and (sess_prompts.get(sid) or len(s[2]) > 2)}
    sess_active = {sid: active_seconds(list(s[2])) for sid, s in sessions.items()}
    total_active = sum(sess_active.values())

    # calendar
    first_day = local(t0).date()
    last_ts = min(t1, time.time())
    last_day = local(last_ts - 1).date()
    day_prompts = collections.Counter(local(p[0]).date() for p in prompts)
    day_tokens = collections.Counter()
    for a in A.values():
        day_tokens[local(a[0]).date()] += a[3]
    days_active = sorted(d for d in set(day_prompts) | set(day_tokens) if first_day <= d <= last_day)
    streak, best, best_end, prev = 0, 0, None, None
    for d in days_active:
        streak = streak + 1 if prev and (d - prev).days == 1 else 1
        if streak > best:
            best, best_end = streak, d
        prev = d
    best_start = best_end - dt.timedelta(days=best - 1) if best_end else None
    busiest = max(day_prompts.items(), key=lambda kv: kv[1]) if day_prompts else (None, 0)

    hours = [0] * 24
    week = [[0] * 24 for _ in range(7)]
    months = collections.Counter()
    for p in prompts:
        t = local(p[0])
        hours[t.hour] += 1
        week[t.weekday()][t.hour] += 1
        months[t.strftime("%Y-%m")] += 1
    peak_hour = max(range(24), key=lambda h: hours[h]) if any(hours) else 12
    wd_tot = [sum(r) for r in week]
    peak_wd = max(range(7), key=lambda i: wd_tot[i])
    late = sum(hours[h] for h in list(range(22, 24)) + list(range(0, 5)))
    weekend = (wd_tot[5] + wd_tot[6]) / (sum(wd_tot) or 1)

    # tokens and models
    out_tok = sum(a[3] for a in A.values())
    in_tok = sum(a[2] for a in A.values())
    cache_read = sum(a[4] for a in A.values())
    cache_write = sum(a[5] for a in A.values())
    web_searches = sum(a[8] for a in A.values())
    model_out = collections.Counter()
    model_msgs = collections.Counter()
    for a in A.values():
        lab = model_label(a[1])
        model_out[lab] += a[3]
        model_msgs[lab] += 1

    # tools
    tool_ct = collections.Counter()
    mcp_ct = collections.Counter()
    skill_ct = collections.Counter()
    cmd_ct = collections.Counter()
    agent_ct = collections.Counter()
    lang_lines = collections.Counter()
    lang_edits = collections.Counter()
    files_touched = set()
    lines_written = 0
    mix = collections.Counter()
    fetch_ct = collections.Counter()
    for ts, name, ext, added, fpath, extra, side, _sid in T.values():
        if name == "WebFetch" and extra:
            fetch_ct[extra] += 1
        if name.startswith("mcp__"):
            parts = name.split("__")
            server = parts[1] if len(parts) > 1 else name
            if server.startswith("ccd_") or server in ("ide",):
                continue  # app plumbing, not something you chose to use
            if re.fullmatch(r"[0-9a-f\-]{30,}", server):
                server = "connector"
            mcp_ct[server] += 1
            if any(b in server.lower() for b in BROWSER_SERVERS):
                mix["explore"] += 1
                tool_ct["Browser"] += 1
            else:
                mix["connect"] += 1
                tool_ct[server.replace("_", " ")] += 1
            continue
        if name in PLUMBING:
            continue
        tool_ct[name] += 1
        if name in EDIT_TOOLS:
            mix["build"] += 1
            lines_written += added
            if fpath:
                files_touched.add(fpath.lower())
            lang = EXT_LANG.get(ext, ext.upper() if ext else "Other")
            lang_lines[lang] += added
            lang_edits[lang] += 1
        elif name in READ_TOOLS:
            mix["read"] += 1
        elif name in SHELL_TOOLS:
            mix["shell"] += 1
            if extra:
                cmd_ct[extra] += 1
        elif name in AGENT_TOOLS:
            mix["delegate"] += 1
            if name in ("Agent", "Task"):
                agent_ct[extra or "general"] += 1
        elif name in WEB_TOOLS:
            mix["research"] += 1
        elif name == "Skill":
            skill_ct[extra or "?"] += 1
    web_searches += tool_ct.get("WebSearch", 0)

    # projects
    proj_prompts = collections.Counter()
    proj_active = collections.Counter()
    proj_sessions = collections.Counter()
    for sid, (cwd, ent, times) in sessions.items():
        name = project_name(cwd)
        proj_active[name] += sess_active[sid]
        proj_sessions[name] += 1
    for p in prompts:
        sid = p[1]
        cwd = sessions[sid][0] if sid in sessions and sessions[sid][0] else p[2]
        proj_prompts[project_name(cwd)] += 1
    scratch_hours = round(proj_active.pop("Scratch sessions", 0) / 3600, 1)
    proj_prompts.pop("Scratch sessions", None)
    ranked = sorted(set(proj_prompts) | set(proj_active),
                    key=lambda n: -(proj_active[n] / 3600 + proj_prompts[n] / 20))
    top_projects = [{"name": n, "hours": round(proj_active[n] / 3600, 1), "prompts": proj_prompts[n],
                     "sessions": proj_sessions[n]} for n in ranked[:5]]
    if redact:
        for i, p in enumerate(top_projects):
            p["name"] = f"Project {chr(65 + i)}"

    surfaces = collections.Counter()
    surface_names = {"cli": "Terminal", "claude-desktop": "Desktop app", "sdk-cli": "Desktop app",
                     "claude-vscode": "VS Code", "vscode": "VS Code", "jetbrains": "JetBrains",
                     "history": "Earlier sessions", "sdk-py": "Agent SDK", "sdk-ts": "Agent SDK", "web": "Web", "remote": "Web"}
    for sid, (cwd, ent, times) in sessions.items():
        surfaces[surface_names.get(ent, ent or "Other")] += sess_active[sid]

    # words
    words = collections.Counter()
    please = thanks = 0
    longest_prompt = 0
    total_words = 0
    for p in prompts:
        text = p[3]
        low = text.lower()
        please += low.count("please") + len(re.findall(r"\bpls\b|\bplz\b", low))
        thanks += len(re.findall(r"\bthanks?\b|\bthank you\b|\bty\b|\bthx\b", low))
        ws = WORD_RE.findall(text[:1500])
        n = len(text.split())
        total_words += n
        longest_prompt = max(longest_prompt, n)
        for w in ws:
            lw = w.lower().strip("'-")
            if len(lw) > 2 and lw not in STOPWORDS and lw not in WORD_JUNK:
                words[lw] += 1
    slash = collections.Counter(p[4] for p in P.values() if p[4])

    # ------------------------------------------------------------------ V2 stories
    def rn(name: str) -> str:
        if name == "Scratch sessions" or not redact:
            return name
        return rmap.get(name, "Other project")

    rmap = {n: f"Project {chr(65 + i)}" if i < 26 else "Other project" for i, n in enumerate(ranked)}
    sess_proj = {sid: project_name(s[0]) for sid, s in sessions.items()}
    month_keys = []
    mcur = dt.date(first_day.year, first_day.month, 1)
    while mcur <= last_day:
        month_keys.append(mcur.strftime("%Y-%m"))
        mcur = dt.date(mcur.year + (mcur.month == 12), mcur.month % 12 + 1, 1)
    mi = {k: i for i, k in enumerate(month_keys)}
    nm = len(month_keys)

    def month_of(ts: float):
        return mi.get(local(ts).strftime("%Y-%m"))

    def zeros():
        return [0] * nm

    # per-session prompts and text
    sess_texts = collections.defaultdict(list)
    sess_first = {}
    for p in sorted(prompts, key=lambda x: x[0]):
        sess_texts[p[1]].append(p[3])
        sess_first.setdefault(p[1], p)

    # per-session and per-project tool detail, monthly receipts
    sess_tools = collections.defaultdict(collections.Counter)
    sess_calls = collections.Counter()
    proj_lines = collections.Counter()
    proj_files = collections.defaultdict(set)
    proj_tool = collections.defaultdict(collections.Counter)
    proj_lang = collections.defaultdict(collections.Counter)
    tool_month = collections.defaultdict(zeros)
    lang_month = collections.defaultdict(zeros)
    for ts, name, ext, added, fpath, extra, side, tsid in T.values():
        if name in PLUMBING or (name.startswith("mcp__") and "__ccd_" in name):
            continue
        sess_calls[tsid] += 1
        label_ = name
        if name.startswith("mcp__"):
            server = name.split("__")[1] if name.count("__") else name
            label_ = "Browser" if any(b in server.lower() for b in BROWSER_SERVERS) else server.replace("_", " ")
            cat = "explore" if label_ == "Browser" else "connect"
        elif name in EDIT_TOOLS:
            cat = "build"
        elif name in READ_TOOLS:
            cat = "read"
        elif name in SHELL_TOOLS:
            cat = "shell"
        elif name in AGENT_TOOLS:
            cat = "delegate"
        elif name in WEB_TOOLS:
            cat = "research"
        else:
            cat = "other"
        sess_tools[tsid][cat] += 1
        m_ = month_of(ts)
        if m_ is not None:
            tool_month[label_][m_] += 1
        pj = sess_proj.get(tsid)
        if pj:
            proj_tool[pj][label_] += 1
        if name in EDIT_TOOLS:
            lang = EXT_LANG.get(ext, ext.upper() if ext else "Other")
            if m_ is not None:
                lang_month[lang][m_] += added
            if pj:
                proj_lines[pj] += added
                proj_lang[pj][lang] += added + 1
                if fpath:
                    proj_files[pj].add(fpath.lower())

    proj_month = collections.defaultdict(zeros)
    for p in prompts:
        m_ = month_of(p[0])
        if m_ is not None and p[1] in sess_proj:
            proj_month[sess_proj[p[1]]][m_] += 1

    def month_name(i: int) -> str:
        return dt.date(int(month_keys[i][:4]), int(month_keys[i][5:]), 1).strftime("%b")

    # project trading cards
    rarity = ["Legendary", "Epic", "Rare", "Uncommon", "Common"]
    cards = []
    for i, n in enumerate(ranked[:5]):
        ss = [sid for sid, pj in sess_proj.items() if pj == n]
        times = sorted(t for sid in ss for t in sessions[sid][2])
        pm = proj_month.get(n, zeros())
        cards.append({
            "name": rn(n), "rarity": rarity[i], "hours": round(proj_active[n] / 3600, 1),
            "prompts": proj_prompts[n], "sessions": len(ss), "lines": proj_lines[n],
            "files": len(proj_files[n]),
            "tool": (proj_tool[n].most_common(1) or [("-", 0)])[0][0],
            "language": (proj_lang[n].most_common(1) or [("-", 0)])[0][0],
            "peakMonth": month_name(max(range(nm), key=lambda k: pm[k])) if any(pm) else None,
            "first": local(times[0]).date().isoformat() if times else None,
            "last": local(times[-1]).date().isoformat() if times else None,
            "months": pm,
        })

    # sessions as "top tracks"
    def snippet(text: str, n: int = 60) -> str:
        t = re.sub(r"\s+", " ", text or "").strip()
        return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"

    top_sess = []
    for i, sid in enumerate(sorted(sess_active, key=lambda k: -sess_active[k])[:5]):
        title = TI.get(sid, (None,))[0] or snippet((sess_first.get(sid) or (0, 0, 0, ""))[3]) or "Untitled session"
        times = sorted(sessions[sid][2])
        top_sess.append({
            "title": f"Session {i + 1}" if redact else title,
            "project": rn(sess_proj.get(sid, "")),
            "hours": round(sess_active[sid] / 3600, 1),
            "prompts": len(sess_texts.get(sid, [])),
            "calls": sess_calls.get(sid, 0),
            "date": local(times[0]).date().isoformat(),
            "days": (local(times[-1]).date() - local(times[0]).date()).days + 1,
        })

    # work genres: keyword hits in a session's prompts plus what its tools did
    genre_rules = [
        ("Building", r"\b(build|add|create|implement|make|feature|scaffold|generate|wire up)\b", "build"),
        ("Debugging", r"\b(fix|bug|error|broken|crash\w*|fail\w*|issue|debug|traceback|exception|wrong|not working)\b", None),
        ("Research", r"\b(research|find|compare|look ?up|explain|investigate|search|learn|understand|what is|how does)\b", "research"),
        ("Design & UI", r"\b(design|ui|ux|css|layout|style|mockup|screen|color|font|animation|visual|logo|page)\b", None),
        ("Ops & Infra", r"\b(deploy|server|docker|gpu|install|set ?up|config\w*|ci|pipeline|cloud|ssh|disk|drive|env)\b", "shell"),
        ("Data & ML", r"\b(model|train\w*|dataset|data|inference|weights|eval\w*|fine-?tun\w*|embedding|lora|checkpoint|benchmark)\b", None),
        ("Writing", r"\b(write|draft|docs?|readme|blog|copy|email|post|article|script|story)\b", None),
        ("Shipping", r"\b(commit|push|pr|merge|release|publish|ship|launch)\b", None),
        ("Browsing", r"\b(browser|click|website|open the|screenshot|log ?in)\b", "explore"),
    ]
    genre_re = [(g, re.compile(rx, re.I), cat) for g, rx, cat in genre_rules]
    genre_secs = collections.Counter()
    genre_month = collections.defaultdict(zeros)
    sess_genre = {}
    for sid in sessions:
        text = " ".join(t[:1500] for t in sess_texts.get(sid, []))
        tools_ = sess_tools.get(sid, {})
        tool_total = sum(tools_.values()) or 1
        sc = {}
        for g, rx, cat in genre_re:
            v = len(rx.findall(text))
            if cat:
                v += 4 * tools_.get(cat, 0) / tool_total
            if v:
                sc[g] = v
        if not sc:
            continue
        tot = sum(sc.values())
        sess_genre[sid] = max(sc, key=sc.get)
        m_ = month_of(min(sessions[sid][2]))
        for g, v in sc.items():
            genre_secs[g] += sess_active[sid] * v / tot
            if m_ is not None:
                genre_month[g][m_] += sess_active[sid] * v / tot / 3600
    gtot = sum(genre_secs.values()) or 1
    genres = [{"name": g, "share": round(v / gtot, 3), "hours": round(v / 3600, 1)}
              for g, v in genre_secs.most_common(5)]

    # eras: what each month was about
    month_model = collections.defaultdict(collections.Counter)
    for a in A.values():
        m_ = month_of(a[0])
        if m_ is not None:
            month_model[m_][model_label(a[1])] += a[3]
    month_hours = collections.Counter()
    for sid, s in sessions.items():
        m_ = month_of(min(s[2]))
        if m_ is not None:
            month_hours[m_] += sess_active[sid] / 3600
    month_days = collections.defaultdict(collections.Counter)
    for p in prompts:
        m_ = month_of(p[0])
        if m_ is not None:
            month_days[m_][local(p[0]).date().isoformat()] += 1
    month_sess = collections.defaultdict(list)
    for sid in sess_active:
        m_ = month_of(min(sessions[sid][2]))
        if m_ is not None:
            month_sess[m_].append(sid)
    eras = []
    for i, k in enumerate(month_keys):
        pc = collections.Counter({pj: proj_month[pj][i] for pj in proj_month if proj_month[pj][i]})
        gc = collections.Counter({g: genre_month[g][i] for g in genre_month if genre_month[g][i]})
        tc = collections.Counter({t_: v[i] for t_, v in tool_month.items() if v[i]})
        ms = sorted(month_sess[i], key=lambda x: -sess_active[x])
        bd = month_days[i].most_common(1)
        eras.append({
            "month": k, "prompts": months.get(k, 0), "hours": round(month_hours[i], 1),
            "project": rn(pc.most_common(1)[0][0]) if pc else None,
            "model": month_model[i].most_common(1)[0][0] if month_model.get(i) else None,
            "genre": gc.most_common(1)[0][0] if gc else None,
            "genres": [g for g, _ in gc.most_common(3)],
            "projects": [{"name": rn(pj), "prompts": n_} for pj, n_ in pc.most_common(3)],
            "sessions": [] if redact else [
                {"title": TI.get(x, (None,))[0] or snippet((sess_first.get(x) or (0, 0, 0, ""))[3]) or "Untitled session",
                 "hours": round(sess_active[x] / 3600, 1)} for x in ms[:3]],
            "activeDays": len(month_days[i]),
            "busiestDay": {"date": bd[0][0], "prompts": bd[0][1]} if bd else None,
            "lines": sum(v[i] for v in lang_month.values()),
            "topTool": tc.most_common(1)[0][0] if tc else None,
            # prompt openers, so whoever writes the chapter summaries can see what the month was about;
            # render() strips these before the page is written
            "samples": [] if redact else [snippet(sess_first[x][3], 140) for x in ms[:8]
                                          if x in sess_first and len(sess_first[x][3].split()) >= 3][:6],
        })

    # the hand-off: how many tool calls each prompt set off, and how that moved over the period
    detail_prompts = [p for p in prompts if p[1] in sess_calls]

    sess_np = collections.Counter(p[1] for p in detail_prompts)

    def calls_per_prompt(ps) -> float | None:
        # each session's calls are shared out over its prompts, so a session that spans both halves isn't counted twice
        if len(ps) < 20:
            return None
        return round(sum(sess_calls[p[1]] / sess_np[p[1]] for p in ps) / len(ps), 1)

    handoff = None
    cpp = calls_per_prompt(detail_prompts)
    if cpp:
        handoff = {"callsPerPrompt": cpp,
                   "avgPromptWords": round(sum(len(p[3].split()) for p in detail_prompts) / len(detail_prompts), 1)}
        half = sorted(detail_prompts)[len(detail_prompts) // 2][0]
        a1 = calls_per_prompt([p for p in detail_prompts if p[0] < half])
        a2 = calls_per_prompt([p for p in detail_prompts if p[0] >= half])
        if a1 and a2:
            handoff["firstHalf"], handoff["secondHalf"] = a1, a2

    # first prompt of the period
    first_prompt = None
    for p in sorted(prompts):
        if len(p[3].split()) >= 3:
            t = local(p[0])
            first_prompt = {"text": None if redact else snippet(p[3], 240), "date": t.date().isoformat(),
                            "time": t.strftime("%H:%M"), "project": rn(project_name(p[2] or sessions.get(p[1], [""])[0])),
                            "words": len(p[3].split())}
            break

    # previous period, from the prompt history (transcripts are usually gone by then)
    prev_prompts = 0
    if label.isdigit():
        pt0 = dt.datetime(int(label) - 1, 1, 1).timestamp()
        for r in roots:
            hf = r.parent / "history.jsonl"
            if hf.is_file():
                with open(hf, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        mt = re.search(r'"timestamp":\s*(\d+)', line)
                        if mt and pt0 <= int(mt.group(1)) / 1000 < t0:
                            prev_prompts += 1

    receipts = {
        "months": month_keys,
        "tools": {k: v for k, v in tool_month.items() if k in {t for t, _ in tool_ct.most_common(8)} | {"Browser"}},
        "languages": {k: v for k, v in lang_month.items() if k in {x for x, _ in lang_edits.most_common(8)}},
        "genres": {k: [round(x, 1) for x in v] for k, v in genre_month.items() if k in {g["name"] for g in genres}},
    }
    v2 = {
        "firstPrompt": first_prompt,
        "projectCards": cards,
        "topSessions": top_sess,
        "titledSessions": sum(1 for sid in sessions if sid in TI),
        "genres": genres,
        "eras": eras,
        "handoff": handoff,
        "readingList": [{"name": f"Site {chr(65 + i)}" if redact else k, "count": v}
                        for i, (k, v) in enumerate(fetch_ct.most_common(6))],
        "fetches": sum(fetch_ct.values()),
        "prevYear": {"year": int(label) - 1, "prompts": prev_prompts} if label.isdigit() and prev_prompts >= 20 else None,
        "receipts": receipts,
    }

    longest_sid = max(sess_active, key=sess_active.get) if sess_active else None
    span = (sorted(sessions[longest_sid][2]) if longest_sid else [])
    avg_min = (total_active / max(1, len(sessions))) / 60

    st = {
        "label": label,
        "year": local(t0).year,
        "rangeStart": first_day.isoformat(),
        "rangeEnd": last_day.isoformat(),
        "dataStart": days_active[0].isoformat() if days_active else first_day.isoformat(),
        "detailStart": local(min(a[0] for a in A.values())).date().isoformat() if A else None,
        "historyStart": local(hist_from).date().isoformat() if hist_from else None,
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "redacted": redact,
        "prompts": len(prompts),
        "sessions": len(sessions),
        "activeHours": round(total_active / 3600, 1),
        "activeDays": len(days_active),
        "spanDays": (last_day - first_day).days + 1,
        "longestStreak": best,
        "streakStart": best_start.isoformat() if best_start else None,
        "streakEnd": best_end.isoformat() if best_end else None,
        "busiestDay": busiest[0].isoformat() if busiest[0] else None,
        "busiestDayPrompts": busiest[1],
        "days": {d.isoformat(): [day_prompts.get(d, 0), day_tokens.get(d, 0)]
                 for d in (first_day + dt.timedelta(n) for n in range((last_day - first_day).days + 1))},
        "hours": hours,
        "week": week,
        "months": dict(sorted(months.items())),
        "peakHour": peak_hour,
        "peakWeekday": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][peak_wd],
        "lateShare": round(late / (len(prompts) or 1), 3),
        "weekendShare": round(weekend, 3),
        "outputTokens": out_tok,
        "inputTokens": in_tok,
        "cacheRead": cache_read,
        "cacheWrite": cache_write,
        "replies": len(A),
        "models": [{"name": k, "tokens": v, "messages": model_msgs[k]} for k, v in model_out.most_common(6)],
        "toolCalls": sum(tool_ct.values()),
        "topTools": [{"name": k, "count": v} for k, v in tool_ct.most_common(8)],
        "toolMix": dict(mix),
        "mcp": [{"name": k, "count": v} for k, v in mcp_ct.most_common(6)],
        "skills": [{"name": k, "count": v} for k, v in skill_ct.most_common(6)],
        "commands": [{"name": k, "count": v} for k, v in cmd_ct.most_common(8)],
        "agents": [{"name": k, "count": v} for k, v in agent_ct.most_common(5)],
        "subagents": sum(agent_ct.values()),
        "slash": [{"name": k, "count": v} for k, v in slash.most_common(5)],
        "linesWritten": lines_written,
        "filesTouched": len(files_touched),
        "languages": [{"name": k, "lines": lang_lines[k], "edits": v}
                      for k, v in sorted(lang_edits.items(), key=lambda kv: -(kv[1] + lang_lines[kv[0]] / 50))[:8]],
        "topProjects": top_projects,
        "projectCount": len(set(proj_prompts) | set(proj_active)),
        "scratchHours": scratch_hours,
        "surfaces": [{"name": k, "hours": round(v / 3600, 1)} for k, v in surfaces.most_common(4)],
        "words": [] if redact else [{"w": k, "n": v} for k, v in words.most_common(40)],
        "totalWords": total_words,
        "longestPrompt": longest_prompt,
        "please": please,
        "thanks": thanks,
        "politeness": round((please + thanks) / (len(prompts) or 1), 3),
        "interrupts": len(X),
        "compactions": len(C),
        "prs": len(PR),
        "prRepos": len({r for _, r in PR.values() if r}),
        "webSearches": web_searches,
        "longestSessionHours": round(sess_active.get(longest_sid, 0) / 3600, 1) if longest_sid else 0,
        "longestSessionDate": local(span[0]).date().isoformat() if span else None,
        "avgSessionMinutes": round(avg_min, 1),
    }
    st.update(v2)
    st["persona"] = persona(st)
    st.update(stories(st))
    return st


WRITER_KEYS = {"bookTitle", "bookSubtitle", "chapters", "relationshipLine", "personaLine",
               "firstPromptNote", "handoffNote", "closingLine"}


def apply_extras(stats: dict, extras: dict) -> dict:
    """Merge copy Claude wrote from the stats (see SKILL.md). Unknown keys are ignored."""
    w = {k: v for k, v in (extras or {}).items() if k in WRITER_KEYS}
    if isinstance(w.get("chapters"), list):
        given = {c.get("month"): c for c in w["chapters"] if isinstance(c, dict)}
        for c in (stats.get("book") or {}).get("chapters", []):
            g = given.get(c["month"]) or {}
            if isinstance(g.get("title"), str) and g["title"].strip():
                c["title"] = g["title"].strip()[:80]
            if isinstance(g.get("summary"), str) and g["summary"].strip():
                c["summary"] = g["summary"].strip()[:600]
    for key, (obj, field) in {"bookTitle": ("book", "title"), "bookSubtitle": ("book", "subtitle"),
                              "relationshipLine": ("relationship", "line"), "personaLine": ("persona", "line")}.items():
        if isinstance(w.get(key), str) and w[key].strip() and isinstance(stats.get(obj), dict):
            stats[obj][field] = w[key].strip()[:200]
    stats["writer"] = {k: str(w[k])[:240] for k in ("firstPromptNote", "handoffNote", "closingLine")
                       if isinstance(w.get(k), str) and w[k].strip()}
    return stats


AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
               ".oga": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac", ".webm": "audio/webm"}


def music_uri(path: Path) -> str:
    """Embed an audio file of the user's own as a data URI, so the page stays one file."""
    kind = AUDIO_TYPES.get(path.suffix.lower())
    if not kind:
        sys.exit(f"--music: unsupported file type {path.suffix!r} (use {', '.join(sorted(AUDIO_TYPES))})")
    data = path.read_bytes()
    if len(data) > 30 * 1024 * 1024:
        sys.exit("--music: file is over 30 MB; use a shorter or more compressed track")
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"


def render(stats: dict, out: Path, music: str | None = None) -> None:
    html = TEMPLATE.read_text(encoding="utf-8")
    stats = dict(stats, eras=[{k: v for k, v in e.items() if k != "samples"} for e in stats.get("eras") or []])
    blob = json.dumps(stats, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace("/*__WRAPPED_DATA__*/null", blob)
    if music:
        html = html.replace("/*__WRAPPED_MUSIC__*/null", json.dumps(music))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate your Claude Wrapped page.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--year", type=int, help="calendar year to wrap (default: this year)")
    g.add_argument("--days", type=int, help="wrap the last N days instead of a calendar year")
    g.add_argument("--all", action="store_true", help="wrap everything on disk")
    ap.add_argument("--out", type=Path, help="output HTML path (default: ~/claude-wrapped-<period>.html)")
    ap.add_argument("--redact", action="store_true", help="hide project names and prompt words")
    ap.add_argument("--json", type=Path, help="also write the raw stats as JSON here")
    ap.add_argument("--from-json", type=Path, help="render from a stats JSON written earlier (no rescan)")
    ap.add_argument("--extras", type=Path, help="JSON with Claude-written copy to merge (see SKILL.md)")
    ap.add_argument("--music", type=Path, help="play your own audio file instead of the generated soundtrack")
    ap.add_argument("--no-open", action="store_true", help="don't open the page in a browser")
    ap.add_argument("--demo", action="store_true", help="write the page with made-up sample data")
    ap.add_argument("--workers", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 1)))
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    if a.demo:
        out = a.out or Path.home() / "claude-wrapped-demo.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Demo page written to {out}")
        if not a.no_open:
            webbrowser.open(out.resolve().as_uri())
        return

    now = dt.datetime.now()
    if a.days:
        t1 = now.timestamp() + 1
        t0 = (now - dt.timedelta(days=a.days)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        label, slug = f"Your last {a.days} days", f"last-{a.days}-days"
    elif a.all:
        t0, t1, label, slug = 0.0, now.timestamp() + 1, "All time", "all-time"
    else:
        year = a.year or now.year
        t0 = dt.datetime(year, 1, 1).timestamp()
        t1 = dt.datetime(year + 1, 1, 1).timestamp()
        label, slug = str(year), str(year)

    if a.from_json:
        stats = json.loads(a.from_json.read_text(encoding="utf-8"))
        if a.redact and not stats.get("redacted"):
            sys.exit("These stats weren't redacted. Redaction happens while scanning: run with --redact --json first, "
                     "then build from that file.")
        slug = re.sub(r"[^a-z0-9]+", "-", stats["label"].lower()).strip("-")
    else:
        stats = build_stats(t0, t1, label, a.redact, a.workers, a.quiet)
    if a.extras:
        stats = apply_extras(stats, json.loads(a.extras.read_text(encoding="utf-8")))
    if a.all and stats["dataStart"]:
        stats["rangeStart"] = stats["dataStart"]
        stats["days"] = {k: v for k, v in stats["days"].items() if k >= stats["dataStart"]}
    out = a.out or Path.home() / f"claude-wrapped-{slug}.html"
    render(stats, out, music_uri(a.music) if a.music else None)
    if a.json:
        a.json.write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"Claude Wrapped written to {out}")
    print(f"  {stats['prompts']:,} prompts · {stats['sessions']:,} sessions · "
          f"{stats['outputTokens']:,} tokens written · persona: {stats['persona']['title']}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
