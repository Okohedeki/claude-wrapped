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
    out = {"a": {}, "t": {}, "p": {}, "x": [], "pr": {}, "c": {}, "s": {}}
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
                    tid = c.get("id") or f"{mid}:{name}:{ts}"
                    out["t"][tid] = (ts, name, ext, added, fpath if name in EDIT_TOOLS else "", extra, side)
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
    if low == home:
        return "~ (home)"
    parts = [x for x in p.split("/") if x]
    if not parts:
        return "/"
    if len(parts) == 1 and parts[0].endswith(":"):
        return parts[0] + "\\"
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
    A, T, P, X, PR, C, S = {}, {}, {}, {}, {}, {}, {}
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
    for ts, name, ext, added, fpath, extra, side in T.values():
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
    st["persona"] = persona(st)
    return st


def render(stats: dict, out: Path) -> None:
    html = TEMPLATE.read_text(encoding="utf-8")
    blob = json.dumps(stats, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace("/*__WRAPPED_DATA__*/null", blob)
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

    stats = build_stats(t0, t1, label, a.redact, a.workers, a.quiet)
    if a.all and stats["dataStart"]:
        stats["rangeStart"] = stats["dataStart"]
        stats["days"] = {k: v for k, v in stats["days"].items() if k >= stats["dataStart"]}
    out = a.out or Path.home() / f"claude-wrapped-{slug}.html"
    render(stats, out)
    if a.json:
        a.json.write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"Claude Wrapped written to {out}")
    print(f"  {stats['prompts']:,} prompts · {stats['sessions']:,} sessions · "
          f"{stats['outputTokens']:,} tokens written · persona: {stats['persona']['title']}")
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
