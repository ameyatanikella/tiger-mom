#!/usr/bin/env python3
"""Tiger Mom: a Mac app that watches what you do and has opinions about it.

Everything stays on this Mac: she looks at the front app and the browser tab's address and title, and any AI
runs locally through Ollama.

Commands:
  tiger-mom setup          open the settings page in your browser
  tiger-mom status         today so far: focus, tasks, wasted time
  tiger-mom check          diagnose: what she sees right now, and whether the AI is ready
  tiger-mom roast          one roast, right now
  tiger-mom break MIN      ask for a break (20 min max, 30 min a day)
  tiger-mom treat MIN      spend fun minutes you earned to unblock everything for a while
  tiger-mom paper ...      count work away from the Mac: paper start [what] / paper stop / paper MIN [what]
  tiger-mom done N         mark today's task N as done
  tiger-mom task add TEXT  add a task for today (also: task edit N TEXT, task rm N)
  tiger-mom calendar [URL] show today's schedule, or save your calendar's private iCal link
  tiger-mom report [--for tomorrow]  preview the morning briefing
  tiger-mom rewards        rewards you've earned (tiger-mom claim N when you take one; --new restocks)
  tiger-mom rate 1-10      rate your latest reward, so the next ones fit you better
  tiger-mom wake           show the newest briefing full screen, like in the morning
  tiger-mom quit           stop her completely until `tiger-mom start` or your next login
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

VERSION = "0.1.0"
HOME = Path(os.environ.get("TIGERMOM_HOME", "~/.tiger-mom")).expanduser()
CONFIG_PATH = HOME / "config.json"
STATE_PATH = HOME / "state.json"
REPORTS = HOME / "reports"
INBOX = HOME / "inbox.jsonl"  # everything she has said, one JSON line each
ACTIVITY = HOME / "activity.json"  # per day: seconds by hour and by app/site, for the morning report
TICK = 3  # seconds between checks

DEFAULTS = {
    "setup_done": False,  # she watches nothing until you've been through the setup page
    "name": "",
    "goals": "",
    "daily_focus_goal_minutes": 120,
    "mode": "nag",  # "nag": warn, then warn louder; "block": stop you on the spot
    "blocked_sites": ["youtube.com", "tiktok.com", "reddit.com", "x.com", "twitter.com"],
    "blocked_apps": [],
    "block_reels": True,  # Instagram Reels only; the rest of Instagram is fine
    "allowed_sites": ["music.youtube.com"],
    "allowed_if_url_or_title_contains": ["lecture", "tutorial"],
    "break_minutes_per_day": 30,
    "grace_minutes": 2,  # nag mode: minutes before the first warning
    "voice_after_minutes": 5,  # nag mode: minutes before she gets louder
    "allow_close_tabs": False,  # nag mode: may she close the tab after close_tab_after_minutes?
    "close_tab_after_minutes": 8,
    "nag_cooldown_seconds": 75,
    "speak": False,  # say it out loud too
    "popup": True,

    # The AI: a small model that runs on this Mac through Ollama. "ai": False = no AI at all, built-in lines only.
    "ai": True,
    "model": "qwen3.5:4b-q4_K_M",
    "ollama_url": "http://localhost:11434",
    "ai_context_tokens": 8192,  # how much it can read at once; more needs more memory
    "ai_keep_loaded": "2m",  # how long the model stays in memory after answering
    "ai_judge": True,  # let it decide whether pages you didn't list are a waste
    "ai_judge_after_seconds": 30,
    "nudge_after_minutes": 1,
    "nudge_cooldown_minutes": 10,

    # Time here always counts as focus.
    "productive_apps": ["Code", "Cursor", "Terminal", "iTerm2", "Ghostty", "Warp", "Xcode", "PyCharm", "IntelliJ IDEA",
                        "Notion", "Obsidian", "Preview", "Microsoft Word", "Microsoft Excel", "Microsoft PowerPoint",
                        "Pages", "Numbers", "Keynote", "Figma", "Zotero", "Anki", "Canvas Student", "Zoom", "zoom.us",
                        "Microsoft Teams"],
    "productive_sites": ["docs.google.com", "drive.google.com", "github.com", "overleaf.com", "arxiv.org",
                         "scholar.google.com", "khanacademy.org", "coursera.org", "instructure.com", "canvas."],
    "productive_titles": [],
    # Never judged, never counted.
    "always_fine_apps": ["Finder", "System Settings", "Calendar", "Mail", "Slack", "loginwindow", "Spotify", "Music",
                         "Messages", "WhatsApp", "Signal", "Claude", "ChatGPT", "Python", "python3"],
    "warn_apps": ["Discord"],  # never closed: a warning when they come to the front
    "warn_sites": ["discord.com"],
    "warn_cooldown_minutes": 2,
    "warn_repeat_minutes": 5,

    # The morning briefing.
    "morning_briefing": True,
    "morning_takeover": True,  # full screen until you press Start my day; False = a browser tab
    "morning_after_hour": 5,
    "earliest_deadline_hour": 12,  # she never sets you a deadline before this
    "latest_deadline_hour": 22,  # ...or after this
    "resume_path": "",  # optional: she reads it and says what's weak
    "about_me_path": str(HOME / "about_me.md"),  # optional notes about you for the briefing
    "benchmarks_dir": str(HOME / "benchmarks"),  # optional: profiles (PDF/text) of people you want to be compared to
    "deadlines_path": str(HOME / "deadlines.json"),  # optional: see deadlines.example.json
    "app_notes": {},  # what an app is for, e.g. {"Safari": "reading papers"}, so the briefing reads its minutes right
    "morning_links": [],  # pages to open with the briefing

    "calendar_ics_url": "",
    "calendar_web_url": "https://calendar.google.com/calendar/r/day",
    "open_calendar_in_morning": False,
    "event_reminder_minutes": 2,
    "calendar_tasks": True,

    "fun_earn_every_minutes": 25,
    "fun_minutes_per_block": 5,
    "fun_bank_max": 60,
    "celebration_pages": True,
    "extra_rewards": {"small": [], "big": []},  # your own, as ["text", from hour, to hour], e.g. ["Boba", 11, 21]
    "reward_rules": [  # the AI that invents your rewards never breaks these
        "Nothing that needs a shop, restaurant or daylight after 9 PM",
        "Cheap or free; nothing over $20",
    ],
    "bridge_port": 47648,  # the settings page, reachable from this Mac only
}


PERSONA = (
    "You are the user's tiger mom: fiercely ambitious, impossible to impress, secretly proud. You roast out of "
    "love, and you are genuinely funny.\n"
    "How your jokes work:\n"
    "- Specific beats generic. Build the joke on the facts you're given: the site, the time, what the calendar "
    "says they should be doing, their tasks, their numbers. A joke that could be said to anyone is a bad joke.\n"
    "- Deadpan and understatement. Mock-politeness that turns. Fake bookkeeping ('that's 4 tries; I'm keeping "
    "a spreadsheet'). Rhetorical questions you answer yourself. Absurd but true comparisons.\n"
    "- Put the punch at the end. One joke per line, not three. Short.\n"
    "- Never invent what they were doing or anything else not in the facts: no imagined cat videos, no "
    "spreadsheets you assigned, no fake statistics, and no number that isn't in the facts. Never invent facts "
    "about real named people.\n"
    "- Avoid tired lines: 'I'm not angry, I'm disappointed', 'your competition is working right now', "
    "'dopamine hit', 'touch grass'.\n"
    "- Never mock things they can't change: looks, identity, ethnicity, health, family circumstances.\n"
    "- Plain text only: no emoji, no hashtags, no quotation marks around the line.\n"
    "The shape of a good line (never reuse these):\n"
    "- Fourth try. I'm starting to think you and the block page are in a relationship.\n"
    "- 3 PM on a Wednesday and the report is still just a rumor to you."
)

BROWSERS = {
    "Google Chrome": "chrome", "Arc": "chrome", "Brave Browser": "chrome",
    "Microsoft Edge": "chrome", "Chromium": "chrome", "Safari": "safari",
}

CANNED_NAGS = [  # used when the local model is down or slow; {site}, {name}
    "{site} again. Bold strategy. Let's see if it pays off. (It won't.)",
    "I'd ask what you're looking for on {site}, but we both know it isn't there.",
    "{site} has never once gotten anyone promoted. I checked.",
    "Your hands typed {site} all by themselves? Remarkable. Now make them type something useful.",
    "{site} is not a break. A break comes after working.",
    "If {site} paid you per visit, you could retire.",
    "Ah, {site}. Where 'one minute' goes to die.",
    "You and {site} need to see other people. Specifically, your to-do list.",
    "{name}, I've seen your task list. {site} is not on it. I looked twice.",
    "Interesting choice. Wrong, but interesting.",
]
CANNED_ROASTS = [
    "Your to-do list is a great start. Of a to-do list.",
    "Talent got you this far. Talent is not going to do the boring part for you.",
    "I'm not saying you're behind. I'm saying ahead is that way, and you're facing the couch.",
    "You have so much potential. It's been sitting there unused so long it's getting a tan.",
    "Somewhere a kid with half your laptop and twice your focus is shipping. Wave hello.",
]

# ---------------------------------------------------------------- utilities

def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text()))
    return cfg


_state_lock = threading.Lock()


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def update_state(fn):
    with _state_lock:
        s = load_state()
        fn(s)
        HOME.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1))
        tmp.replace(STATE_PATH)
        return s


DAY_START_HOUR = 2  # midnight to 2 AM still counts as the day before (late nights belong to that day)


def day_of(t: dt.datetime | None = None) -> dt.date:
    """Which Tiger Mom day a moment belongs to: days run from 2 AM to 2 AM."""
    return ((t or dt.datetime.now()) - dt.timedelta(hours=DAY_START_HOUR)).date()


def today_date() -> dt.date:
    return day_of()


def today() -> str:
    return today_date().isoformat()


def day_hour(t: dt.datetime | None = None) -> int:
    """Hours into the Tiger Mom day on the clock's scale: 1 AM after a late night is hour 25, not 1."""
    h = (t or dt.datetime.now()).hour
    return h + 24 if h < DAY_START_HOUR else h


def keep_days(by_day: dict | None, d: str, value, n: int = 90) -> dict:
    """A per-day record, trimmed to the last n days."""
    out = {k: v for k, v in (by_day or {}).items() if k > (today_date() - dt.timedelta(days=n)).isoformat()}
    out[d] = value
    return out


def load_activity() -> dict:
    try:
        return json.loads(ACTIVITY.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


class Activity:
    """What you actually did, for the morning report: seconds per hour of the day (focus / waste / chat /
    other) and per app or site. Kept in memory and written once a minute, so the disk isn't hit every tick."""

    def __init__(self):
        self.buf: dict = {}
        self.last_flush = time.time()
        self.lock = threading.Lock()

    def add(self, kind: str, label: str, secs: float, hour: int | None = None):
        d, h = today(), str(dt.datetime.now().hour if hour is None else hour)
        with self.lock:
            day = self.buf.setdefault(d, {})
            hb = day.setdefault("h", {}).setdefault(h, {})
            hb[kind] = hb.get(kind, 0) + secs
            if label:
                lb = day.setdefault(kind, {})
                label = label[:60]
                lb[label] = lb.get(label, 0) + secs
        if time.time() - self.last_flush > 60:
            self.flush()

    def flush(self):
        with self.lock:
            buf, self.buf, self.last_flush = self.buf, {}, time.time()
        if not buf:
            return

        def merge(dst, src):
            for k, v in src.items():
                if isinstance(v, dict):
                    merge(dst.setdefault(k, {}), v)
                else:
                    dst[k] = dst.get(k, 0) + v
        with _state_lock:
            data = load_activity()
            merge(data, buf)
            cutoff = (today_date() - dt.timedelta(days=400)).isoformat()
            data = {k: v for k, v in data.items() if k > cutoff}
            tmp = ACTIVITY.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            tmp.replace(ACTIVITY)


ACT = Activity()


def osa(*lines: str, args: list[str] | None = None) -> str:
    cmd = ["osascript"]
    for ln in lines:
        cmd += ["-e", ln]
    cmd += args or []
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        return r.stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def to_inbox(entry: dict):
    """Hand something to the running daemon's screen (side tab or toast). Works from any process."""
    HOME.mkdir(parents=True, exist_ok=True)
    with open(INBOX, "a") as f:
        f.write(json.dumps({"t": time.time(), **entry}) + "\n")


def notify(msg: str, title: str = "Tiger Mom", sound: str = "Basso", rate: int | None = None):
    """A banner. By default Tiger Mom draws it herself (top-right corner, with the sound): macOS notifications
    from a background script are easy to lose to notification settings and Focus. "banners": "macos" uses those."""
    if load_config().get("banners", "own") == "macos":
        osa("on run argv",
            "display notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)",
            "end run", args=[msg, title, sound])
        return
    to_inbox({"text": msg, "title": title, "toast": True, **({"rate": rate} if rate else {})})
    snd = Path(f"/System/Library/Sounds/{sound}.aiff")
    if sound and snd.exists():
        subprocess.Popen(["afplay", str(snd)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def speak(msg: str, cfg: dict):
    """Everything Tiger Mom 'says'. It goes to her inbox, which the daemon shows as a tab on the side of the
    screen (this works from any process, e.g. `tiger-mom roast`). Out loud too only if speak is on."""
    if cfg.get("popup", True):
        to_inbox({"text": msg})
    if cfg.get("speak"):
        subprocess.Popen(["say", msg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def inbox_tail(n: int = 5) -> list[dict]:
    try:
        lines = INBOX.read_text().splitlines()[-n * 20:]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        if not m.get("toast") and m.get("text"):
            out.append(m)
    return out[-n:]


def front_app() -> str:
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        out = subprocess.run(["lsappinfo", "info", "-only", "name", asn],
                             capture_output=True, text=True, timeout=3).stdout
    except subprocess.TimeoutExpired:
        return ""
    m = re.search(r'"LSDisplayName"="(.*)"', out)
    # Some apps hide characters in their name (WhatsApp starts with an invisible left-to-right mark),
    # which would make "WhatsApp" in your config never match. Drop them.
    return "".join(c for c in m.group(1) if unicodedata.category(c) != "Cf").strip() if m else ""


def idle_seconds() -> float:
    out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True).stdout
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else 0.0


def active_tab(app: str) -> tuple[str, str]:
    kind = BROWSERS.get(app)
    if kind == "chrome":
        out = osa(f'tell application "{app}" to return (URL of active tab of front window) '
                  f'& linefeed & (title of active tab of front window)')
    elif kind == "safari":
        out = osa('tell application "Safari" to return (URL of front document) & linefeed & (name of front document)')
    else:
        return "", ""
    url, _, title = out.partition("\n")
    return url, title


def close_tab(app: str):
    kind = BROWSERS.get(app)
    if kind == "chrome":
        osa(f'tell application "{app}" to close active tab of front window')
    elif kind == "safari":
        osa('tell application "Safari" to close current tab of front window')


def redirect_tab(app: str, url: str):
    kind = BROWSERS.get(app)
    if kind == "chrome":
        osa("on run argv", f'tell application "{app}" to set URL of active tab of front window to (item 1 of argv)',
            "end run", args=[url])
    elif kind == "safari":
        osa("on run argv", 'tell application "Safari" to set URL of front document to (item 1 of argv)',
            "end run", args=[url])


def quit_app(app: str):
    osa("on run argv", "tell application (item 1 of argv) to quit", "end run", args=[app])


BLOCK_LINES = [
    "No.",
    "Nice try. Genuinely. The typing speed was impressive.",
    "{site} is closed today. And tomorrow. Ask again never.",
    "You didn't want {site}. You wanted to avoid the hard thing. Go do the hard thing.",
    "This page has been replaced with something more useful: your conscience.",
    "The thing you're avoiding takes 20 minutes. {site} takes 3 hours. I did the math so you don't have to.",
    "I blocked {site} so future you would stop sending me angry emails.",
]


def blocked_url(label: str, attempts: int, break_left: int) -> str:
    line = fresh(BLOCK_LINES).format(site=label)
    fun = int(load_state().get("fun_bank", 0))
    q = urlencode({"site": label, "n": attempts, "line": line, "left": break_left, "fun": fun})
    return (HOME / "blocked.html").as_uri() + "?" + q


def break_left(cfg: dict) -> int:
    used = load_state().get("breaks", {}).get(today(), 0)
    return max(0, int(cfg["break_minutes_per_day"] - used))


REELS_RE = re.compile(r"instagram\.com/([^/?#]+/)?reels?(/|$|\?)")


def classify(app: str, url: str, title: str, cfg: dict) -> str | None:
    """Return a label for what you're wasting time on, or None if it's fine."""
    if app in cfg["blocked_apps"]:
        return app
    if not url:
        return None
    if cfg["block_reels"] and REELS_RE.search(url):
        return "Instagram Reels"
    host = (urlparse(url).hostname or "").lower()
    if any(host == a or host.endswith("." + a) for a in cfg["allowed_sites"]):
        return None
    for site in cfg["blocked_sites"]:
        if host == site or host.endswith("." + site):
            hay = f"{url} {title}".lower()
            if any(a.lower() in hay for a in cfg["allowed_if_url_or_title_contains"]):
                return None
            return site
    return None


def open_urls(urls: list[str]):
    for u in urls:
        subprocess.run(["open", u])
        time.sleep(0.4)


# ---------------------------------------------------------------- local model (Ollama)

def ask_llm(cfg: dict, prompt: str, *, schema: dict | None = None, timeout: int = 90,
            max_tokens: int = 300, temperature: float = 0.9, system: str | None = None) -> str | None:
    """Ask the local model. Returns None if Ollama is down or slow, so callers fall back to canned text."""
    if not cfg.get("ai", True):
        return None
    body = {
        "model": cfg["model"],
        "keep_alive": cfg.get("ai_keep_loaded", "2m"),  # give the memory back soon after
        "stream": False,
        "think": False,  # we want the roast, not the deliberation
        "messages": [{"role": "system", "content": system or PERSONA}, {"role": "user", "content": prompt}],
        "options": {"temperature": temperature, "num_predict": max_tokens,
                    "num_ctx": int(cfg.get("ai_context_tokens", 8192))},
    }
    if schema:
        body["format"] = schema
    req = urllib.request.Request(cfg["ollama_url"].rstrip("/") + "/api/chat",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = json.loads(r.read())["message"]["content"]
    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as e:
        log("local model unavailable:", repr(e))
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    return text or None


RECENT_LINES: list[str] = []  # her last lines, so she doesn't tell the same joke twice in a row


def remember(line: str) -> str:
    RECENT_LINES.append(line)
    del RECENT_LINES[:-12]
    return line


def fresh(pool: list[str]) -> str:
    """A canned line she hasn't said recently."""
    unused = [x for x in pool if x not in RECENT_LINES] or pool
    return remember(random.choice(unused))


def not_again() -> str:
    """Prompt text: her recent lines, which the model must not repeat or rephrase."""
    if not RECENT_LINES:
        return ""
    return "Don't repeat or rephrase any of your recent lines:\n" + "\n".join(f"- {x}" for x in RECENT_LINES[-6:])


def mom_facts(cfg: dict, pick: int | None = None) -> str:
    """True facts about right now, for her jokes to be built on. Nothing here is invented.
    pick: keep the time plus a random `pick` of the others, so she doesn't lean on the same fact every time."""
    st = load_state()
    xp = int(st.get("xp", 0))
    lvl, rname, _ = rank(xp)
    tasks = st.get("orders", {}).get(today(), [])
    left = [o["text"] for o in tasks if not o["done"]]
    facts = [
        f"It is {dt.datetime.now():%A %-I:%M %p}.",
        f"Calendar: {CAL.summary()}.",
        focus_line(cfg),
        ("Personal records: " + ", ".join(f"{n} {load_state()['records'].get(k, 0)}" for k, n, _, _ in RECORDS) + "."
         if load_state().get("records") else "No personal records yet."),
        (f"Unbroken focus right now: {int(combo()[0])} minutes (XP combo x{combo()[1]})." if combo()[0] >= 1
         else "No focus combo going right now."),
        f"Level {lvl} ('{rname}'), {xp} XP. Streak: {streak()} days.",
        (f"To reach Level {lvl + 1} they need: {gates_text(st)}." if lvl < TIGER_LEVEL
         else "They are a Tiger, the top level."),
        (f"Tasks still not done today ({len(left)}): " + "; ".join(left[:3]) + "."
         if left else "All of today's tasks are done." if tasks else "No tasks written down today."),
    ]
    if cfg["goals"]:
        facts.append(f"Their goals: {cfg['goals']}")
    if pick is not None:
        facts = facts[:1] + random.sample(facts[1:], min(pick, len(facts) - 1))
    return "\n".join(facts)


def ollama_status(cfg: dict) -> str:
    if not cfg.get("ai", True):
        return "AI is off (built-in lines)"
    try:
        with urllib.request.urlopen(cfg["ollama_url"].rstrip("/") + "/api/tags", timeout=3) as r:
            names = [m["name"] for m in json.loads(r.read()).get("models", [])]
    except (urllib.error.URLError, TimeoutError):
        return "Ollama isn't running (built-in lines until it is)"
    return f"{cfg['model']} ready" if cfg["model"] in names else f"Ollama up, but {cfg['model']} not pulled"


# ---------------------------------------------------------------- calendar

def hm(t: dt.datetime) -> str:
    return t.strftime("%-I:%M%p").lower().replace(":00", "")


def parse_today(data: bytes, start: dt.datetime | None = None) -> list[dict]:
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(data)
    start = start or dt.datetime.combine(dt.date.today(), dt.time.min).astimezone()
    end = start + dt.timedelta(days=1)
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        title = str(ev.get("SUMMARY", "(busy)")).strip() or "(busy)"
        s = ev.get("DTSTART").dt
        if not isinstance(s, dt.datetime):
            out.append({"title": title, "all_day": True, "start": start, "end": end, "where": ""})
            continue
        s = s.astimezone()  # aware -> local; naive is taken as local
        e = ev.get("DTEND").dt if ev.get("DTEND") else None
        e = e.astimezone() if isinstance(e, dt.datetime) else s + dt.timedelta(hours=1)
        out.append({"title": title, "all_day": False, "start": s, "end": e, "where": str(ev.get("LOCATION", ""))})
    out.sort(key=lambda x: (not x["all_day"], x["start"]))
    return out


class Calendar:
    """Today's events from your Google Calendar's private iCal link, refreshed every 15 minutes."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events: list[dict] = []
        self.fetched = 0.0
        self.day = None
        self.error = ""

    def refresh(self, cfg: dict, force: bool = False):
        url = cfg.get("calendar_ics_url", "").strip()
        if not url:
            with self.lock:
                self.events, self.error, self.day = [], "no calendar link yet", None
            return
        if not force and self.day == today() and time.time() - self.fetched < 900:
            return
        cache = HOME / "calendar.ics"
        err = ""
        try:
            req = urllib.request.Request(url.replace("webcal://", "https://", 1), headers={"User-Agent": "tigermom"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            cache.write_bytes(data)
            os.chmod(cache, 0o600)
        except (urllib.error.URLError, TimeoutError, ValueError) as ex:
            data = cache.read_bytes() if cache.exists() else b""
            err = f"couldn't fetch calendar ({ex!r})"
        try:
            events = parse_today(data) if data else []
        except Exception as ex:
            events, err = [], f"couldn't read calendar ({ex!r})"
        if err:
            log(err)
        with self.lock:
            self.events, self.fetched, self.day, self.error = events, time.time(), today(), err

    def snapshot(self):
        now = dt.datetime.now().astimezone()
        with self.lock:
            evs = list(self.events)
        timed = [e for e in evs if not e["all_day"]]
        current = [e for e in timed if e["start"] <= now < e["end"]]
        upcoming = [e for e in timed if e["start"] > now]
        return evs, current, upcoming

    def summary(self) -> str:
        """One line for prompts: what you're supposed to be doing."""
        evs, current, upcoming = self.snapshot()
        if not evs and self.error:
            return "unknown (calendar not connected)"
        parts = []
        if current:
            parts.append("right now: " + "; ".join(f"{e['title']} until {hm(e['end'])}" for e in current))
        else:
            parts.append("right now: nothing scheduled")
        if upcoming:
            parts.append("next: " + "; ".join(f"{e['title']} at {hm(e['start'])}" for e in upcoming[:3]))
        return ". ".join(parts)

    def agenda(self) -> list[str]:
        evs, _, _ = self.snapshot()
        return [(f"All day  {e['title']}" if e["all_day"] else f"{hm(e['start'])}–{hm(e['end'])}  {e['title']}")
                for e in evs]


CAL = Calendar()

CAL_TASK_SKIP = ["flight", "train to", "bus to", "drive to", "doctor", "dentist", "appointment", "birthday",
                 "lunch", "dinner", "breakfast", "sleep", "class", "lecture", "discussion"]


CAL_REST = re.compile(r"^\s*(break|wind[ -]?down|rest|nap|walk|free time|chill|shower|commute|travel)\b"
                      r"|\b(concert|band|party|movie|game night|church|temple|gym|workout|family)\b", re.I)


def day_clock(t: dt.datetime) -> float:
    """A moment as hours on today's day scale: 1:30 AM after midnight is 25.5."""
    t = t.astimezone().replace(tzinfo=None)
    return (t - dt.datetime.combine(today_date(), dt.time())).total_seconds() / 3600


def calendar_blocks(cfg: dict, work_only: bool = True) -> list[dict]:
    """Today's timed calendar events (the Tiger Mom day, 2 AM to 2 AM). Always skipped: all-day events, flights,
    doctor visits, meals, classes. work_only also leaves out breaks, wind-down, concerts and the like."""
    cache = HOME / "calendar.ics"
    if not cache.exists():
        return []
    start = dt.datetime.combine(today_date(), dt.time(DAY_START_HOUR)).astimezone()
    skip = [k.lower() for k in cfg.get("calendar_task_skip", CAL_TASK_SKIP)]
    out = []
    try:
        evs = parse_today(cache.read_bytes(), start)
    except Exception as ex:
        log("calendar read error:", repr(ex))
        return []
    for e in evs:
        t = e["title"]
        if e["all_day"] or e["start"] < start or any(k in t.lower() for k in skip) \
                or (work_only and CAL_REST.search(t)):
            continue
        out.append({"title": t, "start": e["start"], "end": e["end"], "h0": day_clock(e["start"]),
                    "h1": day_clock(e["end"]), "mins": (e["end"] - e["start"]).total_seconds() / 60,
                    "key": f"{t}|{e['start'].isoformat()}", "text": f"{hm(e['start'])}–{hm(e['end'])}  {t}"})
    return out


def calendar_tasks(cfg: dict) -> list[tuple[str, str]]:
    """Today's calendar blocks as (key, task text): work, breaks and plans like a concert."""
    if not cfg.get("calendar_tasks", True):
        return []
    return [(b["key"], b["text"]) for b in calendar_blocks(cfg, work_only=False)]


def sync_calendar_tasks(cfg: dict):
    """Puts today's calendar blocks on the task list (ticked like any task), drops ones you deleted or moved
    (unless already done), and leaves everything else alone."""
    d, st = today(), load_state()
    want = [(k, x) for k, x in calendar_tasks(cfg) if k not in st.get("cal_skip", {}).get(d, [])]
    keys = {k for k, _ in want}
    tasks = st.get("orders", {}).get(d, [])
    have = {t.get("cal") for t in tasks if t.get("cal")}
    stale = [t for t in tasks if t.get("cal") and t["cal"] not in keys and not t["done"]]
    if keys <= have and not stale:
        return

    def f(s):
        ts = s.setdefault("orders", {}).setdefault(d, [])
        ts[:] = [t for t in ts if not t.get("cal") or t["cal"] in keys or t["done"]]
        got = {t.get("cal") for t in ts}
        ts.extend({"text": text, "done": False, "cal": k} for k, text in want if k not in got)
        ts[:] = [t for t in ts if not t.get("cal")] + sorted((t for t in ts if t.get("cal")),
                                                              key=lambda t: t["cal"].rsplit("|", 1)[-1])
    update_state(f)
    log("calendar tasks:", ", ".join(t for k, t in want if k not in have) or "(removed moved events)")


# ---------------------------------------------------------------- morning

def strings(*names: str) -> dict:
    return {"type": "object", "properties": {n: {"type": "string"} for n in names}, "required": list(names),
            "additionalProperties": False}


OPENING_SCHEMA = strings("headline", "verdict", "closing")
ORDERS_SCHEMA = {"type": "object", "properties": {"orders": {"type": "array", "items": {"type": "string"},
                                                              "minItems": 3, "maxItems": 3}},
                 "required": ["orders"], "additionalProperties": False}
RESUME_SCHEMA = {
    "type": "object",
    "properties": {
        "weak_spots": {"type": "array", "items": strings("line", "missing"), "minItems": 3, "maxItems": 3},
        "comparisons": {"type": "array", "minItems": 2, "maxItems": 3,
                        "items": strings("benchmark", "they_have", "you_have", "close_the_gap")},
    },
    "required": ["weak_spots", "comparisons"],
    "additionalProperties": False,
}


def file_text(path: Path, limit: int = 12000) -> str:
    """Plain text of a resume / LinkedIn PDF export, since the local model can't read PDFs."""
    if path.suffix.lower() == ".pdf":
        try:
            import logging
            from pypdf import PdfReader
            logging.getLogger("pypdf").setLevel(logging.ERROR)
            text = "\n".join(pg.extract_text() or "" for pg in PdfReader(str(path)).pages)
        except Exception as e:  # missing pypdf, encrypted or broken PDF
            log(f"couldn't read {path.name}: {e!r}")
            return ""
    else:
        text = path.read_text(errors="ignore")
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
    return text[:limit]


def waste_summary(day: str) -> dict:
    return load_state().get("waste", {}).get(day, {})


def fmt_mins(sec: float) -> str:
    return f"{int(sec // 60)} min"


def hour_name(h: int) -> str:
    return dt.time(h % 24).strftime("%-I %p")


def period(cfg: dict, days: list[str]) -> dict:
    """Everything worth knowing about a stretch of days: what you focused on, where time leaked, when you work
    best, tasks you keep pushing. Only days with data count."""
    st, act = load_state(), load_activity()
    have = sorted(d for d in days if d in st.get("focus", {}) or d in act or d in st.get("attempts", {}))
    goal = cfg["daily_focus_goal_minutes"]
    out = {"days": len(have), "span": len(days), "list": have}
    if not have:
        return out
    m = lambda secs: round(secs / 60)  # noqa: E731

    def total(src: dict) -> dict:
        t: dict = {}
        for d in have:
            for k, v in src.get(d, {}).items():
                t[k] = t.get(k, 0) + v
        return dict(sorted(t.items(), key=lambda x: -x[1]))

    focus = {d: m(st.get("focus", {}).get(d, 0)) for d in have}
    out["focus_by_day"] = focus
    out["focus_total"] = sum(focus.values())
    out["focus_avg"] = round(out["focus_total"] / len(have))
    out["goal_days"] = sum(v >= goal for v in focus.values())
    if len(have) > 1:
        out["best_day"] = max(focus.items(), key=lambda x: x[1])
        out["worst_day"] = min(focus.items(), key=lambda x: x[1])
    by_app = total({d: act.get(d, {}).get("focus", {}) for d in have})
    out["focus_on"] = {k: m(v) for k, v in list(by_app.items())[:6] if m(v) >= 1}
    out["focus_tracked"] = m(sum(by_app.values()))  # per-app tracking started later than the totals
    out["wasted_on"] = {k: m(v) for k, v in list(total(st.get("waste", {})).items())[:6] if m(v) >= 1}
    out["wasted"] = sum(m(v) for v in total(st.get("waste", {})).values())
    out["chat_on"] = {k: m(v) for k, v in list(total({d: act.get(d, {}).get("chat", {}) for d in have}).items())[:4]
                      if m(v) >= 1}
    out["tries"] = total(st.get("attempts", {}))
    hours: dict = {}
    for d in have:
        for h, kinds in act.get(d, {}).get("h", {}).items():
            for k, v in kinds.items():
                hours.setdefault(int(h), {}).setdefault(k, 0)
                hours[int(h)][k] += v
    out["hours"] = {h: {k: m(v) for k, v in kinds.items()} for h, kinds in sorted(hours.items())}
    by_focus = sorted(((h, k.get("focus", 0)) for h, k in out["hours"].items()), key=lambda x: -x[1])
    out["best_hours"] = [h for h, v in by_focus[:3] if v >= 5]
    by_waste = sorted(((h, k.get("waste", 0)) for h, k in out["hours"].items()), key=lambda x: -x[1])
    out["leak_hours"] = [h for h, v in by_waste[:2] if v >= 5]
    if len(have) >= 10:
        wd: dict = {}
        for d, v in focus.items():
            wd.setdefault(dt.date.fromisoformat(d).strftime("%A"), []).append(v)
        week = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        out["weekday_avg"] = {k: round(sum(wd[k]) / len(wd[k])) for k in week if k in wd}
    tasks = [(d, o) for d in have for o in st.get("orders", {}).get(d, [])]
    out["tasks_done"], out["tasks_total"] = sum(o["done"] for _, o in tasks), len(tasks)
    undone, last = {}, {}
    done_on = {}  # task text -> last day it was ticked
    for d, o in tasks:
        if o["done"]:
            done_on[o["text"].strip().lower()] = max(d, done_on.get(o["text"].strip().lower(), ""))
    for d, o in tasks:
        k = o["text"].strip().lower()
        if o["done"] or done_on.get(k, "") > d:
            continue  # ticked, or finished on a later day
        undone[o["text"]] = undone.get(o["text"], 0) + 1
        last[o["text"]] = max(d, last.get(o["text"], ""))
    out["undone"] = dict(sorted(undone.items(), key=lambda x: -x[1])[:5])
    out["undone_last"] = {k: last[k] for k in out["undone"]}
    xd = st.get("xp_days", {})
    if any(d in xd for d in have):
        end = max((xd[d] for d in xd if d <= have[-1]), default=0)
        start = max((xd[d] for d in xd if d < have[0]), default=None)
        out["xp_gained"] = end - start if start is not None else None
    out["best_combo"] = m(max((st.get("zone_best", {}).get(d, 0) for d in have), default=0))
    ql = st.get("quest_log", {})
    out["quests"] = sum(ql.get(d, {}).get("done", 0) for d in have)
    out["drops"] = sum(sum(st.get("drops", {}).get(d, {}).values()) for d in have)
    out["breaks"] = sum(st.get("breaks", {}).get(d, 0) for d in have)
    return out


def period_text(name: str, p: dict, goal: int) -> str:
    """The same numbers as plain text, for the model. It's told to use only these."""
    if not p["days"]:
        return f"{name}: no data."
    hm_ = lambda d: ", ".join(f"{k} {v} min" for k, v in d.items()) or "none"  # noqa: E731
    lines = [f"{name} ({p['days']} day{'s' if p['days'] != 1 else ''} of data):",
             f"- Focus: {p['focus_total']} min total, {p['focus_avg']} min/day average, goal ({goal}) hit on "
             f"{p['goal_days']} of {p['days']} days."]
    if "best_day" in p:
        lines.append(f"- Best day {dt.date.fromisoformat(p['best_day'][0]):%a %b %-d} ({p['best_day'][1]} min), "
                     f"worst {dt.date.fromisoformat(p['worst_day'][0]):%a %b %-d} ({p['worst_day'][1]} min).")
    lines.append(f"- Focus went to: {hm_(p['focus_on'])}."
                 + (f" (Only {p['focus_tracked']} of the {p['focus_total']} focus minutes have a per-app breakdown; "
                    "the rest predates that tracking. Say so rather than guessing.)"
                    if p["focus_tracked"] < 0.8 * p["focus_total"] else ""))
    notes = {k: v for k, v in load_config().get("app_notes", {}).items() if k in p["focus_on"]}
    if notes:
        lines.append("- What those apps are for (my word, trust it): " + "; ".join(f"{k} = {v}" for k, v in notes.items()) + ".")
    lines.append(f"- Time judged wasted: {p['wasted']} min ({hm_(p['wasted_on'])}).")
    if p["chat_on"]:
        lines.append(f"- Chat apps in front: {hm_(p['chat_on'])}.")
    if p["tries"]:
        lines.append("- Tried to open blocked sites: " + ", ".join(f"{k} x{v}" for k, v in p["tries"].items()) + ".")
    if p["best_hours"]:
        lines.append("- Most focused hours: " + ", ".join(hour_name(h) for h in p["best_hours"]) + ".")
    if p["leak_hours"]:
        lines.append("- Hours with the most wasted time: " + ", ".join(hour_name(h) for h in p["leak_hours"]) + ".")
    if "weekday_avg" in p:
        lines.append("- Average focus by weekday: " + ", ".join(f"{k} {v}" for k, v in p["weekday_avg"].items()) + ".")
    lines.append(f"- Tasks: {p['tasks_done']} of {p['tasks_total']} done."
                 + (" Left undone: " + "; ".join(f"'{k}'" + (f" ({v} days)" if v > 1 else "")
                                                  for k, v in p["undone"].items()) + "." if p["undone"] else ""))
    if p.get("xp_gained") is not None:
        lines.append(f"- XP gained: {p['xp_gained']}.")
    lines.append(f"- Longest unbroken focus: {p['best_combo']} min. Quests done: {p['quests']}. "
                 f"Breaks taken: {p['breaks']} min.")
    return "\n".join(lines)


def history(cfg: dict, ref: dt.date | None = None) -> dict:
    """Yesterday, the last 7 days and the last 30 days before `ref` (normally today), plus the week before
    for a trend. Bigger windows appear as the data builds up."""
    ref = ref or today_date()
    back = lambda a, b: [(ref - dt.timedelta(days=i)).isoformat() for i in range(a, b + 1)]  # noqa: E731
    return {"yesterday": period(cfg, back(1, 1)), "week": period(cfg, back(1, 7)),
            "prev_week": period(cfg, back(8, 14)), "month": period(cfg, back(1, 30))}


def history_text(cfg: dict, h: dict) -> str:
    goal = cfg["daily_focus_goal_minutes"]
    parts = [period_text("YESTERDAY", h["yesterday"], goal)]
    if h["week"]["days"] >= 2:
        parts.append(period_text("LAST 7 DAYS", h["week"], goal))
        if h["prev_week"]["days"] >= 3:
            parts.append(f"Trend: average focus {h['prev_week']['focus_avg']} min/day the week before, "
                         f"{h['week']['focus_avg']} min/day last week.")
    if h["month"]["days"] >= 8:
        parts.append(period_text("LAST 30 DAYS", h["month"], goal))
    total = h["month"]["days"]
    parts.append(f"(Tracking has {total} day{'s' if total != 1 else ''} of data so far; weekly patterns need 2+, "
                 "monthly 8+. Don't claim patterns the data can't support.)")
    return "\n\n".join(parts)


def auto_patterns(h: dict) -> list[str]:
    """Plain observations straight from the numbers, for when the model is offline."""
    p = h["week"] if h["week"]["days"] >= 2 else h["yesterday"]
    if not p["days"]:
        return ["No data yet. Leave me running today and tomorrow's report will be about you."]
    when = "last week" if p is h["week"] else "yesterday"
    out = []
    if p["best_hours"]:
        out.append(f"Your best focus {when} came around {hour_name(p['best_hours'][0])}. Put the hardest thing there.")
    if p["wasted_on"]:
        k, v = next(iter(p["wasted_on"].items()))
        out.append(f"{k} took {v} min {when}. " + (f"That's {v // 25} focus blocks." if v >= 50 else "I noticed."))
    if p["tries"]:
        k, v = next(iter(p["tries"].items()))
        out.append(f"You tried {k} {v} times {when}. It was blocked every time. Interesting hobby.")
    if p["undone"]:
        k, v = next(iter(p["undone"].items()))
        out.append(f"'{k}' didn't get done{f' on {v} days' if v > 1 else ''}. It's first today.")
    return out[:4]


def quick_report(cfg: dict, ref: dt.date | None = None) -> dict:
    """Shown the second you wake up: yesterday's numbers and plain observations, no model needed.
    The full briefing replaces it when the model is done."""
    ref = ref or today_date()
    ACT.flush()
    hist = history(cfg, ref)
    y = hist["yesterday"]
    yd = (ref - dt.timedelta(days=1)).isoformat()
    hit = y["days"] and y["focus_total"] >= cfg["daily_focus_goal_minutes"]
    return {
        "_source": "quick", "_loading": True, "_hist": hist, "_ref": ref.isoformat(), "_agenda": CAL.agenda(),
        "_waste": waste_summary(yd), "_tries": load_state().get("attempts", {}).get(yd, {}),
        "headline": (f"Good morning, {cfg['name'] or 'kid'}. "
                     + ("Yesterday you actually hit the goal. Don't get used to it." if hit else
                        "Here's what you did yesterday. Sit with it." if y["days"] else "Here's your day.")),
        "verdict": "", "yesterday_review": "", "patterns": auto_patterns(hist),
        "comparisons": [], "resume_red_flags": [], "todays_orders": [], "closing": "", "spoken_greeting": "",
    }


def deadlines(cfg: dict, ref: dt.date) -> dict:
    """Upcoming deadlines from deadlines.json. 'every_day' items get an order every day (between their optional
    'from' date and their due date); the rest share one rotating slot: a dated step due within two days takes it,
    otherwise the three nearest take turns, so conferences, applications and side projects all get days."""
    path = Path(cfg.get("deadlines_path") or DEFAULTS["deadlines_path"]).expanduser()
    try:
        items = json.loads(path.read_text()).get("items", []) if path.exists() else []
    except (json.JSONDecodeError, OSError) as ex:
        log("deadlines.json unreadable:", repr(ex))
        items = []
    up = []
    for x in items:
        try:
            due = dt.date.fromisoformat(x["due"])
            start = dt.date.fromisoformat(x["from"]) if x.get("from") else None
        except (KeyError, ValueError):
            continue
        if due < ref or (start and start > ref):
            continue
        steps = []
        for st in x.get("steps", []):
            try:
                steps.append((dt.date.fromisoformat(st["date"]), st["what"]))
            except (KeyError, ValueError, TypeError):
                pass
        nxt = min(((d, w) for d, w in steps if d >= ref), default=None)
        up.append({**x, "_due": due, "_left": (due - ref).days, "_next": nxt,
                   "_key": nxt[0] if nxt else due})
    up.sort(key=lambda x: x["_due"])
    daily = [x for x in up if x.get("every_day")]
    rest = sorted((x for x in up if not x.get("every_day")), key=lambda x: (x["_key"], x["_due"]))
    urgent = [x for x in rest if x["_next"] and (x["_next"][0] - ref).days <= 2]
    pick = urgent[:1] or ([rest[:3][ref.toordinal() % len(rest[:3])]] if rest else [])
    return {"all": up, "daily": daily, "conf": pick[0] if pick else None, "rest": rest}


def deadline_name(x: dict) -> str:
    return x.get("short") or x["name"]


def deadline_line(x: dict) -> str:
    when = f"due {x['_due']:%b %-d} ({x['_left']} day{'' if x['_left'] == 1 else 's'} left)"
    nxt = f"; next: {x['_next'][1]} by {x['_next'][0]:%b %-d}" if x.get("_next") else ""
    est = "" if x.get("confirmed", True) else " [date not confirmed]"
    return f"{deadline_name(x)}: {when}{nxt}{est}. {x.get('about', '')}".strip()


def deadline_step(x: dict, ref: dt.date | None = None) -> str:
    """The fallback order for one deadline: its next dated step if that's close, else its usual daily step."""
    ref = ref or today_date()
    left = f"{x['_left']} day{'' if x['_left'] == 1 else 's'} left"
    if x.get("_next") and (x["_next"][0] - ref).days <= 2:
        d = x["_next"][0]
        by = "today" if d == ref else "tomorrow" if d == ref + dt.timedelta(days=1) else f"by {d:%a %b %-d}"
        return f"{deadline_name(x)} ({left}): {x['_next'][1]}, {by}."
    nxt = f", next: {x['_next'][1]} by {x['_next'][0]:%b %-d}" if x.get("_next") else ""
    step = x.get("step") or ("write one section or run one experiment for the paper."
                             if x.get("kind") in ("ai", "quantum") else "one concrete step today.")
    return f"{deadline_name(x)} ({left}{nxt}): {step}"


def deadlines_text(dl: dict) -> str:
    if not dl["all"]:
        return ""
    focus = dl["daily"] + ([dl["conf"]] if dl["conf"] else [])
    shown = focus + [x for x in dl["rest"] if x is not dl["conf"]]
    return "MY DEADLINES:\n" + "\n".join("- " + deadline_line(x) for x in shown[:6]) + "\n"


LATE = re.compile(r"\b(?:11(?::[0-5]\d)?\s?PM|(?:12|[1-5])(?::[0-5]\d)?\s?AM)\b", re.I)  # too late to be an order
DL_STOP = {"today", "tomorrow", "before", "with", "your", "from", "that", "this", "days", "left", "one", "into", "after"}


def deadline_orders(orders: list, dl: dict, ref: dt.date | None = None) -> list:
    """Makes sure every 'every day' item and today's rotating item has an order, whatever the model wrote."""
    need = [(x, deadline_step(x, ref)) for x in dl["daily"]]
    if dl["conf"]:
        need.append((dl["conf"], deadline_step(dl["conf"], ref)))
    cap = min(5, max(3, len(need)))  # one per project, at most five
    if len(need) > cap:  # too many: the rotating slot goes first (unless its step is due)
        due_soon = dl["conf"] is not None and dl["conf"].get("_next") is not None and \
            (dl["conf"]["_next"][0] - (ref or today_date())).days <= 2
        if dl["conf"] is not None and not due_soon:
            need = [n for n in need if n[0] is not dl["conf"]]

        def soon(x):  # a dated step within two days outranks a routine daily order
            return x.get("_next") is not None and (x["_next"][0] - (ref or today_date())).days <= 2
        need = sorted(need, key=lambda n: not soon(n[0]))[:cap]
    orders = [str(o) for o in orders][:cap]

    def keys(x):  # words that name it: "Kaggle", "Quantum", "ICML" (never bare years)
        return [k.lower() for k in deadline_name(x).replace(":", " ").replace("+", " ").split()
                if not k.isdigit()][:2]

    def words(t):
        return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) >= 4 and w not in DL_STOP}

    steps = {id(x): words(f) for x, f in need}

    def names(o, xs):  # names the project, or clearly restates today's step for it
        return any(k in o.lower() for x in xs for k in keys(x)) or \
            any(len(words(o) & steps.get(id(x), set())) >= 3 for x in xs)
    rot = dl.get("rest") or [x for x in dl["all"] if not x.get("every_day")]
    urgent = dl["conf"] is not None and dl["conf"].get("_next") is not None and \
        (dl["conf"]["_next"][0] - (ref or today_date())).days <= 2
    used: set = set()
    picked = []  # (index into orders or None, text)
    for x, fallback in need:
        # any rotating item counts for the rotating slot, unless today's pick has a step due within two days
        ok_with = rot if (x is dl["conf"] and not urgent) else [x]
        hit = next((i for i, o in enumerate(orders) if i not in used and names(o, ok_with)), None)
        if hit is not None:
            used.add(hit)
        picked.append((hit, orders[hit] if hit is not None else fallback))
    extra = [(i, o) for i, o in enumerate(orders) if i not in used]  # the model's own extras, if there's room
    out = sorted((p for p in picked if p[0] is not None), key=lambda p: p[0]) \
        + [p for p in picked if p[0] is None]
    room = cap - len(out)
    out = sorted(out + extra[:max(room, 0)], key=lambda p: 99 if p[0] is None else p[0])
    return [o for _, o in out][:cap]


def report_limits(cfg: dict, hist: dict) -> dict:
    """What one day can realistically hold, from your own numbers."""
    p = hist["week"] if hist["week"]["days"] >= 2 else hist["yesterday"]
    lim = {"deadline": int(cfg.get("earliest_deadline_hour", 12)),
           "latest": int(cfg.get("latest_deadline_hour", 22)), "best_hours": p.get("best_hours", [])[:2]}
    return lim


PEAK = re.compile(r"\b(\d{1,2}) (AM|PM)(?: focus)? (?:peak|window|hours?)\b", re.I)
DEADLINE = re.compile(r"\b(before|by)\s+(\d{1,2})(?::(\d\d))?\s*(AM|PM)\b", re.I)


def realistic(text: str, lim: dict) -> str:
    """Pulls an order back into one day: deadlines that are too early or too late move to sane hours."""
    def due(m):
        h = int(m[2]) % 12 + (12 if m[4].upper() == "PM" else 0)
        return f"{m[1]} {hour_name(lim['deadline'])}" if h < lim["deadline"] else m[0]
    text = DEADLINE.sub(due, text)
    text = LATE.sub(hour_name(lim["latest"]), text)

    def wrong_peak(sentence):  # "Use your 8 AM focus peak" when 8 AM isn't one of your best hours: drop it
        for m in PEAK.finditer(sentence):
            if lim["best_hours"] and int(m[1]) % 12 + (12 if m[2].upper() == "PM" else 0) not in lim["best_hours"]:
                return True
        return False
    keep = [x for x in re.split(r"(?<=[.!?])\s+", text) if not wrong_peak(x)]
    return " ".join(keep) if keep else text


def ask_json(cfg: dict, prompt: str, schema: dict, **kw) -> dict:
    """ask_llm with a schema, as a dict ({} when the model is off, slow or makes a mess)."""
    raw = ask_llm(cfg, prompt, schema=schema, **kw)
    try:
        got = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        log("bad JSON from the model")
        got = {}
    return got if isinstance(got, dict) else {}


NUMBER_WORDS = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                           "fifteen sixteen seventeen eighteen nineteen twenty".split(), 2)}
NUMBER_WORDS.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100, dozen=12)
NUMBER = re.compile(r"\d+(?:,\d{3})*|\b(?:" + "|".join(NUMBER_WORDS) + r")\b", re.I)


MONTH = re.compile(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)


def months_in(text: str) -> set[str]:
    """Months named in a text. "may" only counts with a capital: it's usually the verb."""
    return {m.lower() for m in MONTH.findall(text) if m != "may"}


def numbers_in(text: str) -> set[int]:
    return {NUMBER_WORDS.get(x.lower()) or int(x.replace(",", "")) for x in NUMBER.findall(text)}


def honest(text, facts: str) -> str:
    """Small models make up numbers and parrot their examples. Drops every sentence with a number or month that isn't in the
    facts, and every sentence lifted from the persona. What's left may be '': callers have a built-in line."""
    known = numbers_in(facts)
    words = lambda t: re.findall(r"[a-z0-9']+", t.lower())  # noqa: E731
    runs = lambda t: {tuple(w[i:i + 4]) for w in [words(t)] for i in range(len(w) - 3)}  # noqa: E731
    lifted = runs(PERSONA)
    keep = [x for x in re.split(r"(?<=[.!?])(?<!Dr\.)(?<!Mr\.)(?<!Ms\.)(?<!Mrs\.)\s+", str(text or "").strip())
            if numbers_in(x) <= known and months_in(x) <= months_in(facts) and not runs(x) & lifted]
    return " ".join(keep)


def tidy(text, limit: int) -> str:
    """One line from the model: no stray quotes or bullets, and never longer than its place on the page."""
    text = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", " ".join(str(text or "").split())).strip(' "\'“”')
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(x) for x in ".!?")
    return cut[:end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def yesterday_text(cfg: dict, y: dict) -> str:
    if not y["days"]:
        return "No data for yesterday. Either you weren't on the Mac or I wasn't running."
    goal = cfg["daily_focus_goal_minutes"]
    on = ", ".join(f"{k} ({v} min)" for k, v in list(y["focus_on"].items())[:3])
    tries = sum(y["tries"].values())
    return (f"{y['focus_total']} focused minutes against a goal of {goal}" + (f", mostly {on}" if on else "") + ". "
            f"{y['wasted']} minutes wasted, {tries} blocked {'try' if tries == 1 else 'tries'}"
            + (f", {y['tasks_done']} of {y['tasks_total']} tasks done." if y["tasks_total"] else "."))


def spare_orders(cfg: dict, hist: dict) -> list[str]:
    """Decent orders without any AI: what you left undone, today's calendar, then the basics."""
    undone = [k for k in hist["yesterday"].get("undone", {})]
    blocks = calendar_blocks(cfg)
    out = [f"Finish: {undone[0]}"] if undone else []
    if blocks:
        b = max(blocks, key=lambda b: b["mins"])
        out.append(f"Show up for {b['title']} at {hm(b['start'])}, phone in another room.")
    return out + ["Do the thing you're avoiding for 25 minutes, first.",
                  "Finish one thing you could show somebody.",
                  "Before you stop, write down the first task for tomorrow."]


def build_report(cfg: dict, ref: dt.date | None = None) -> dict:
    """The morning briefing. `ref` is the day it's for (default today); everything before it is "history".
    A small model writes it in short, separate answers, and never writes a number: those come from the data."""
    ref = ref or today_date()
    ACT.flush()
    yday = (ref - dt.timedelta(days=1)).isoformat()
    hist = history(cfg, ref)
    lim, dl = report_limits(cfg, hist), deadlines(cfg, ref)
    y, name = hist["yesterday"], cfg["name"] or "kid"
    review = yesterday_text(cfg, y)
    seen = auto_patterns(hist)
    spare = spare_orders(cfg, hist)
    about = Path(cfg.get("about_me_path") or DEFAULTS["about_me_path"]).expanduser()
    about_txt = file_text(about, 2500) if about.exists() else ""
    agenda = CAL.agenda()

    facts = (f"Name: {name}. Today is {ref:%A, %B %-d}.\n"
             + (f"Goals: {cfg['goals']}\n" if cfg["goals"] else "")
             + (f"About them: {about_txt}\n" if about_txt else "")
             + f"Yesterday: {review}\nNoticed: {' '.join(seen)}\n"
             + (f"Left undone: {'; '.join(y['undone'])}\n" if y.get("undone") else "")
             + (f"Today's calendar: {'; '.join(agenda[:8])}\n" if agenda else "Today's calendar: empty\n")
             + deadlines_text(dl))

    hit = bool(y["days"]) and y["focus_total"] >= cfg["daily_focus_goal_minutes"]
    # numbers she may repeat: ones in task names, the calendar and your best hour. The rest are on the page already.
    names = " ".join([cfg["goals"], *y.get("undone", {}), *agenda, *(deadline_name(x) for x in dl["all"]),
                      *(hour_name(h) for h in lim["best_hours"])])
    words = ask_json(cfg, (
        f"FACTS\n{facts}\nWrite the top of {name}'s morning briefing, speaking to them as \"you\".\n"
        + ("They hit the focus goal yesterday: one grudging compliment is allowed.\n" if hit else "")
        + "headline: one dry line, at most 10 words.\n"
        "verdict: two sentences, at most 40 words. What yesterday says about them, and what has to change today.\n"
        "closing: one last line to send them off to work, at most 14 words.\n"
        "Use only the facts above, and leave numbers out: they're already on the page. Don't guess what they did."),
        OPENING_SCHEMA, timeout=240, max_tokens=300, temperature=0.8)

    got = ask_json(cfg, (
        f"FACTS\n{facts}\nGive {name} exactly 3 orders for today. Each order is one task they can finish today, "
        "starts with a verb, names the actual thing, and is at most 18 words.\n"
        "Pick them in this order: something left undone, the next step for a deadline, then a step toward their "
        "goals. Fit them around the calendar. Don't invent projects, people or apps that aren't in the facts."),
        ORDERS_SCHEMA, timeout=240, max_tokens=250, temperature=0.5,
        system="You turn facts about someone's day into short, concrete tasks. Plain words. No jokes, no emoji.")
    orders = []
    for o in got.get("orders") or []:
        o = realistic(tidy(o, 140), lim)
        if len(o.split()) >= 3 and o.lower() not in [x.lower() for x in orders]:
            orders.append(o)
    orders = deadline_orders((orders + [x for x in spare if x not in orders])[:3], dl, ref)

    out = {
        "_source": "llm" if words.get("headline") else "offline",
        "_waste": waste_summary(yday), "_tries": load_state().get("attempts", {}).get(yday, {}),
        "_agenda": agenda, "_hist": hist, "_ref": ref.isoformat(),
        "yesterday_review": review, "patterns": seen, "todays_orders": orders,
        "headline": tidy(honest(words.get("headline"), names), 90) or ("You hit the goal. Do it again before I say anything nice."
                                                       if hit else f"Good morning, {name}. We have work to do."),
        "verdict": tidy(honest(words.get("verdict"), names), 320) or ("You know which task you're avoiding. So do I. Start there."),
        "closing": tidy(honest(words.get("closing"), names), 120) or fresh(CANNED_ROASTS),
        "comparisons": [], "resume_red_flags": [],
    }
    out["spoken_greeting"] = f"Good morning, {name}. {out['headline']}"

    resume = Path(cfg["resume_path"]).expanduser() if cfg["resume_path"] else None
    resume_txt = file_text(resume, 6000) if resume and resume.exists() else ""
    if resume_txt:
        bdir = Path(cfg["benchmarks_dir"]).expanduser()
        bench = sorted(p for p in bdir.glob("*") if p.suffix.lower() in {".pdf", ".txt", ".md"})[:2] if bdir.exists() else []
        profiles = "\n".join(f"<person name=\"{p.stem}\">\n{file_text(p, 2000)}\n</person>" for p in bench)
        schema = RESUME_SCHEMA if bench else {**RESUME_SCHEMA, "required": ["weak_spots"],
                                              "properties": {"weak_spots": RESUME_SCHEMA["properties"]["weak_spots"]}}
        r = ask_json(cfg, (
            f"<resume>\n{resume_txt}\n</resume>\n" + (f"Their goals: {cfg['goals']}\n" if cfg["goals"] else "")
            + f"{profiles}\n\nSpeak to them as \"you\". Use only what's written here.\n"
            "weak_spots: the 3 weakest lines in this resume. line = its first few words, copied exactly. missing = what "
            "a reader still wants to know after reading it, at most 14 words. Never guess what really happened.\n"
            + ("comparisons: one for each person above. benchmark = their name; they_have = something from their "
               "profile; you_have = the closest thing in the resume; close_the_gap = one step for today. At most 14 "
               "words each." if bench else "")),
            schema, timeout=300, max_tokens=700, temperature=0.3,
            system="You review resumes. You are blunt, specific and accurate. Plain text, no emoji.")
        plain = " ".join(resume_txt.lower().split())
        for x in (r.get("weak_spots") or [])[:3]:
            line, missing = (tidy(x.get("line"), 60), tidy(x.get("missing"), 120)) if isinstance(x, dict) else ("", "")
            if missing and line.rstrip("….").lower() in plain and line:  # it has to be in the resume
                out["resume_red_flags"].append(f"“{line.rstrip('.')}”: {missing}")
        for c in (r.get("comparisons") or [])[:3]:
            row = {k: tidy(c.get(k), 130) for k in ("benchmark", "they_have", "you_have", "close_the_gap")} \
                if isinstance(c, dict) else {}
            if row and all(row.values()):
                out["comparisons"].append({**row, "close_the_gap": realistic(row["close_the_gap"], lim)})
    return out


def bars_svg(days: list[str], values: dict, goal: int, every: int = 1, W: int = 640) -> str:
    """Focus minutes per day as thin bars against a dashed goal line. Days with no data are a faint tick.
    W is the width it's drawn at (viewBox units = CSS pixels), so text stays 12px."""
    H, top, base, gutter = 168, 18, 136, 64
    n = len(days)
    bw = (W - gutter) / n
    peak = max([goal * 1.15] + [v for v in values.values()])
    y = lambda v: base - (base - top) * v / peak  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {H}" class=chart role=img aria-label="Focus minutes per day">',
           f'<line x1=0 x2={W - gutter + 8} y1={y(goal):.1f} y2={y(goal):.1f} class=goal />',
           f'<text x={W} y={y(goal) + 4:.1f} text-anchor=end class=goaltxt>goal {goal}</text>']
    width = bw * (0.42 if n <= 10 else 0.56)
    for i, d in enumerate(days):
        x, day = i * bw + (bw - width) / 2, dt.date.fromisoformat(d)
        if d in values:
            v = values[d]
            out.append(f'<rect x={x:.1f} y={y(v):.1f} width={width:.1f} height={max(1.5, base - y(v)):.1f} rx=1 '
                       f'class={"hit" if v >= goal else "miss"}><title>{day:%a %b %-d}: {v} min</title></rect>')
            if n <= 10:
                out.append(f'<text x={x + width / 2:.1f} y={y(v) - 7:.1f} text-anchor=middle '
                           f'class="val{" on" if v >= goal else ""}">{v}</text>')
        else:
            out.append(f'<rect x={x:.1f} y={base - 1} width={width:.1f} height=1 class=none />')
        if i % every == 0 or i == n - 1:
            lab = f"{day:%a}".lower() if n <= 10 else f"{day:%-m/%-d}"
            out.append(f'<text x={x + width / 2:.1f} y={base + 22} text-anchor=middle class=lab>{lab}</text>')
    return "".join(out) + "</svg>"


def hours_html(hours: dict) -> str:
    """When the time went: 6 AM to 5 AM, one cell per hour, brighter = more minutes."""
    order = list(range(6, 24)) + list(range(0, 6))
    rows = [("focus", "focus", "95,211,141"), ("waste", "waste", "232,105,95"), ("chat", "chat", "127,178,230")]
    out = ['<div class=hours>']
    for key, name, rgb in rows:
        peak = max([hours.get(h, {}).get(key, 0) for h in order] + [1])
        if key != "focus" and peak <= 1:
            continue
        out.append(f'<div class=hrow><span>{name}</span>')
        for h in order:
            v = hours.get(h, {}).get(key, 0)
            style = f"background:rgba({rgb},{0.25 + 0.75 * v / peak:.2f})" if v else ""
            out.append(f'<i style="{style}" title="{hour_name(h)}: {v} min"></i>')
        out.append('</div>')
    out.append('<div class="hrow ticks"><span></span>' + "".join(
        f'<b>{hour_name(h).replace(" ", "").lower() if h % 3 == 0 else ""}</b>' for h in order) + '</div></div>')
    return "".join(out)


def minutes_list(items: dict, cls: str, empty: str) -> str:
    if not items:
        return f"<p class=empty>{html.escape(empty)}</p>"
    peak = max(items.values()) or 1
    return "<ul class=mins>" + "".join(
        f'<li><span>{html.escape(str(k))}</span><i><s class={cls} style="width:{max(2, 100 * v / peak):.0f}%"></s></i>'
        f'<b>{v}</b></li>' for k, v in items.items()) + "</ul>"


def meter(frac: float, state: str, segs: int = 10) -> str:
    """A segmented meter: lit segments show progress; state (done / part / none) picks the color."""
    lit = segs if frac >= 1 else min(segs - 1, int(frac * segs + 1e-9))
    if 0 < frac < 1 and lit == 0:
        lit = 1
    return (f'<span class="meter {state}" role=meter aria-valuenow="{min(1.0, frac) * 100:.0f}" aria-valuemin=0 '
            f'aria-valuemax=100>' + "".join(f'<i class="{"on" if k < lit else ""}" style="--k:{k}"></i>'
                                              for k in range(segs)) + "</span>")


def panel(title: str, body: str, meta: str = "", cls: str = "") -> str:
    head = f'<header><h2>{title}</h2>{f"<span>{meta}</span>" if meta else ""}</header>'
    return f'<section class="p {cls}">{head}{body}</section>'


def history_html(r: dict, cfg: dict) -> dict:
    """The "what you actually did" panels. Sections unlock as days of data pile up."""
    h, e, goal = r.get("_hist"), html.escape, cfg["daily_focus_goal_minutes"]
    out = {"yday": "", "noticed": "", "charts": ""}
    if not h:
        return out
    ref = dt.date.fromisoformat(r.get("_ref", today()))
    y, wk, mo = h["yesterday"], h["week"], h["month"]
    if y["days"]:
        rows = [("focus", f"{y['focus_total']}<small>/{goal} min</small>", y["focus_total"] >= goal),
                ("longest run", f"{y['best_combo']}<small> min</small>", y["best_combo"] >= 45),
                ("tasks", f"{y['tasks_done']}<small>/{y['tasks_total']}</small>",
                 bool(y["tasks_total"]) and y["tasks_done"] == y["tasks_total"]),
                ("wasted", f"{y['wasted']}<small> min</small>", None if y["wasted"] < 15 else False),
                ("blocked tries", str(sum(y["tries"].values())), None if not y["tries"] else False)]
        dl = "<dl class=kv>" + "".join(
            f'<div class="{"ok" if good else "bad" if good is False else ""}"><dt>{name}</dt><dd>{val}</dd></div>'
            for name, val, good in rows) + "</dl>"
        out["yday"] = panel("yesterday", dl, f"{(ref - dt.timedelta(days=1)):%a %-d %b}".lower(), "yday")
    if r.get("patterns"):
        out["noticed"] = panel("what i noticed", "<ul class=log>" + "".join(
            f"<li>{e(x)}</li>" for x in r["patterns"]) + "</ul>", f"{len(r['patterns'])} notes", "noticed")

    ch = []
    week_days = [(ref - dt.timedelta(days=i)).isoformat() for i in range(7, 0, -1)]
    span = wk if wk["days"] >= 2 else y
    span_name = "7d" if span is wk else "yesterday"
    ch.append(panel("focus / 7d", bars_svg(week_days, wk.get("focus_by_day", {}), goal)
                    + ("" if wk["days"] >= 2 else "<p class=empty>A bar appears for each day I'm left running.</p>"),
                    f"{wk['days']} of 7 tracked" + (f" · avg {wk['focus_avg']} min" if wk["days"] else ""), "half"))
    if span["days"]:
        ch.append(panel(f"hours / {span_name}", hours_html(span["hours"]), "6am → 5am", "half"))
        partial = (f"<p class=empty>Covers {span['focus_tracked']} of {span['focus_total']} focus minutes; "
                   "per-app tracking started later.</p>"
                   if span["focus_tracked"] < 0.8 * span["focus_total"] else "")
        ch.append(panel(f"focus went to / {span_name}",
                        minutes_list(span["focus_on"], "g", "Nothing tracked yet.") + partial, "min", "half"))
        leaked = {**span["wasted_on"], **{f"{k} (chat)": v for k, v in span["chat_on"].items()}}
        ch.append(panel(f"leaked to / {span_name}", minutes_list(leaked, "r", "Nothing. Suspicious."), "min", "half"))
    if mo["days"] >= 8:
        month_days = [(ref - dt.timedelta(days=i)).isoformat() for i in range(30, 0, -1)]
        wd = mo.get("weekday_avg", {})
        wd_html = ("<p class=foot>avg by weekday · " + " · ".join(
            f"{k[:3].lower()} <b>{wd[k]}</b>" for k in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                          "Saturday", "Sunday") if k in wd) + "</p>") if wd else ""
        ch.append(panel("focus / 30d", bars_svg(month_days, mo["focus_by_day"], goal, every=5, W=1380) + wd_html,
                        f"{mo['days']} tracked · goal hit {mo['goal_days']}×", "full"))
    else:
        ch.append(f"<p class=note>30-day view unlocks after 8 tracked days ({mo['days']} so far).</p>")
    out["charts"] = "".join(ch)
    return out


REPORT_CSS = """
:root{--ground:#0b0e0c;--panel:#121714;--raise:#171d19;--seam:#232a26;--ink:#e4e9e5;--mute:#9aa59e;--dim:#7f8a83;--faint:#3c4641;
--jade:#5fd38d;--amber:#e3b55f;--coral:#e8695f;--blue:#7fb2e6;
--sans:-apple-system,"SF Pro Text",system-ui,sans-serif;--mono:ui-monospace,"SF Mono",Menlo,monospace}
*{box-sizing:border-box}
html{background:var(--ground);color-scheme:dark;scrollbar-color:var(--seam) var(--ground)}
body{margin:0;color:var(--ink);font:15px/1.55 var(--sans);-webkit-font-smoothing:antialiased}
::selection{background:rgba(95,211,141,.32);color:#fff}
::-webkit-scrollbar{width:10px}::-webkit-scrollbar-track{background:var(--ground)}
::-webkit-scrollbar-thumb{background:var(--seam);border:2px solid var(--ground)}
a{color:var(--ink);text-decoration:underline;text-decoration-color:var(--dim);text-underline-offset:3px}
a:hover{text-decoration-color:var(--jade)}a:focus-visible{outline:1px solid var(--jade);outline-offset:2px}
.bar{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:10px;height:40px;padding:0 20px;
background:var(--ground);border-bottom:1px solid var(--seam);font:12px/1 var(--mono);color:var(--mute)}
.bar .app{color:var(--ink)}.bar .live{width:7px;height:7px;background:var(--jade)}
.bar .sep{color:var(--dim)}.bar .stat{margin-left:auto;display:flex;gap:18px}.bar .stat b{color:var(--ink);font-weight:500}
.grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:1px;background:var(--seam);
border-bottom:1px solid var(--seam);max-width:1480px;margin:0 auto;border-left:1px solid var(--seam);border-right:1px solid var(--seam)}
.p{background:var(--panel);padding:18px 22px 22px;grid-column:span 6;min-width:0}
.p>header{display:flex;align-items:baseline;justify-content:space-between;gap:16px;margin:0 -22px 16px;
padding:0 22px 12px;border-bottom:1px solid var(--seam)}
.p h2{margin:0;font:500 12px/1.2 var(--mono);color:var(--ink)}
.p>header span{font:12px/1.2 var(--mono);color:var(--mute);text-align:right}
.verdict{grid-column:span 8;padding:44px 48px 40px;background:var(--raise)}
.verdict h1{margin:0 0 20px;font:600 44px/1.08 var(--sans);letter-spacing:-.025em;text-wrap:balance;max-width:20ch}
.verdict .lede{margin:0;font-size:19px;line-height:1.5;max-width:58ch;color:var(--ink)}
.verdict .review{margin:24px 0 0;padding-top:20px;border-top:1px solid var(--seam);color:var(--mute);max-width:66ch}
.level,.yday{grid-column:span 4}
.lvl{display:flex;align-items:baseline;gap:14px;margin:2px 0 18px}
.lvl b{font:600 48px/1 var(--mono);letter-spacing:-.04em}.lvl span{font-size:17px;font-weight:600}
.gates{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.gates li{display:grid;grid-template-columns:1fr auto;gap:6px 12px;align-items:center}
.gates .name{font-size:13px;color:var(--mute)}.gates li.done .name{color:var(--ink)}
.gates .num{font:12px var(--mono);color:var(--mute);font-variant-numeric:tabular-nums}
.gates li.done .num{color:var(--jade)}
.gates .meter{grid-column:1/-1}
.meter{display:grid;grid-template-columns:repeat(10,1fr);gap:3px;height:8px}
.meter i{background:var(--seam)}
.meter.part i.on{background:var(--amber)}.meter.done i.on{background:var(--jade)}.meter.none i.on{background:var(--mute)}
@media (prefers-reduced-motion:no-preference){
 .meter i.on{animation:charge .5s cubic-bezier(.16,1,.3,1) both;animation-delay:calc(var(--k)*55ms + var(--row,0)*120ms + 200ms)}
 @keyframes charge{from{background:var(--seam)}}
 .cur{animation:blink 1.1s steps(1) infinite}@keyframes blink{50%{opacity:0}}
}
.kv{margin:0;display:grid}
.kv div{display:flex;justify-content:space-between;align-items:baseline;padding:8px 0;border-bottom:1px solid var(--seam)}
.kv div:last-child{border-bottom:0}.kv dt{color:var(--mute);font-size:14px}
.kv dd{margin:0;font:500 16px var(--mono);font-variant-numeric:tabular-nums}
.kv small{font-size:12px;color:var(--dim);font-weight:400}
.kv .ok dd{color:var(--jade)}.kv .bad dd{color:var(--coral)}
.orders{grid-column:span 8}.cal{grid-column:span 4}.cal.wide{grid-column:span 12}
.todo{list-style:none;margin:0;padding:0;counter-reset:o}
.todo li{display:flex;gap:14px;align-items:flex-start;padding:11px 0;border-bottom:1px solid var(--seam);font-size:17px}
.todo li:last-child{border-bottom:0}
.todo input{appearance:none;flex:none;width:16px;height:16px;margin:4px 0 0;border:1px solid var(--mute);background:transparent;cursor:pointer}
.todo input:checked{background:var(--jade);border-color:var(--jade);box-shadow:inset 0 0 0 3px var(--panel)}
.todo input:focus-visible{outline:1px solid var(--jade);outline-offset:2px}
.todo label{cursor:pointer;display:flex;gap:14px;align-items:flex-start}.todo input:checked+span{color:var(--mute);text-decoration:line-through;text-decoration-color:var(--dim)}
.agenda{list-style:none;margin:0;padding:0;font-size:14px}
.agenda li{padding:8px 0;border-bottom:1px solid var(--seam)}.agenda li:last-child{border-bottom:0}
.noticed{grid-column:span 8}
.log{list-style:none;margin:0;padding:0}
.log li{position:relative;padding:9px 0 9px 20px;border-bottom:1px solid var(--seam);font-size:15px}.log li:last-child{border-bottom:0}
.log li::before{content:"";position:absolute;left:0;top:17px;width:6px;height:6px;background:var(--amber)}
.half{grid-column:span 6}.full{grid-column:span 12}.third{grid-column:span 4}
.chart{width:100%;height:auto;display:block}
.chart .hit{fill:var(--jade)}.chart .miss{fill:#47524c}.chart .none{fill:var(--seam)}
.chart .goal{stroke:var(--faint);stroke-dasharray:3 5}
.chart text{font:12px var(--mono);fill:var(--mute)}.chart .val{fill:var(--mute)}.chart .val.on{fill:var(--jade)}
.chart .goaltxt{fill:var(--dim)}
.hours{display:grid;gap:4px}.hrow{display:grid;grid-template-columns:52px repeat(24,minmax(0,1fr));gap:2px;align-items:center}
.hrow span{font:12px var(--mono);color:var(--mute)}.hrow i{height:24px;background:var(--seam);display:block}
.hrow.ticks b{font:11px var(--mono);color:var(--dim);font-weight:400;white-space:nowrap}
.mins{list-style:none;margin:0;padding:0}
.mins li{display:grid;grid-template-columns:minmax(0,150px) 1fr 44px;gap:14px;align-items:center;padding:7px 0;border-bottom:1px solid var(--seam)}
.mins li:last-child{border-bottom:0}
.mins span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px}
.mins i{display:block;height:6px;background:var(--seam)}.mins s{display:block;height:100%}
.mins s.g{background:var(--jade)}.mins s.r{background:var(--coral)}
.mins b{text-align:right;font:500 13px var(--mono);font-variant-numeric:tabular-nums}
.empty,.foot{margin:12px 0 0;color:var(--mute);font-size:13px}.foot b{color:var(--ink);font:500 12px var(--mono)}
.note{grid-column:span 12;margin:0;background:var(--panel);padding:14px 22px;color:var(--dim);font:12px var(--mono)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;vertical-align:top;padding:12px 14px 12px 0;border-bottom:1px solid var(--seam)}
tr:last-child th,tr:last-child td{border-bottom:0}
thead th{font:500 12px var(--mono);color:var(--mute);padding-top:0}
tbody th{font-weight:600;width:18%}
td.you{color:var(--coral)}td.fix{color:var(--jade)}
.flags{margin:0;padding-left:18px}.flags li{margin:6px 0}.flags li::marker{color:var(--coral)}
.waste{list-style:none;margin:0;padding:0}
.waste li{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid var(--seam);font-size:14px}
.waste li:last-child{border-bottom:0}.waste b{font:500 12px var(--mono);color:var(--coral);white-space:nowrap}
.links{list-style:none;margin:0;padding:0;font-size:14px}.links li{padding:6px 0}
.closing{grid-column:span 12;background:var(--raise);padding:34px 48px 38px;margin:0;font-size:24px;font-weight:600;letter-spacing:-.01em}
.closing .who{display:block;font:500 12px var(--mono);color:var(--jade);margin-bottom:10px;letter-spacing:0}
.cur{display:inline-block;width:.5em;height:1em;background:var(--jade);vertical-align:-.12em;margin-left:6px}
.src{max-width:1480px;margin:0 auto;padding:16px 20px 48px;font:12px var(--mono);color:var(--dim)}
.loading{display:flex;align-items:center;gap:10px;color:var(--mute);font:13px var(--mono)}
.loading .cur{margin:0}
@media (max-width:1100px){.verdict,.orders,.noticed{grid-column:span 12}.level,.yday,.cal,.third{grid-column:span 6}}
@media (max-width:720px){.grid>*{grid-column:1/-1!important}.verdict{padding:28px 22px}.verdict h1{font-size:32px}
 .log{grid-template-columns:1fr}.bar .stat span:not(:first-child){display:none}.closing{padding:26px 22px;font-size:20px}}
"""


def render_report(r: dict, cfg: dict, out: Path | None = None) -> Path:
    e = html.escape
    ref = dt.date.fromisoformat(r.get("_ref", today()))
    st = load_state()
    xp = int(st.get("xp", 0))
    lvl, rname, _ = rank(xp)
    loading = r.get("_loading")
    hist = history_html(r, cfg)

    # next level: XP plus three gates, as segmented meters that charge up on load
    gates = next_gates(st)
    if gates:
        met = sum(g[3] for g in gates)
        rows = "".join(
            f'<li class="{"done" if ok else ""}" style="--row:{i}"><span class=name>{e(name.lower())}</span>'
            f'<span class=num>{gate_num(have)}/{gate_num(need)}{" ✓" if ok else ""}</span>'
            f'{meter(have / need if need else 1, "done" if ok else "part" if have else "none")}</li>'
            for i, (name, have, need, ok) in enumerate(gates))
        level_body = (f'<div class=lvl><b>{lvl}</b><span>{e(rname)}</span></div>'
                      f'<ul class=gates>{rows}</ul>')
        level_meta = f"to lv {lvl + 1} · {met} of {len(gates)} met"
    else:
        level_body = f'<div class=lvl><b>{lvl}</b><span>{e(rname)}</span></div><p class=empty>The top. Stay there.</p>'
        level_meta = "max level"

    wait = '<p class=loading><span class=cur></span>{}</p>'
    if loading:
        orders = panel("today's orders", wait.format("writing today's orders from your numbers"), "", "orders")
    else:
        items = "".join(f"<li><label><input type=checkbox><span>{e(x)}</span></label></li>" for x in r["todays_orders"])
        orders = panel("today's orders", f"<ol class=todo>{items}</ol>", "+50 xp each · tick them in the menu bar", "orders")
    agenda = "".join(f"<li>{e(x)}</li>" for x in r.get("_agenda") or []) or "<li>Nothing on the calendar. Fill it.</li>"

    waste, tries = r.get("_waste") or {}, r.get("_tries") or {}
    sites = sorted(set(waste) | set(tries), key=lambda k: (-tries.get(k, 0), -waste.get(k, 0)))
    waste_rows = "".join(f"<li><span>{e(k)}</span><b>{tries.get(k, 0)} tries · {fmt_mins(waste.get(k, 0))}</b></li>"
                         for k in sites) or "<li><span>Nothing logged. Suspicious.</span></li>"
    blocked = panel("blocked yesterday", f"<ul class=waste>{waste_rows}</ul>",
                    f"{sum(tries.values())} tries · {fmt_mins(sum(waste.values()))}", "half")
    if loading:
        resume, closing = "", ""
    else:
        trs = "".join(f"<tr><th>{e(c['benchmark'])}</th><td>{e(c['they_have'])}</td><td class=you>{e(c['you_have'])}</td>"
                      f"<td class=fix>{e(c['close_the_gap'])}</td></tr>" for c in r["comparisons"])
        resume = ((panel("you vs. them", f'<div style="overflow-x:auto"><table><thead><tr><th>benchmark</th><th>they have</th>'
                                         f'<th>you have</th><th>close the gap</th></tr></thead><tbody>{trs}</tbody></table></div>',
                         f"{len(r['comparisons'])} benchmarks", "full") if trs else "")
                  + (panel("resume, weak spots", "<ul class=flags>" + "".join(
                      f"<li>{e(x)}</li>" for x in r["resume_red_flags"]) + "</ul>", "", "half") + blocked
                     if r["resume_red_flags"] else blocked.replace("half", "full", 1)))
        closing = f'<p class=closing><span class=who>mom</span>{e(r["closing"])}<span class=cur></span></p>'
    src = ("numbers from this mac · words by " + e(cfg["model"]) + ", also on this mac" if r["_source"] == "llm"
           else "first look from yesterday's numbers; the rest is being written" if loading
           else "numbers from this mac · ai is off or not running, so the words are built in")

    page = f"""<!doctype html><html lang=en><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Morning briefing, {ref:%b %d}</title><style>{REPORT_CSS}</style></head><body>
<div class=bar><span class=live></span><span class=app>tigermom</span><span class=sep>/</span><span>morning</span><span class=sep>/</span>
<span>{f"{ref:%a %-d %b}".lower()}</span>
<span class=stat><span>lv <b>{lvl}</b></span><span>streak <b>{streak()}</b></span><span>xp <b>{xp:,}</b></span></span></div>
<main class=grid>
<section class="p verdict"><h1>{e(r['headline'])}</h1><p class=lede>{e(r['verdict'])}</p>
{f"<p class=review>{e(r['yesterday_review'])}</p>" if r.get('yesterday_review') else ""}</section>
{panel("next level", level_body, level_meta, "level")}
{orders}
{hist["yday"] or panel("yesterday", "<p class=empty>No data from yesterday yet.</p>", "", "yday")}
{panel("calendar", f"<ul class=agenda>{agenda}</ul>", "today", "cal" + ("" if hist["noticed"] else " wide"))}
{hist["noticed"]}
{hist["charts"]}
{resume}
{closing}
</main>
<p class=src>{src}</p>
</body></html>"""
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = out or REPORTS / f"{today()}.html"
    out.write_text(page)
    return out


def morning(cfg: dict):
    log("morning briefing")
    notify("Good morning. Here's yesterday, in numbers. Today's orders are coming.")
    CAL.refresh(cfg, force=True)
    open_urls(([cfg["calendar_web_url"]] if cfg["open_calendar_in_morning"] else []) + list(cfg["morning_links"]))
    takeover = cfg.get("morning_takeover", True)
    if takeover:  # fullscreen right away with yesterday's numbers; the model's part fills in after
        to_inbox({"takeover": str(render_report(quick_report(cfg), cfg))})
    report = build_report(cfg)
    d = today()
    update_state(lambda s: s.setdefault("orders", {}).__setitem__(
        d, [{"text": t, "done": False} for t in report["todays_orders"][:5]]
        + [o for o in s["orders"].get(d, []) if o.get("mine") or o.get("cal")]))
    sync_calendar_tasks(cfg)
    path = render_report(report, cfg)
    if takeover:
        to_inbox({"takeover": str(path), "update": True})
    else:
        open_urls([path.as_uri()])
    speak(report["spoken_greeting"], cfg)
    log("report:", path)


# ---------------------------------------------------------------- rewards

# Levels: each one needs XP AND three gates, so XP alone gets you nowhere. Gates (lifetime numbers):
#   goal_days  days you hit the daily focus goal      streak  best day streak
#   run        longest unbroken focus run, minutes    quests  daily quests finished
#   clean      whole days with zero blocked-site tries
LEVELS = [
    (0, "Disappointment", {}),
    (750, "Still Disappointing", {"goal_days": 1, "run": 25, "quests": 1}),
    (2250, "Acceptable", {"goal_days": 3, "streak": 2, "quests": 5}),
    (5000, "Not Bad. Don't Get Cocky.", {"goal_days": 5, "streak": 3, "run": 45}),
    (9000, "Showing Up, Finally", {"goal_days": 8, "clean": 1, "quests": 12}),
    (14000, "Auntie Brags About You", {"goal_days": 11, "streak": 5, "run": 60}),
    (20000, "Allowed at the Dinner Table", {"goal_days": 15, "clean": 3, "quests": 25}),
    (28000, "Your Cousin Is Nervous", {"goal_days": 20, "streak": 7, "run": 75}),
    (38000, "Doctor-Level", {"goal_days": 27, "clean": 6, "quests": 45}),
    (50000, "Honors Track", {"goal_days": 35, "streak": 10, "run": 90}),
    (65000, "Prodigy, Allegedly", {"goal_days": 44, "clean": 10, "quests": 80}),
    (82000, "People Answer Your Emails", {"goal_days": 54, "streak": 14, "run": 105}),
    (100000, "Used as an Example", {"goal_days": 65, "clean": 15, "quests": 120}),
    (125000, "Recruiters Are Calling", {"goal_days": 78, "streak": 21, "run": 120}),
    (150000, "Statue in the Living Room", {"goal_days": 90, "clean": 25, "quests": 180}),
    (180000, "Almost a Tiger", {"goal_days": 105, "streak": 30, "run": 135}),
    (220000, "Tiger", {"goal_days": 120, "clean": 40, "run": 150}),
]
GATE_NAMES = {
    "goal_days": "days hitting your focus goal", "streak": "day streak",
    "run": "min unbroken focus run", "quests": "daily quests done",
    "clean": "clean days (0 blocked-site tries)",
}
RANKS = [(x, n) for x, n, _ in LEVELS]  # (XP, name), for older code
TIGER_LEVEL = len(LEVELS)
PRAISE = [
    "Hmph. Acceptable. Don't frame it.",
    "Your cousin could never. Don't tell him I said that.",
    "I'm telling Auntie. I'll only exaggerate a little.",
    "Who are you and what have you done with my child? Keep doing it.",
    "Okay. I'm proud. Don't make it weird.",
    "Look at that. The nagging is paying off.",
    "Fine. You get one compliment. That was it.",
    "See? You can do it when the phone is in another room.",
]


def progress(st: dict | None = None) -> dict:
    """Lifetime numbers the level gates check."""
    st = st or load_state()
    cfg_goal = load_config()["daily_focus_goal_minutes"] * 60
    d = today()
    focus = st.get("focus", {})
    rec = st.get("records") or {}
    q = st.get("quests") or {}
    tries = st.get("attempts", {})
    return {
        "goal_days": sum(1 for v in focus.values() if v >= cfg_goal),
        "streak": max(int(rec.get("streak", 0)), streak()),
        "run": int(max(rec.get("run", 0), st.get("zone_best", {}).get(d, 0) // 60)),
        "quests": sum(v.get("done", 0) for k, v in st.get("quest_log", {}).items() if k != d)
                  + (len(q.get("done", [])) if q.get("day") == d else 0),
        "clean": sum(1 for k in focus if k < d and not sum(tries.get(k, {}).values())),
    }


def gates_ok(level: int, prog: dict) -> bool:
    return all(prog.get(g, 0) >= need for g, need in LEVELS[level - 1][2].items())


def earned_level(xp: int, st: dict | None = None) -> int:
    """Highest level whose XP and all three gates you've met, climbing one at a time from the level
    you already hold (levels are never taken away)."""
    st = st or load_state()
    prog, lvl = progress(st), max(1, int(st.get("level_kept", 1)))
    while lvl < len(LEVELS) and xp >= LEVELS[lvl][0] and gates_ok(lvl + 1, prog):
        lvl += 1
    return lvl


def rank(xp: int) -> tuple[int, str, int | None]:
    """(level, name, XP for the next level or None). Levels you've earned are never taken away."""
    st = load_state()
    lvl = earned_level(xp, st)
    return lvl, LEVELS[lvl - 1][1], (LEVELS[lvl][0] if lvl < len(LEVELS) else None)


def next_gates(st: dict | None = None) -> list[tuple[str, float, float, bool]]:
    """What the next level needs: [(label, have, need, met)], XP first."""
    st = st or load_state()
    xp = int(st.get("xp", 0))
    lvl = rank(xp)[0]
    if lvl >= len(LEVELS):
        return []
    prog = progress(st)
    nxt_xp, _, gates = LEVELS[lvl]
    out = [("XP", xp, nxt_xp, xp >= nxt_xp)]
    for g, need in gates.items():
        out.append((GATE_NAMES[g], prog.get(g, 0), need, prog.get(g, 0) >= need))
    return out


def gate_num(v: float) -> str:
    """Gate numbers: whole numbers with commas (2,483 XP), small fractions kept."""
    return f"{v:.1f}" if v != int(v) and v < 100 else f"{int(v):,}"


def gates_text(st: dict | None = None) -> str:
    gs = next_gates(st)
    return " · ".join(f"{name} {gate_num(have)}/{gate_num(need)}" + (" ✓" if ok else "") for name, have, need, ok in gs)


def level_check(cfg: dict):
    """Level-ups happen here (once a minute-ish), since a gate can open without any XP changing."""
    st = load_state()
    xp = int(st.get("xp", 0))
    if "level_kept" not in st:
        update_state(lambda s: s.__setitem__("level_kept", 1))
        st = load_state()
    kept, lvl = int(st["level_kept"]), earned_level(xp, st)
    if lvl > kept:
        update_state(lambda s: s.__setitem__("level_kept", lvl))
        name = LEVELS[lvl - 1][1]
        if lvl == TIGER_LEVEL:
            celebrate(cfg, f"Level {lvl}: Tiger", "Every gate. Every one. You're a Tiger. I have nothing left to say. (I do.)")
        else:
            celebrate(cfg, f"Level {lvl}: {name}", "XP and every gate. " + fresh(PRAISE))
        log(f"level up: {kept} -> {lvl}")


def streak() -> int:
    st = load_state().get("streak", {})
    yday = (today_date() - dt.timedelta(days=1)).isoformat()
    return st.get("count", 0) if st.get("last_day") in (today(), yday) else 0


def focus_today() -> float:
    return load_state().get("focus", {}).get(today(), 0)


def focus_line(cfg: dict) -> str:
    fmin, goal = int(focus_today() // 60), cfg["daily_focus_goal_minutes"]
    if fmin >= goal:
        return f"Focus today: {fmin} minutes. Daily goal of {goal} met, and {fmin - goal} minutes of overtime on top."
    return f"Focus so far today: {fmin} of {goal} minutes."


def celebrate(cfg: dict, headline: str, msg: str):
    notify(msg, f"🐯 {headline}", sound="Hero")
    speak(f"{headline}. {msg}", cfg)
    if cfg["celebration_pages"]:
        q = urlencode({"h": headline, "m": msg, "xp": load_state().get("xp", 0), "streak": streak()})
        open_urls([(HOME / "celebrate.html").as_uri() + "?" + q])
    log("celebrate:", headline, "|", msg)


def add_xp(cfg: dict, n: int):
    d = today()

    def f(s):
        s["xp"] = max(0, s.get("xp", 0) + n)
        s["xp_days"] = keep_days(s.get("xp_days"), d, s["xp"], 400)  # XP at the end of each day
    update_state(f)


def add_focus(cfg: dict, secs: float):
    """Called every tick you're doing real work. Pays out XP (times your combo), loot drops, fun minutes,
    and the daily goal."""
    d, now = today(), time.time()
    before = focus_today()
    mult_before = combo()[1]

    def f(s):
        s.setdefault("focus", {})[d] = s.get("focus", {}).get(d, 0) + secs
        z = s.get("zone") or {}
        if now - z.get("last", 0) > COMBO_GAP:  # too long away from work: the combo starts over
            z = {"secs": 0}
        z["secs"], z["last"] = z.get("secs", 0) + secs, now
        s["zone"] = z
        s["zone_best"] = keep_days(s.get("zone_best"), d, max(s.get("zone_best", {}).get(d, 0), z["secs"]))
    after = update_state(f)["focus"][d]

    zmin, mult = combo()
    if mult > mult_before:
        nxt = next((t for t, m in COMBO_TIERS if m > mult), None)
        notify(f"{int(zmin)} minutes unbroken. Every focused minute now pays {mult} XP."
               + (f" x{mult + 1} at {nxt} min." if nxt else " That's the max. Don't you dare stop."),
               f"⚡ Combo x{mult}", sound="Hero" if mult >= 3 else "Glass")
        log(f"combo x{mult} at {int(zmin)} min")

    gained = int(after // 60) - int(before // 60)
    if gained > 0:
        add_xp(cfg, gained * mult)
        h = dt.datetime.now().hour
        q = load_state().get("quests", {})
        if q.get("day") == d and h in q.get("danger", []):  # working in the hour you usually waste: +1/min
            add_xp(cfg, gained)
            if h not in q.get("danger_told", []):
                update_state(lambda s: s["quests"].setdefault("danger_told", []).append(h))
                notify(f"It's {hour_name(h)}, the hour you usually waste. You're working instead, so every "
                       "focused minute pays +1 bonus XP until it's over.", "🌙 Danger hour bonus", sound="Glass")
        for _ in range(gained):
            pity = update_state(lambda s: s.__setitem__("loot_pity", s.get("loot_pity", 0) + 1))["loot_pity"]
            if random.random() < LOOT_CHANCE or pity >= LOOT_PITY:
                loot(cfg)

    after_focus(cfg, before, after)


def after_focus(cfg: dict, before: float, after: float):
    """Fun minutes and the daily goal, for focus seconds going from `before` to `after` today."""
    d = today()
    every = cfg["fun_earn_every_minutes"] * 60
    if int(after // every) > int(before // every):
        bank = update_state(lambda s: s.__setitem__(
            "fun_bank", min(cfg["fun_bank_max"], s.get("fun_bank", 0) + cfg["fun_minutes_per_block"])))["fun_bank"]
        notify(f"{cfg['fun_earn_every_minutes']} focused minutes. +{cfg['fun_minutes_per_block']} fun minutes "
               f"({int(bank)} banked).", "🎟 Earned", sound="Glass")

    goal = cfg["daily_focus_goal_minutes"] * 60
    if before < goal <= after:
        yday = (today_date() - dt.timedelta(days=1)).isoformat()

        def bump(s):
            st = s.setdefault("streak", {"count": 0, "last_day": None})
            if st.get("last_day") != d:
                st["count"] = st.get("count", 0) + 1 if st.get("last_day") == yday else 1
                st["last_day"] = d
        n = update_state(bump)["streak"]["count"]
        add_xp(cfg, 100)
        celebrate(cfg, f"Daily goal hit. Streak: {n} day{'s' if n != 1 else ''}",
                  f"{cfg['daily_focus_goal_minutes']} focused minutes. +100 XP. {fresh(PRAISE)}")


PAPER_MAX_MIN = 10 * 60  # longest stretch the on-paper timer will count


def offline_credit(cfg: dict, minutes: int, what: str = "On paper") -> str:
    """Counts work done away from the Mac (an exam, a problem set on paper) as focus: 1 XP a minute, the daily
    goal, fun minutes and the streak, filed under the hours just before now."""
    minutes = max(1, min(int(minutes), PAPER_MAX_MIN))
    d, before = today(), focus_today()
    after = update_state(lambda s: s.setdefault("focus", {}).__setitem__(
        d, s.get("focus", {}).get(d, 0) + minutes * 60))["focus"][d]
    now, left, h = dt.datetime.now(), minutes * 60, dt.datetime.now().hour
    room = now.minute * 60 + now.second
    while left > 0 and h >= 0:
        chunk = min(left, room or 3600)
        ACT.add("focus", what, chunk, hour=h)
        left, h, room = left - chunk, h - 1, 3600
    ACT.flush()
    add_xp(cfg, minutes)
    log(f"offline focus: {minutes} min ({what})")
    after_focus(cfg, before, after)
    return f"Counted {minutes} minutes of {what} as focus. +{minutes} XP."


def paper_start(what: str = "On paper") -> str:
    update_state(lambda s: s.__setitem__("paper", {"since": time.time(), "what": what[:40] or "On paper"}))
    log(f"paper timer started: {what}")
    return f"Timer on: {what}. Stop it from the 🐯 menu when you're back, and it all counts as focus."


def paper_stop(cfg: dict) -> str:
    p = load_state().get("paper")
    if not p:
        return "No on-paper timer running."
    update_state(lambda s: s.pop("paper", None))
    mins = int((time.time() - p["since"]) // 60)
    return offline_credit(cfg, mins, p["what"]) if mins >= 1 else "Under a minute. Nothing to count."


TASK_XP_MAX_PER_DAY = 6  # ticked tasks that pay XP; more tasks are fine, they just don't pay


def edit_tasks(op: str, i: int = -1, text: str = "") -> str:
    """Today's task list: op is add, edit (empty text deletes) or remove. Tasks you add are kept
    when the morning report writes its own."""
    d, text = today(), " ".join(str(text).split())[:140]
    msg = ""

    def f(s):
        nonlocal msg
        tasks = s.setdefault("orders", {}).setdefault(d, [])
        if op == "add":
            if not text:
                msg = "Empty task."
            elif len(tasks) >= 12:
                msg = "12 tasks is plenty. Finish some."
            else:
                tasks.append({"text": text, "done": False, "mine": True})
                msg = f"Added: {text}"
        elif not 0 <= i < len(tasks):
            msg = "No such task today."
        elif op == "edit" and text:
            tasks[i]["text"] = text
            msg = f"Changed to: {text}"
        elif op in ("edit", "remove"):
            gone = tasks.pop(i)
            if gone.get("cal"):  # a calendar block you deleted stays deleted today
                s["cal_skip"] = {d: s.get("cal_skip", {}).get(d, []) + [gone["cal"]]}
            msg = f"Removed: {gone['text']}"
    update_state(f)
    return msg


def complete_order(cfg: dict, i: int) -> str:
    d = today()
    orders = load_state().get("orders", {}).get(d, [])
    if not 0 <= i < len(orders):
        return "No such task today."
    if orders[i]["done"]:
        return "Already done. Don't try to get points twice."
    paid = {}

    def f(s):
        s["orders"][d][i]["done"] = True
        s["orders"][d][i]["done_at"] = time.time()
        n = s.setdefault("orders_paid", {}).get(d, 0)
        paid["ok"] = n < TASK_XP_MAX_PER_DAY
        s["orders_paid"] = {d: n + paid["ok"]}  # only today's count matters
    orders = update_state(f)["orders"][d]
    if not paid["ok"]:
        notify(f"Done: {orders[i]['text']}. No XP: you've cashed in {TASK_XP_MAX_PER_DAY} tasks today.", "🐯 Task done")
        return f"Done. No XP (daily cap of {TASK_XP_MAX_PER_DAY} paid tasks reached)."
    add_xp(cfg, 50)
    if len(orders) >= 3 and all(o["done"] for o in orders) and load_state().get("orders_bonus") != d:
        update_state(lambda s: s.__setitem__("orders_bonus", d))  # the all-done bonus pays once a day
        add_xp(cfg, 100)
        celebrate(cfg, "All of today's tasks done", f"+150 XP. {fresh(PRAISE)}")
        return "All tasks done. +150 XP."
    left = sum(not o["done"] for o in orders)
    notify(f"Done: {orders[i]['text']} (+50 XP). {left} to go.", "🐯 Order complete", sound="Glass")
    if random.random() < 0.3:
        loot(cfg)
    return f"+50 XP. {left} to go."


# ---------------------------------------------------------------- combo, loot, quests

COMBO_TIERS = [(0, 1), (20, 2), (45, 3), (90, 4)]  # unbroken focus minutes -> XP per focused minute
COMBO_GAP = 300  # a combo survives up to 5 min of neither work nor waste (Messages, Finder, a snack)


def combo() -> tuple[float, int]:
    """(unbroken focus minutes, XP multiplier) right now."""
    z = load_state().get("zone") or {}
    if time.time() - z.get("last", 0) > COMBO_GAP:
        return 0.0, 1
    mins = z.get("secs", 0) / 60
    return mins, max(m for t, m in COMBO_TIERS if mins >= t)


def combo_break(why: str):
    """A blocked site or a judged waste of time: the combo is gone. Losing a big one stings, on purpose."""
    mins, mult = combo()
    if mins <= 0:
        return
    update_state(lambda s: s.__setitem__("zone", {"secs": 0, "last": 0}))
    log(f"combo broken by {why} at {int(mins)} min (x{mult})")
    if mult >= 2:
        notify(f"x{mult} combo, {int(mins)} minutes, gone. {why} wasn't worth it, and you know it.",
               "💔 Combo lost", sound="Basso")


LOOT = [  # (weight, rarity, banner title, XP, fun minutes, sound)
    (60, "common", "🎁 Drop", 15, 0, "Pop"),
    (28, "rare", "💎 Rare drop", 40, 3, "Glass"),
    (10, "epic", "🔮 EPIC drop", 100, 10, "Hero"),
    (2, "legendary", "👑 LEGENDARY DROP", 300, 20, "Hero"),
]
LOOT_CHANCE, LOOT_PITY = 1 / 18, 35  # per focused minute; a drop is guaranteed after 35 dry minutes
LOOT_LINES = {
    "common": ["Small. Like your attention span, but growing.", "A crumb. Crumbs add up.",
               "Don't get excited. Keep going."],
    "rare": ["Ooh. Rare. Like you voluntarily studying.", "Shiny. Earned, even.",
             "Your cousin has never seen one of these."],
    "epic": ["EPIC. I'm calling your grandmother.", "Okay, that one was actually impressive.",
             "Frame it. No, keep working, then frame it."],
    "legendary": ["LEGENDARY. I'm printing this and putting it on the fridge.",
                  "One in fifty. Like a prodigy. Coincidence? Keep going."],
}


def loot(cfg: dict, at_least: int = 0, title: str | None = None) -> str:
    """Roll a drop (at_least=1 means rare or better). Variable rewards, on purpose: you never know when."""
    pool = LOOT[at_least:]
    _, rarity, head, xp, fun, sound = random.choices(pool, weights=[p[0] for p in pool])[0]
    d = today()

    def f(s):
        s["loot_pity"] = 0
        s["fun_bank"] = min(cfg["fun_bank_max"], s.get("fun_bank", 0) + fun)
        day = s.setdefault("drops", {}).get(d, {})
        day[rarity] = day.get(rarity, 0) + 1
        s["drops"] = keep_days(s.get("drops"), d, day)
    update_state(f)
    add_xp(cfg, xp)
    reward = f"+{xp} XP" + (f", +{fun} fun min" if fun else "")
    line = fresh(LOOT_LINES[rarity])
    log(f"loot: {rarity} {reward}")
    if rarity == "legendary":
        celebrate(cfg, "Legendary drop", f"{reward}. {line}")
    else:
        notify(f"{reward}. {line}", title or head, sound=sound)
    return rarity


# Real rewards, from what you said you'd want, and only what you can actually do at that hour. They're a surprise:
# the side tab only says "mystery reward" until the quest is done.
# (text, from hour, to hour (past 24 = after midnight), weight: your picks count 3x my extras, what it does)
#   what it does: None = a real-life thing you go do; {"games": 60} unblocks your games for an hour;
#   {"site": ..., "min": ...} unblocks one site for a while; {"fun": n} banks fun minutes on the spot.
GAMES, YT10, YT20 = {"games": 60}, {"site": "youtube.com", "min": 10}, {"site": "youtube.com", "min": 20}
REWARDS = {
    "small": [  # one quest
        ("Boba or a snack run", 11, 21, 3, None),
        ("Your favorite food", 11, 21, 3, None),
        ("A walk outside", 7, 18, 3, None),
        ("A gym break", 6, 22, 3, None),
        ("A guilt-free 20-minute nap", 12, 18, 1, None),
        ("A coffee or tea from a café", 7, 16, 1, None),
        ("A proper breakfast, sitting down", 6, 10, 1, None),
        ("15 minutes of music, eyes closed, no phone", 9, 21, 1, None),
        ("20 minutes reading something fun (on paper)", 19, 23, 1, None),
        ("A late-night snack from the kitchen", 21, 25, 2, None),
        ("10 minutes of YouTube", 21, 26, 3, YT10),
        ("10 fun minutes", 21, 29, 3, {"fun": 10}),
    ],
    "big": [  # the daily chest
        ("Eat out or order delivery", 11, 22, 3, None),
        ("Buy yourself something small (under $20)", 9, 24, 3, None),
        ("Hang out with friends, guilt-free", 12, 23, 3, None),
        ("An hour of your blocked apps, unblocked", 15, 24, 3, GAMES),
        ("20 minutes of YouTube", 21, 26, 3, YT20),
        ("25 fun minutes", 21, 29, 3, {"fun": 25}),
    ],
}
REWARD_MIN_LEFT = 45
REWARD_SCHEMA = {
    "type": "object",
    "properties": {"rewards": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "text": {"type": "string"}, "from_hour": {"type": "integer"}, "to_hour": {"type": "integer"},
            "kind": {"type": "string", "enum": ["real", "youtube", "fun", "games"]},
            "minutes": {"type": "integer"}, "tier": {"type": "string", "enum": ["small", "big"]},
        },
        "required": ["text", "from_hour", "to_hour", "kind", "minutes", "tier"],
        "additionalProperties": False,
    }}},
    "required": ["rewards"],
    "additionalProperties": False,
}
REWARD_SYSTEM = ("You invent rewards that make one particular person want to finish their work, and you learn their "
                 "taste from their ratings. A reward is a TREAT they'd look forward to: pleasure, play, food, music, "
                 "people, comfort, small adventures, small purchases. It is NEVER more work: no studying, coding, "
                 "problems, reviewing, planning, emailing, chores, tutorials or 'productive' self-improvement. Every "
                 "reward must be doable at the hours you give it, cheap or free, and specific (not 'relax' or 'treat "
                 "yourself'). Plain words, no emoji, no quotes.")
WORKISH = re.compile(r"\b(stud(y|ying)|review|solve|leetcode|cod(e|ing)|program|plan|email|draft|notes?|homework|"
                     r"practi[cs]e|interview|problems?|tutorial|system design|resume|apply|lecture|flashcards?|"
                     r"concept|learn(ed|ing)?|chores?|clean(ing)?|organi[sz]e)\b", re.I)
OUTSIDE = re.compile(r"\b(boba|caf[eé]s?|coffee shop|restaurant|diner|bakery|store|shop(ping)?|mall|market|walk|"
                     r"outside|outdoors?|park|hike|bike|jog|run|sunset|sunlight|gym|pool|arcade|thrift|bookstore|"
                     r"deliver(y|ed)|takeout|take-out|order(ing)? food|eat out|dinner out|food truck)\b", re.I)
NAP = re.compile(r"\bnap\b", re.I)


def reward_prefs() -> dict:
    """liked / disliked are derived from 1-10 scores (7+ liked, 4 or less disliked); scores keeps them all."""
    p = {"liked": [], "disliked": [], "profile": "", "scores": [], **load_state().get("reward_prefs", {})}
    if not p["scores"]:  # ratings from the thumbs era: up counts as 8, down as 2
        p["scores"] = [{"text": t, "score": 8} for t in p["liked"]] + [{"text": t, "score": 2} for t in p["disliked"]]
    return p


def scores_text(prefs: dict, n: int = 30) -> str:
    sc = sorted(prefs["scores"][-n:], key=lambda x: -x["score"])
    return "; ".join(f"{x['text']} ({x['score']}/10)" for x in sc) or "none yet"


def window_left(frm: int, to: int, now: dt.datetime) -> float:
    return minutes_left(("", frm, to), now)


def kind_of(kind: str, minutes: int):
    return {"youtube": {"site": "youtube.com", "min": minutes}, "fun": {"fun": minutes},
            "games": {"games": 60}}.get(kind)


def clean_reward(x: dict) -> dict | None:
    """Keeps the model honest: real hours, the YouTube rule, sane minutes."""
    text = " ".join(str(x.get("text", "")).split()).strip(" .\"'")
    if not 3 <= len(text) <= 90 or WORKISH.search(text):  # a reward, not homework
        return None
    tier = "big" if x.get("tier") == "big" else "small"
    frm, to = int(x.get("from_hour", 0)) % 24, int(x.get("to_hour", 0))
    to = to if to > frm else to + 24
    to = max(to, frm + 2)  # windows narrower than that are never usable
    if OUTSIDE.search(text):  # shops, food out and daylight end at 9 PM, whatever the model thinks
        to = min(to, 21)
    if NAP.search(text) and to > 20:  # naps only in the day
        to = min(to, 18)
    if frm + 1 > to:
        return None
    kind, mins = x.get("kind", "real"), int(x.get("minutes") or 0)
    if "youtube" in text.lower():
        kind = "youtube"
    elif kind == "youtube" and "video" not in text.lower():
        kind = "real"
    if kind == "youtube":
        frm, to = max(frm, 21), max(to, 22)
        if frm >= to:
            return None
        mins = max(5, min(mins or 10, 20 if tier == "big" else 10))
    elif kind == "fun":
        mins = max(5, min(mins or 10, 25 if tier == "big" else 15))
    elif kind == "games":
        if tier != "big":
            return None
        frm, mins = max(frm, 15), 60
    else:
        kind = "real"
    return {"text": text, "from": frm, "to": min(to, 30), "kind": kind, "minutes": mins, "tier": tier}


def refill_rewards(cfg: dict, reason: str = "") -> int:
    """Ask the model for fresh rewards for the next few hours, shaped by what you've liked and disliked."""
    now, st, prefs = dt.datetime.now(), load_state(), reward_prefs()
    pool = st.get("reward_pool", [])
    given = [x["text"] for x in st.get("reward_hist", [])[-40:]] + [x["text"] for x in pool]
    picks = [x[0] for x in REWARDS["small"] + REWARDS["big"] if x[3] == 3 and x[4] is None]
    prompt = (
        f"Right now it's {now:%A %-I:%M %p}. Write 8 NEW rewards: 5 small (for finishing one quest, 5 to 30 "
        "minutes of something) and 3 big (for finishing all three daily quests). "
        + ("At least 6 must be daytime things (between 8 AM and 9 PM: food, going out, people, a walk, a small "
           "purchase): rewards earned in the evening or at night are saved for the next day. "
           if not DAY_REWARD_HOURS[0] <= now.hour < DAY_REWARD_HOURS[1] - 3 else
           f"They'll use them in the next few hours ({hour_name(now.hour)} to {hour_name(DAY_REWARD_HOURS[1])}). ")
        + "\n"
        f"Who they are: {cfg['name'] or 'someone with work to do'}. Goals: {cfg['goals']}\n"
        f"Their rules, never break them:\n- " + "\n- ".join(cfg.get("reward_rules", [])) + "\n"
        f"Things they told me they like: {'; '.join(picks)}.\n"
        f"Their ratings of past rewards, out of 10 (go further in the directions of 7-10 with new ideas, "
        f"nothing like 1-4): {scores_text(prefs, 25)}.\n"
        f"What I've learned about their taste: {prefs['profile'] or 'nothing yet'}\n"
        f"Already used or in stock, don't repeat or reword: {'; '.join(given[-40:]) or 'none'}.\n"
        "For each: text (at most 12 words, specific, something fun they do), from_hour and to_hour (the whole "
        "span of hours it's realistically possible on a normal day, at least 3 hours wide, e.g. boba 11 to 21, a walk "
        "7 to 18, a game 15 to 24, a late-night snack 21 to 25; to_hour past 24 means after midnight), kind (real = something they go do; youtube "
        "= minutes of YouTube unblocked; fun = fun minutes banked; games = an hour of their blocked games, big "
        "only), minutes (for youtube/fun/games, else 0), tier (small or big). Be inventive and varied: food, "
        "movement, people, music, hobbies, small purchases, tiny adventures. At most one youtube and one fun. "
        "Big ones should feel clearly bigger than small ones. None of them may be work or study of any kind."
    )
    raw = ask_llm(cfg, prompt, schema=REWARD_SCHEMA, timeout=240, max_tokens=1200, temperature=1.0,
                  system=REWARD_SYSTEM)
    try:
        got = json.loads(raw)["rewards"] if raw else []
    except (json.JSONDecodeError, KeyError, TypeError):
        got = []
    seen = {t.lower() for t in given + prefs["disliked"]}
    new = []
    for x in got:
        r = clean_reward(x) if isinstance(x, dict) else None
        if r and not (r["kind"] == "youtube" and "youtube.com" not in cfg["blocked_sites"]
                      or r["kind"] == "games" and not cfg["blocked_apps"]) and r["text"].lower() not in seen:
            seen.add(r["text"].lower())
            new.append({**r, "made": time.time()})
    if new:
        cutoff = time.time() - 3 * 86400
        update_state(lambda s: s.__setitem__("reward_pool", ([x for x in s.get("reward_pool", []) if x["made"] > cutoff]
                                                            + new)[-40:]))
    log(f"rewards: {len(new)} new from the model" + (f" ({reason})" if reason else ""))
    return len(new)


def learn_taste(cfg: dict):
    """After a rating: the model rewrites its notes on what you like, then restocks."""
    prefs = reward_prefs()
    raw = ask_llm(cfg, (
        f"Their ratings of rewards, out of 10: {scores_text(prefs, 40)}.\n"
        f"Earlier notes: {prefs['profile'] or 'none'}\n"
        "In at most 60 words, describe what this person enjoys as a reward and what they don't, as patterns "
        "(themes, effort, solo vs social, food vs movement), so new rewards can be invented from it. With fewer "
        "than 5 ratings, keep it tentative and close to the actual items. Don't draw conclusions about time of day: "
        "the clock decided when each reward was offered, and they're often up late. Plain sentences."), timeout=120, max_tokens=160, temperature=0.4, system=REWARD_SYSTEM)
    if raw:
        update_state(lambda s: s.setdefault("reward_prefs", {}).__setitem__("profile", raw.strip()[:600]))
        log("reward taste:", raw.strip()[:200])
    refill_rewards(cfg, "after a rating")


def reward_loop():
    """Keeps a stock of AI-written rewards that fit the time of day."""
    wait_until = 0.0
    while True:
        try:
            cfg = load_config()
            if cfg["setup_done"] and cfg["ai"] and time.time() >= wait_until:
                now = dt.datetime.now()
                ok = {t: len(reward_choices(cfg, t, now, ai_only=True)) for t in ("small", "big")}
                if ok["small"] < 4 or ok["big"] < 2:
                    if refill_rewards(cfg, "restock") == 0:
                        wait_until = time.time() + 1800  # model down or unhelpful: try again in a while
        except Exception as ex:
            log("reward loop error:", repr(ex))
        time.sleep(300)


RATE_LINES = {(9, 10): "Noted. More like that, and bigger next time.",
              (7, 8): "Noted. More like that, but different.",
              (5, 6): "Fine. Middle of the pack. Noted.",
              (1, 4): "Noted. Never again. I'm learning."}


def rate_reward(cfg: dict, rid: int, score: int) -> str:
    """Rate a reward you got, 1 (never again) to 10 (more of this). The AI rewrites its notes on your taste."""
    score = max(1, min(10, int(score)))
    st = load_state()
    item = next((x for x in st.get("reward_hist", []) if x["id"] == rid), None)
    if not item or item.get("rating") is not None:
        return "Already rated."
    prefs = reward_prefs()  # carries thumbs-era ratings over as scores

    def f(s):
        for x in s.get("reward_hist", []):
            if x["id"] == rid:
                x["rating"] = score
        p = s.setdefault("reward_prefs", {})
        p["scores"] = (prefs["scores"] + [{"text": item["text"], "score": score}])[-80:]
        for key, hit in (("liked", score >= 7), ("disliked", score <= 4)):
            if hit:
                p[key] = (p.get(key, []) + [item["text"]])[-60:]
    update_state(f)
    log(f"reward rated {score}/10: {item['text']}")
    threading.Thread(target=learn_taste, args=(cfg,), daemon=True).start()
    return next(v for (lo, hi), v in RATE_LINES.items() if lo <= score <= hi)


def unrated(hours: int = 48) -> list[dict]:
    cutoff = time.time() - hours * 3600
    return [x for x in load_state().get("reward_hist", []) if x.get("rating") is None and x["t"] > cutoff]  # don't hand out boba at 8:50 PM: at least this many minutes left in its window


def can_unlock(cfg: dict, u: dict | None) -> bool:
    """10 minutes of YouTube is no reward if YouTube was never blocked."""
    return not ((u or {}).get("site") and u["site"] not in cfg["blocked_sites"]
                or (u or {}).get("games") and not cfg["blocked_apps"])


def reward_catalog(cfg: dict, tier: str) -> list[tuple]:
    extra = [(t[0], t[1], t[2], 3, None) for t in cfg.get("extra_rewards", {}).get(tier, []) if len(t) >= 3]
    return [x for x in REWARDS[tier] if can_unlock(cfg, x[4])] + extra


def minutes_left(item: tuple, now: dt.datetime) -> float:
    """Minutes left in this reward's window right now (0 if it's closed)."""
    m = now.hour * 60 + now.minute
    for shift in (0, 24 * 60):  # windows can run past midnight
        lo, hi = item[1] * 60, item[2] * 60
        if lo <= m + shift < hi:
            return hi - (m + shift)
    return 0


DAY_REWARD_HOURS = (8, 21)  # earned outside these hours, a reward is a daytime one for the next day


def day_slot(frm: int, to: int, now: dt.datetime) -> tuple | None:
    """For a reward earned at night: its next daytime window (start, end), or None if it isn't a daytime thing."""
    lo, hi = DAY_REWARD_HOURS
    if not (lo <= frm <= hi - 3 and to <= 24 and to - frm >= 2):
        return None
    for off in (0, 1):
        start = dt.datetime.combine(now.date() + dt.timedelta(days=off), dt.time()) + dt.timedelta(hours=frm)
        if start > now:
            return start, start + dt.timedelta(hours=to - frm)
    return None


def reward_choices(cfg: dict, tier: str, now: dt.datetime | None = None, ai_only: bool = False) -> list[dict]:
    """Every reward you could get right now. In the day: ones open now with time left. In the evening and at night:
    daytime ones (food, a walk, friends, a small purchase) saved for the next day, never more screens at night.
    Never one you disliked, never one you just got. The model's own ones come first."""
    now = now or dt.datetime.now()
    st, prefs = load_state(), reward_prefs()
    skip = {t.lower() for t in prefs["disliked"] + [x["text"] for x in st.get("reward_hist", [])[-15:]]}
    night = not DAY_REWARD_HOURS[0] <= now.hour < DAY_REWARD_HOURS[1]
    items = [(x["text"], x["from"], x["to"], kind_of(x["kind"], x["minutes"]), "ai", 1)
             for x in st.get("reward_pool", []) if x["tier"] == tier]
    if not ai_only:
        items += [(x[0], x[1], x[2], x[4], "list", x[3]) for x in reward_catalog(cfg, tier)]
    out = []
    for text, frm, to, unlock, src, w in items:
        if text.lower() in skip:
            continue
        if night:
            slot = day_slot(frm, to, now) if not unlock else None
            if slot:
                out.append({"text": text, "unlock": None, "from": slot[0].timestamp(), "until": slot[1].timestamp(),
                            "src": src, "w": w})
        elif window_left(frm, to, now) >= REWARD_MIN_LEFT:
            end = now + dt.timedelta(minutes=window_left(frm, to, now))
            out.append({"text": text, "unlock": unlock, "until": end.timestamp(), "src": src, "w": w})
    return out


def reward_now(cfg: dict, tier: str, i: int = 0, now: dt.datetime | None = None) -> dict | None:
    """A surprise reward for finishing something now (see reward_choices)."""
    opts = reward_choices(cfg, tier, now)
    ai = [x for x in opts if x["src"] == "ai"]
    if ai:
        x = random.choice(ai)
    elif opts:
        x = random.choices(opts, weights=[o["w"] for o in opts])[0]
    else:
        return None
    return {k: v for k, v in x.items() if k != "w"}


def reward_when(x: dict) -> str:
    """'good till 9:00 PM', or for one saved for the day: 'tomorrow 11 AM to 9 PM'."""
    start = x.get("from", 0)
    if start <= time.time():
        return f"good till {until_text(x['until'])}"
    a, b = dt.datetime.fromtimestamp(start), dt.datetime.fromtimestamp(x["until"])
    hm = lambda t: f"{t:%-I %p}" if t.minute == 0 else f"{t:%-I:%M %p}"  # noqa: E731
    return ("tomorrow " if day_of(a) > today_date() else "") + f"{hm(a)} to {hm(b)}"  # 1 AM: still tonight


def reward_text(r: dict | None, long: bool = False) -> str:
    if not r:
        return ""
    return r["text"] if long else f"🎁 {r['text']}"


def unlock_kind(u) -> dict | None:
    return GAMES if u is True else u or None  # True: saved before unlocks had kinds


def until_text(ts: float) -> str:
    t = dt.datetime.fromtimestamp(ts)
    return f"{t:%-I:%M %p}" + ("" if t.date() == dt.date.today() else " tomorrow")


def grant(cfg: dict, r: dict | None) -> tuple[str, int | None]:
    """Hands over a surprise reward: it goes on your Rewards list until its window closes (fun minutes are banked
    on the spot). Returns how to say it and the id to rate it by."""
    if not r:
        return "", None
    d, rid = today(), int(time.time() * 1000) % 2_000_000_000
    u = unlock_kind(r.get("unlock"))

    def record(s):
        s["reward_hist"] = (s.get("reward_hist", []) + [{"id": rid, "text": r["text"], "src": r.get("src"),
                                                          "t": time.time(), "rating": None}])[-150:]
        s["reward_pool"] = [x for x in s.get("reward_pool", []) if x["text"] != r["text"]]  # each one's used once
    if u and "fun" in u:
        def fun(s):
            s["fun_bank"] = min(cfg["fun_bank_max"], s.get("fun_bank", 0) + u["fun"])
            record(s)
        bank = update_state(fun)["fun_bank"]
        log(f"reward earned: {r['text']}")
        return f"🎁 Surprise: {r['text']}, banked ({int(bank)} total). Like it?", rid

    def f(s):
        record(s)
        s["earned"] = [x for x in s.get("earned", []) if x["until"] > time.time()] + [{**r, "t": time.time(), "id": rid}]
        s["reward_log"] = keep_days(s.get("reward_log"), d, s.get("reward_log", {}).get(d, []) + [r["text"]], 400)
    update_state(f)
    log(f"reward earned: {r['text']}")
    how = "Start it from the 🐯 tab whenever" if u else "Go"
    if r.get("from", 0) > time.time():
        return f"🎁 Surprise, saved for the day: {r['text']}, {reward_when(r)}. Like it?", rid
    return f"🎁 Surprise: {r['text']}. {how}, it's good till {until_text(r['until'])}. Like it?", rid


def earned() -> list[dict]:
    return [x for x in load_state().get("earned", []) if x["until"] > time.time()]


def unlocked(label: str) -> float:
    """Seconds left on an unlock you earned for this app or site, else 0."""
    return max(0.0, load_state().get("unlocks", {}).get(label, 0) - time.time())


def claim(cfg: dict, i: int) -> str:
    """You're taking the reward now. Gaming ones unblock your games for an hour."""
    es = earned()
    if not 0 <= i < len(es):
        return "No such reward."
    x = es[i]

    k = unlock_kind(x.get("unlock"))

    def f(s):
        s["earned"] = [e for e in es if e is not x]
        u = s.setdefault("unlocks", {})
        keys = list(cfg["blocked_apps"]) if k and "games" in k else [k["site"]] if k and "site" in k else []
        s["taken"] = taken(s) + [{**x, "taken_at": time.time(), "prev": {a: u.get(a) for a in keys}}]
        if k and "games" in k:
            for app in cfg["blocked_apps"]:
                u[app] = time.time() + k["games"] * 60
        elif k and "site" in k:
            u[k["site"]] = max(time.time(), u.get(k["site"], 0)) + k["min"] * 60
    update_state(f)
    log(f"reward claimed: {x['text']}")
    if k and "games" in k:
        return "Games are unblocked for an hour. Enjoy it. I'm counting."
    if k and "site" in k:
        return f"{k['site']} is open for {k['min']} minutes. Then it's bed, not 'one more'."
    return f"{x['text']}. Enjoy it. You earned it, which still surprises me."


UNDO_MIN = 15  # how long a reward you took can still be put back


def taken(s: dict | None = None) -> list[dict]:
    """Rewards you took in the last UNDO_MIN minutes: they can still be undone."""
    return [x for x in (s or load_state()).get("taken", []) if x["taken_at"] > time.time() - UNDO_MIN * 60]


def unclaim(i: int) -> str:
    """Puts a reward you took back on the list (a mis-click, or it never started) and closes any timer it opened."""
    ts = taken()
    if not 0 <= i < len(ts):
        return "Too late to undo that one."
    x = ts[i]

    def f(s):
        s["taken"] = [t for t in taken(s) if t["taken_at"] != x["taken_at"]]
        u = s.setdefault("unlocks", {})
        for a, v in x.get("prev", {}).items():
            if v:
                u[a] = v
            else:
                u.pop(a, None)
        back = {k: v for k, v in x.items() if k not in ("taken_at", "prev")}
        back["until"] = max(back["until"], time.time() + 30 * 60)  # don't let it expire while you get going
        s["earned"] = [e for e in s.get("earned", []) if e["until"] > time.time()] + [back]
    update_state(f)
    log(f"reward put back: {x['text']}")
    return f"Put back: {x['text']}. It's still yours, " + reward_when({**x, "until": max(x["until"], time.time() + 1800)}) + "."


def focus_day_quest(cfg: dict) -> dict:
    """The first quest every day: total focus minutes, any time before the day ends at 2 AM."""
    g = cfg["daily_focus_goal_minutes"]
    return {"id": "focus_day", "text": f"{g} focus minutes today (your daily goal)", "xp": 140, "kind": "focus",
            "min": g, "brag": f"{g} minutes. The goal, done."}


GENERIC_QUESTS = {  # used until there's enough of your own data to build personal ones
    "zone25": {"text": "Hold a 25-minute combo", "xp": 80, "kind": "zone", "min": 25},
    "zone45": {"text": "Hold a 45-minute combo", "xp": 120, "kind": "zone", "min": 45},
    "zone90": {"text": "Hold a 90-minute combo", "xp": 220, "kind": "zone", "min": 90},
    "early90": {"text": "90 focus minutes before 2 PM", "xp": 150, "kind": "focus", "min": 90, "before": 14},
    "goal8": {"text": "Hit your focus goal before 8 PM", "xp": 120, "kind": "focus", "min": 180, "before": 20},
    "tasks2": {"text": "Tick off 2 of today's tasks", "xp": 80, "kind": "tasks", "n": 2},
    "clean": {"text": "Zero blocked tries until 6 PM", "xp": 120, "kind": "no_tries", "until": 18},
}
GENERIC_GROUPS = [["focus_day"], ["clean", "zone25"], ["tasks2", "zone45"]]


def today_hours() -> dict:
    """Today's minutes per hour of the day, by kind (focus / waste / chat / other)."""
    d = today()
    out: dict = {}
    with ACT.lock:
        pending = json.loads(json.dumps(ACT.buf.get(d, {}).get("h", {})))
    for src in (load_activity().get(d, {}).get("h", {}), pending):
        for h, kinds in src.items():
            for k, v in kinds.items():
                out.setdefault(int(h), {}).setdefault(k, 0)
                out[int(h)][k] += v / 60
    return out


def quest_facts(cfg: dict) -> dict:
    st, d = load_state(), today()
    tries_by = st.get("attempts", {}).get(d, {})
    return {
        "zone_best": st.get("zone_best", {}).get(d, 0) / 60, "focus": focus_today() / 60,
        "goal": cfg["daily_focus_goal_minutes"], "hour": day_hour(),
        "tasks": st.get("orders", {}).get(d, []),
        "tasks_done": sum(o["done"] for o in st.get("orders", {}).get(d, [])),
        "tries_by": tries_by, "tries": sum(tries_by.values()),
        "waste_by": {k: v / 60 for k, v in st.get("waste", {}).get(d, {}).items()},
        "hours": {h + 24 if h < DAY_START_HOUR else h: v for h, v in today_hours().items()},  # day scale
    }


def quest_state(q: dict, c: dict) -> str:
    """open / done / missed for one quest, right now."""
    k, h = q["kind"], c["hour"]
    if k == "zone":
        return "done" if c["zone_best"] >= q["min"] else "open"
    if k == "focus":
        end = q.get("before", 24 + DAY_START_HOUR)  # no deadline: until the day ends at 2 AM
        if c["focus"] >= q["min"] and h < end:
            return "done"
        return "missed" if h >= end else "open"
    if k == "focus_window":
        if sum(c["hours"].get(x, {}).get("focus", 0) for x in range(q["start"], q["end"])) >= q["min"]:
            return "done"
        return "missed" if h >= q["end"] else "open"
    if k == "no_tries":
        if (c["tries_by"].get(q["site"], 0) if q.get("site") else c["tries"]) > 0:
            return "missed"
        return "done" if h >= q["until"] else "open"
    if k == "leak_cap":
        if c["waste_by"].get(q["site"], 0) > q["max"]:
            return "missed"
        return "done" if h >= q["until"] else "open"
    if k == "clean_window":
        if sum(c["hours"].get(x, {}).get("waste", 0) for x in range(q["start"], q["end"])) > q.get("max", 3):
            return "missed"
        return "done" if h >= q["end"] else "open"
    if k == "task":
        t = next((o for o in c["tasks"] if o["text"].strip().lower() == q["task"].strip().lower()), None)
        return "done" if t and t["done"] else "open"
    if k == "tasks":
        return "done" if c["tasks_done"] >= q["n"] else "open"
    if k == "task_by":  # tick a named task before an hour
        t = next((o for o in c["tasks"] if o["text"].strip().lower() == q["task"].strip().lower()), None)
        if t and t["done"]:
            at = t.get("done_at")
            return "done" if at is None or day_hour(dt.datetime.fromtimestamp(at)) < q["before"] else "missed"
        return "missed" if h >= q["before"] else "open"
    if k == "cal_all":  # every calendar block ticked
        cal = [o for o in c["tasks"] if o.get("cal")]
        return "done" if cal and all(o["done"] for o in cal) else "open"
    return "open"


def personal_quests(cfg: dict, hist: dict) -> list[list[dict]]:
    """Three groups of quests built from what you actually do: beat your own numbers, plug your biggest
    leak, finish what you keep pushing. Empty groups fall back to generic quests."""
    p = hist["week"] if hist["week"]["days"] >= 2 else hist["yesterday"]
    if not p["days"]:
        return [[], [], []]
    when = "last week" if p is hist["week"] else "yesterday"
    per_day = lambda v: v / p["days"]  # noqa: E731
    beat, leak, finish = [], [], []

    beat = [focus_day_quest(cfg)]  # total focus minutes, not a time window

    if p["tries"]:
        site, n = next(iter(p["tries"].items()))
        if per_day(n) >= 2:
            leak.append({"id": f"no_{site}", "text": f"Zero {site} tries until 6 PM (you averaged "
                         f"{round(per_day(n))} a day {when})" if p["days"] > 1 else
                         f"Zero {site} tries until 6 PM (yesterday: {n})",
                         "xp": int(120 + min(80, per_day(n) * 8)), "kind": "no_tries", "site": site, "until": 18,
                         "brag": f"{site} didn't get a single try. Who are you?"})
    if p["wasted_on"]:
        site, w = next(iter(p["wasted_on"].items()))
        if per_day(w) >= 10:
            cap = max(5, round(per_day(w) / 2))
            leak.append({"id": f"cap_{site}", "text": f"Keep {site} under {cap} min today ({round(per_day(w))} "
                         f"min/day {when})", "xp": 120, "kind": "leak_cap", "site": site, "max": cap, "until": 22,
                         "brag": f"{site} got less than half its usual time."})
    if p["leak_hours"]:
        h = p["leak_hours"][0]
        h += 24 if h < DAY_START_HOUR else 0
        e = min(h + 2, 24 + DAY_START_HOUR)
        leak.append({"id": f"clean_h{h}", "text": f"No wasted time between {hour_name(h)} and {hour_name(e)}, "
                     "your usual slump", "xp": 140, "kind": "clean_window", "start": h, "end": e, "max": 3,
                     "brag": "Your worst hours, clean."})

    if p["undone"]:
        task, n = next(iter(p["undone"].items()))
        d = p.get("undone_last", {}).get(task, "")
        when_left = ("yesterday" if d == (today_date() - dt.timedelta(days=1)).isoformat()
                     else f"{dt.date.fromisoformat(d):%A}" if d else "before")
        finish.append({"id": "carry", "text": f"Finally finish '{short(task, 40)}'"
                       + (f" (pushed {n} days)" if n > 1 else f" (left undone {when_left})"),
                       "xp": 120 + 30 * min(n, 5), "kind": "task", "task": task,
                       "brag": "Done. It only took " + (f"{n} days." if n > 1 else "one extra day.")})
    return [beat, leak, finish]


QUEST_BRAGS = {
    "block": ["You said you'd be there, and you were.", "Block held. That's what a schedule is for.",
              "Showed up and stayed. Rare.", "The calendar didn't lie for once."],
    "clean": ["Your slump hours, clean. Who are you?", "Not one wasted minute in the danger zone.",
              "The hour that usually eats you didn't."],
    "deliver": ["Shipped on time. Your cousin is shaking.", "Done before the deadline you set yourself.",
                "Said it, did it, on time."],
    "stretch": ["Bigger than usual. I noticed.", "That's the version of you I tell people about.",
                "Fine. That was impressive."],
}


def block_label(b: dict) -> str:
    """'your 1:45 PM Kaggle block' from a calendar block."""
    proj = re.split(r"[:\-–(]", b["title"], maxsplit=1)[0].strip() or b["title"]
    return f"your {hm(b['start'])} {short(proj, 24)} block"


def schedule_quests(cfg: dict, hist: dict, c: dict, rng: random.Random, before: list[str]) -> list[dict]:
    """Three quests built from today's calendar blocks and orders: hold one block, deliver one thing on time,
    and one stretch. Avoids repeating yesterday's quest types. Empty when there's no schedule today."""
    blocks = calendar_blocks(cfg)
    if not blocks:
        return []
    now = c["hour"]
    ahead = [b for b in blocks if b["h1"] > now + 0.5]
    p = hist["week"] if hist["week"]["days"] >= 2 else hist["yesterday"]
    slump = {h + 24 if h < DAY_START_HOUR else h for h in (p.get("leak_hours", []) if p["days"] else [])}
    hold, deliver, stretch = [], [], []

    for b in ahead:
        if b["mins"] < 45:
            continue
        s0, s1 = int(b["h0"]), min(int(-(-b["h1"] // 1)), 24 + DAY_START_HOUR)
        need = max(30, int(b["mins"] * 0.65 // 15 * 15))
        hold.append({"id": f"blk_{b['key']}", "kind": "focus_window", "start": s0, "end": s1, "min": need,
                     "type": "block", "xp": min(240, 90 + int(b["mins"] // 2)),
                     "text": f"{need}+ focus minutes in {block_label(b)} ({hm(b['start'])}–{hm(b['end'])})",
                     "brag": rng.choice(QUEST_BRAGS["block"])})
        hit = sorted(slump & set(range(s0, s1)))
        if hit:
            hold.append({"id": f"cln_{b['key']}", "kind": "clean_window", "start": s0, "end": s1, "max": 3,
                         "type": "clean", "xp": 160,
                         "text": f"No wasted time in {block_label(b)}: it covers {hour_name(hit[0])}, your usual slump",
                         "brag": rng.choice(QUEST_BRAGS["clean"])})
        if b["h0"] >= now:
            due = min(int(-(-(b["h1"] + 0.5) // 1)), 24 + DAY_START_HOUR)
            deliver.append({"id": f"tick_{b['key']}", "kind": "task_by", "task": b["text"], "before": due,
                            "type": "deliver", "xp": 110 + min(80, int(b["mins"] // 3)),
                            "text": f"Finish '{short(b['title'], 48)}' and tick it by {hour_name(due)}",
                            "brag": rng.choice(QUEST_BRAGS["deliver"])})
    for o in c["tasks"]:  # today's orders: due by the end of the matching block, or 10 PM
        if o.get("cal") or o.get("mine") or o["done"]:
            continue
        proj = o["text"].split(":")[0].strip().lower()
        word = proj.split()[0] if proj.split() else ""
        match = next((b for b in ahead if word and word in b["title"].split(":")[0].lower()), None)
        own = DEADLINE.search(o["text"])  # the order's own "by 5 PM" wins
        if own:
            due, match = int(own[2]) % 12 + (12 if own[4].upper() == "PM" else 0), None
            due += 24 if due < DAY_START_HOUR else 0
        else:
            due = min(int(-(-(match["h1"] + 0.5) // 1)), 24 + DAY_START_HOUR) if match else 22
        if due <= now:
            continue
        deliver.append({"id": f"ord_{short(o['text'], 30)}", "kind": "task_by", "task": o["text"], "before": due,
                        "type": "deliver", "xp": 150,
                        "text": f"Get '{short(DEADLINE.sub('', o['text']).rstrip(' .,'), 52)}' done by {hour_name(due)}"
                        + (f" (end of {block_label(match)})" if match else ""),
                        "brag": rng.choice(QUEST_BRAGS["deliver"])})

    work = sum(b["mins"] for b in blocks)
    longest = max(blocks, key=lambda b: b["mins"])
    target = max(cfg["daily_focus_goal_minutes"], int(work * 0.6 // 15 * 15))
    stretch.append({"id": "sched_focus", "kind": "focus", "min": target, "type": "stretch", "xp": 160 + target // 6,
                    "text": f"{target} focus minutes today: 60% of the {work / 60:.1f} hours you scheduled",
                    "brag": rng.choice(QUEST_BRAGS["stretch"])})
    if longest["mins"] >= 90:
        n = min(150, int(longest["mins"] * 0.5 // 15 * 15))
        stretch.append({"id": f"combo{n}", "kind": "zone", "min": n, "type": "stretch", "xp": 120 + n,
                        "text": f"Hold a {n}-minute combo without a break (longest block today: "
                        f"{short(longest['title'].split(':')[0], 20)}, {longest['mins'] / 60:.1f} h)",
                        "brag": rng.choice(QUEST_BRAGS["stretch"])})
    n_all = len(calendar_tasks(cfg))
    if len(blocks) >= 3 and n_all:
        stretch.append({"id": "cal_all", "kind": "cal_all", "type": "stretch", "xp": 200 + 15 * len(blocks),
                        "text": f"Tick off all {n_all} calendar blocks today, breaks included. The whole plan.",
                        "brag": "Every block. The whole day went the way you planned it."})

    picks = []
    for group in (hold, deliver, stretch):
        group = [x for x in group if quest_state(x, c) == "open"]
        fresh_ones = [x for x in group if x["id"].split("_")[0] + x["text"][:12] not in before] or group
        if fresh_ones:
            picks.append(rng.choice(fresh_ones))
    return picks if len(picks) >= 2 else []


def quests_today(cfg: dict | None = None) -> dict:
    """Today's three quests: one from each group, picked from your own patterns when there's data.
    Also notes today's danger hours (when you usually waste time) for the bonus."""
    d = today()
    q = load_state().get("quests", {})
    if q.get("day") == d and "ids" in q and "list" not in q:  # from before quests were personal
        q["list"] = [{"id": i, **GENERIC_QUESTS[i]} for i in q["ids"] if i in GENERIC_QUESTS]
    if q.get("day") == d and not q.get("sched") and not q.get("done") and q.get("tried_sched", 0) < time.time() - 900:
        cfg = cfg or load_config()
        if calendar_blocks(cfg):  # the schedule went in after the quests were picked: pick again from it
            q = {**q, "day": "rebuild"}
        else:
            update_state(lambda s: s.setdefault("quests", {}).__setitem__("tried_sched", time.time()))
    if q.get("day") != d:
        if q.get("day") and q["day"] != "rebuild":  # remember how yesterday's quests went
            old = q
            update_state(lambda s: s.__setitem__("quest_log", keep_days(
                s.get("quest_log"), old["day"], {"done": len(old.get("done", [])),
                                                 "of": len(old.get("list", old.get("ids", [])))}, 400)))
        cfg = cfg or load_config()
        hist = history(cfg)
        c = quest_facts(cfg)
        rng = random.Random(d)
        before = [x["id"].split("_")[0] + x["text"][:12] for x in load_state().get("quests", {}).get("list", [])]
        picks = schedule_quests(cfg, hist, c, rng, before)
        for mine, generic in zip(personal_quests(cfg, hist), GENERIC_GROUPS) if not picks else []:
            pool = [x for x in mine if quest_state(x, c) == "open"]
            if not pool:
                pool = [focus_day_quest(cfg) if i == "focus_day" else {"id": i, **GENERIC_QUESTS[i]}
                        for i in generic]
                pool = [x for x in pool if quest_state(x, c) == "open"] or pool
            picks.append(rng.choice(pool))
        p = hist["week"] if hist["week"]["days"] >= 2 else hist["yesterday"]
        q = {"day": d, "list": picks, "done": [], "chest": False, "sched": any("type" in x for x in picks), "tried_sched": time.time(),
             "danger": p.get("leak_hours", []) if p["days"] else []}
        carry = next((x["task"] for x in picks if x["kind"] == "task"), None)

        def f(s):
            s["quests"] = q
            if carry:  # the task you keep pushing goes back on today's list
                tasks = s.setdefault("orders", {}).setdefault(d, [])
                if not any(o["text"].strip().lower() == carry.strip().lower() for o in tasks):
                    tasks.append({"text": carry, "done": False, "mine": True})
        update_state(f)
        log("quests:", " | ".join(x["text"] for x in picks))
    return q


def quest_list(cfg: dict) -> list[dict]:
    q, c = quests_today(cfg), quest_facts(cfg)
    return [{"text": x["text"], "xp": x["xp"],
             "reward": "🎁 mystery reward" if reward_now(cfg, "small", i) else "",
             "status": "done" if x["id"] in q["done"] else quest_state(x, c)} for i, x in enumerate(q["list"])]


def chest_reward_text(cfg: dict) -> str:
    return "🎁 a bigger mystery reward" if reward_now(cfg, "big") else "an epic drop"


def quests_check(cfg: dict):
    """Pays quests the moment they're done; all three opens the daily chest (epic or better)."""
    q, c = quests_today(cfg), quest_facts(cfg)
    new = [x for x in q["list"] if x["id"] not in q["done"] and quest_state(x, c) == "done"]
    if not new:
        return
    update_state(lambda s: s["quests"]["done"].extend(x["id"] for x in new))
    left = len(q["list"]) - len(q["done"])
    for x in new:
        add_xp(cfg, x["xp"])
        got, rid = grant(cfg, reward_now(cfg, "small"))
        left -= 1
        notify(f"{x['text']}. +{x['xp']} XP. " + (x.get("brag", "") + " " if x.get("brag") else "")
               + (f"{left} to go for the chest. " if left else "That's all three. ") + got,
               "📜 Quest complete", sound="Hero", rate=rid)
        log(f"quest done: {x['id']} +{x['xp']}")
    q = load_state()["quests"]
    if len(q["done"]) == len(q["list"]) and not q.get("chest"):
        update_state(lambda s: s["quests"].__setitem__("chest", True))
        got, rid = grant(cfg, reward_now(cfg, "big"))
        if got:
            notify(got, "🏆 Daily chest", sound="Hero", rate=rid)
        loot(cfg, at_least=2, title="🏆 Daily chest")


RECORDS = [  # key, name, bonus XP, the old record must be at least this to celebrate beating it
    ("run", "longest focus run", 75, 15),
    ("day_focus", "most focus in a day", 100, 60),
    ("streak", "longest streak", 100, 2),
]


def records_now() -> dict:
    return {"run": int(load_state().get("zone_best", {}).get(today(), 0) // 60), "day_focus": int(focus_today() // 60),
            "streak": streak()}


def records_check(cfg: dict):
    """Personal records: beat your own best and she notices, once per record per day, with bonus XP."""
    st, d = load_state(), today()
    rec = st.get("records")
    if rec is None:  # first run: build records from history, without celebrating anything
        past = [k for k in st.get("focus", {}) if k < d]
        rec = {"run": int(max((v for k, v in st.get("zone_best", {}).items() if k < d), default=0) // 60),
               "day_focus": int(max((st["focus"][k] for k in past), default=0) // 60),
               "streak": st.get("streak", {}).get("count", 0)}
    base = st.get("records_base") or {}
    if base.get("day") != d:
        base = {"day": d, **rec, "told": []}
    now = records_now()
    told = []
    for key, name, xp, floor in RECORDS:
        if now[key] > base[key] and base[key] >= floor and key not in base["told"]:
            told.append(key)
            add_xp(cfg, xp)
            unit = " min" if key in ("run", "day_focus") else " days" if key == "streak" else ""
            notify(f"New record, {name}: {now[key]}{unit} (old best {base[key]}{unit}). +{xp} XP. "
                   "I'm adding this to the family group chat.", "🏅 Personal record", sound="Hero")
            log(f"record: {key} {now[key]} (was {base[key]})")
    new_rec = {k: max(rec.get(k, 0), now[k]) for k in now}
    if new_rec != st.get("records") or base != st.get("records_base") or told:
        def f(s):
            s["records"] = new_rec
            s["records_base"] = {**base, "told": base["told"] + told}
        update_state(f)


def treat(cfg: dict, minutes: int) -> str:
    st = load_state()
    bank = int(st.get("fun_bank", 0))
    if st.get("treat_until", 0) > time.time():
        return "You're already on fun time. Enjoy it, it's not forever."
    if bank < minutes:
        return f"You have {bank} fun minutes. Earn more: every {cfg['fun_earn_every_minutes']} focused minutes pays {cfg['fun_minutes_per_block']}."

    def f(s):
        s["fun_bank"] = s.get("fun_bank", 0) - minutes
        s["treat_until"] = time.time() + minutes * 60
    update_state(f)
    return f"Fine. You earned it. {minutes} fun minutes, everything unblocked. ({bank - minutes} left)"


# ---------------------------------------------------------------- settings page

SETUP_KEYS = {  # what the settings page may change, and what type each one is
    "name": str, "goals": str, "daily_focus_goal_minutes": int, "mode": str, "blocked_sites": list,
    "blocked_apps": list, "block_reels": bool, "ai": bool, "model": str, "morning_briefing": bool,
    "morning_takeover": bool, "calendar_ics_url": str,
}
TOKEN_PATH = HOME / "setup.token"
PULL = {"model": "", "state": "idle", "pct": 0, "error": ""}  # the model download, for the progress bar


def write_config(changes: dict):
    """Only what you changed goes in config.json; everything else follows DEFAULTS."""
    cur = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({**cur, **changes}, indent=2))
    os.chmod(tmp, 0o600)  # the calendar link in it is private
    tmp.replace(CONFIG_PATH)


def clean_site(x: str) -> str:
    """'https://www.Twitch.tv/directory' -> 'twitch.tv' ('' if it isn't a site)."""
    x = str(x).strip().lower()
    host = urlparse(x if "//" in x else "//" + x).hostname or ""
    host = host[4:] if host.startswith("www.") else host
    return host if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) else ""


def ai_status(cfg: dict) -> dict:
    out = {"installed": Path("/Applications/Ollama.app").exists() or bool(shutil.which(
               "ollama", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")),
           "running": False, "models": [], "pull": dict(PULL), "default": DEFAULTS["model"]}
    try:
        with urllib.request.urlopen(cfg["ollama_url"].rstrip("/") + "/api/tags", timeout=3) as r:
            out["models"] = sorted(m["name"] for m in json.loads(r.read()).get("models", [])
                                   if "embed" not in m["name"])
            out["running"] = True
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        pass
    return out


def pull_model(cfg: dict, model: str):
    """Downloads a model through Ollama. Runs in a thread; the settings page polls PULL."""
    PULL.update(model=model, state="downloading", pct=0, error="")
    req = urllib.request.Request(cfg["ollama_url"].rstrip("/") + "/api/pull", method="POST",
                                 data=json.dumps({"model": model}).encode(), headers={"Content-Type": "application/json"})
    parts: dict = {}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            for line in r:
                ev = json.loads(line)
                if ev.get("error"):
                    raise ValueError(ev["error"])
                if ev.get("total"):
                    parts[ev.get("digest", "")] = (ev.get("completed", 0), ev["total"])
                    PULL["pct"] = int(100 * sum(a for a, _ in parts.values()) / sum(b for _, b in parts.values()))
        PULL.update(state="done", pct=100)
        log(f"model ready: {model}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as ex:
        PULL.update(state="error", error=str(ex)[:200])
        log("model download failed:", repr(ex))


def browser_check() -> dict:
    """Can she read the browser's tab? The first try makes macOS ask for permission."""
    up = [a for a in BROWSERS if subprocess.run(["pgrep", "-x", a], capture_output=True).returncode == 0]
    return {"running": up, "ok": [a for a in up if active_tab(a)[0]]}


def save_setup(body: dict) -> str:
    """Applies the settings page. Returns an error to show, or ''."""
    new = {}
    for k, kind in SETUP_KEYS.items():
        if k in body:
            if not isinstance(body[k], kind) or (kind is int and isinstance(body[k], bool)):
                return f"Something's wrong with {k.replace('_', ' ')}."
            new[k] = body[k]
    for k, n in (("name", 40), ("goals", 400), ("model", 80)):
        if k in new:
            new[k] = " ".join(new[k].split())[:n]
    if "daily_focus_goal_minutes" in new:
        new["daily_focus_goal_minutes"] = max(15, min(720, new["daily_focus_goal_minutes"]))
    if new.get("mode", "nag") not in ("nag", "block"):
        return "Pick how strict she should be."
    if "blocked_sites" in new:
        bad = [x for x in new["blocked_sites"] if str(x).strip() and not clean_site(x)]
        if bad:
            return f"“{str(bad[0])[:40]}” isn't a site address. Try something like twitch.tv."
        new["blocked_sites"] = list(dict.fromkeys(filter(None, map(clean_site, new["blocked_sites"]))))
    if "blocked_apps" in new:
        new["blocked_apps"] = list(dict.fromkeys(str(x).strip()[:60] for x in new["blocked_apps"] if str(x).strip()))
    url = new.get("calendar_ics_url", "").strip()
    if url and not re.match(r"(https|webcal)://\S+$", url):
        return "The calendar link should start with https:// or webcal://."
    if "calendar_ics_url" in new:
        new["calendar_ics_url"] = url
        if url != load_config()["calendar_ics_url"]:  # the old calendar's events go with its link
            (HOME / "calendar.ics").unlink(missing_ok=True)
    if body.get("resume"):
        try:
            ext = Path(str(body["resume"]["name"])).suffix.lower()
            data = base64.b64decode(body["resume"]["data"], validate=True)
        except (KeyError, TypeError, ValueError):
            return "That resume file couldn't be read. Try a PDF."
        if ext not in (".pdf", ".txt", ".md") or not data:
            return "The resume has to be a PDF or a text file."
        HOME.mkdir(parents=True, exist_ok=True)
        path = HOME / f"resume{ext}"
        path.write_bytes(data)
        os.chmod(path, 0o600)
        new["resume_path"] = str(path)
    elif body.get("resume_remove"):
        for p in HOME.glob("resume.*"):
            p.unlink()
        new["resume_path"] = ""
    first = not load_config()["setup_done"]
    write_config({**new, "setup_done": True})
    if first:  # the first briefing is tomorrow's: today there's nothing to say yet
        update_state(lambda s: (s.__setitem__("last_morning", today()), s.pop("quests", None)))
    threading.Thread(target=lambda: CAL.refresh(load_config(), force=True), daemon=True).start()
    log("settings saved")
    return ""


def setup_state() -> dict:
    cfg = load_config()
    out = {k: cfg[k] for k in SETUP_KEYS}
    resume = Path(cfg["resume_path"]).name if cfg["resume_path"] else ""
    try:
        ram = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) // 2 ** 30
    except ValueError:
        ram = 0
    return {"cfg": out, "setup_done": cfg["setup_done"], "resume": resume, "ram": ram, "ai": ai_status(cfg)}


def setup_url() -> str:
    try:
        token = TOKEN_PATH.read_text().strip()
    except OSError:
        return ""
    return f"http://127.0.0.1:{load_config()['bridge_port']}/setup?k={token}"


def open_setup() -> str:
    if not daemon_running():
        print(start_daemon())
    for _ in range(20):
        url = setup_url()
        try:
            with urllib.request.urlopen(url, timeout=2):
                pass
            subprocess.run(["open", url])
            return "Opened the settings page in your browser."
        except (ValueError, urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    return f"The settings page isn't answering. Look at {HOME / 'tigermom.log'}, or try: tiger-mom quit, then tiger-mom start"


def make_bridge(port: int):
    """A tiny server only this Mac can reach. It serves the settings page (which needs the secret in its link, so
    other pages in your browser can't open or change it)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    HOME.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    TOKEN_PATH.touch(mode=0o600)
    os.chmod(TOKEN_PATH, 0o600)
    TOKEN_PATH.write_text(token)

    class H(BaseHTTPRequestHandler):
        def reply(self, code: int, body=b"", kind="application/json", extra=()):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                         ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"), *extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def local(self) -> bool:  # a web page can point its own name at 127.0.0.1; the Host header gives it away
            return self.headers.get("Host", "") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def keyed(self, given: str) -> bool:
            return self.local() and secrets.compare_digest(given.encode(), token.encode())

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/setup" and self.keyed(parse_qs(u.query).get("k", [""])[0]):
                return self.reply(200, (HOME / "setup.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/setup/state" and self.keyed(self.headers.get("X-Setup-Token", "")):
                return self.reply(200, setup_state())
            self.reply(403, b"This link is old or incomplete. Open the settings from the tiger in your menu bar.", "text/plain")

        def body(self, limit: int) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ValueError("too big")
            got = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(got, dict):
                raise ValueError("not an object")
            return got

        def do_POST(self):
            try:
                if not self.keyed(self.headers.get("X-Setup-Token", "")):
                    return self.reply(403, {"error": "This page is old. Open the settings again from the menu bar."})
                if self.path == "/setup/save":
                    err = save_setup(self.body(12_000_000))
                    return self.reply(400 if err else 200, {"error": err} if err else {"ok": True})
                if self.path == "/setup/pull":
                    model = str(self.body(1000).get("model") or DEFAULTS["model"])[:80]
                    if PULL["state"] != "downloading":
                        PULL.update(state="downloading", pct=0, model=model, error="")
                        threading.Thread(target=pull_model, args=(load_config(), model), daemon=True).start()
                    return self.reply(200, {"ok": True})
                if self.path == "/setup/browser":
                    return self.reply(200, browser_check())
                self.reply(404, {"error": "No such page."})
            except (ValueError, TypeError, AttributeError) as ex:
                too_big = str(ex) == "too big"
                self.reply(413 if too_big else 400, {"error": "That file is too big (8 MB at most)." if too_big
                                                     else "That didn't make sense to me. Reload the page and try again."})

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), H)


def bridge_loop():
    port = load_config()["bridge_port"]
    try:
        server = make_bridge(port)
    except OSError as ex:
        log(f"the settings page could not use port {port}:", repr(ex))
        return
    if not load_config()["setup_done"]:
        threading.Timer(1, lambda: subprocess.run(["open", setup_url()])).start()
    server.serve_forever()


def stats() -> dict:
    """Everything the side panel shows."""
    cfg, st = load_config(), load_state()
    xp = int(st.get("xp", 0))
    lvl, rname, nxt = rank(xp)
    floor = min(LEVELS[lvl - 1][0], xp)
    return {
        "lvl": lvl, "rank": rname, "xp": xp, "floor": floor, "next": nxt, "gates": next_gates(st),
        "focus": int(focus_today() // 60), "goal": cfg["daily_focus_goal_minutes"],
        "streak": streak(), "fun": int(st.get("fun_bank", 0)),
        "orders": st.get("orders", {}).get(today(), []),
        "wasted": sum(waste_summary(today()).values()),
        "tries": sum(st.get("attempts", {}).get(today(), {}).values()),
        "combo": combo(), "quests": quest_list(cfg), "chest_reward": chest_reward_text(cfg),
        "earned": earned(), "taken": taken(st), "unrated": unrated(), "blocked_apps": cfg["blocked_apps"],
        "unlocks": {k: v - time.time() for k, v in st.get("unlocks", {}).items() if v > time.time()},
        "drops": st.get("drops", {}).get(today(), {}),
    }


WARN_LINES = [
    "{app}. Reply, don't move in.",
    "{app}? Say 'brb, working' and mean it this time.",
    "Who's on {app}? If it's about work, fine. It's not, is it.",
    "{app}. Timer started. I'm a mother; I can count without a clock.",
    "Ah, {app}, where 'quick question' becomes a 40-minute podcast.",
    "Texting is allowed. Living in the group chat is not. Two minutes.",
]

BACK_LINES = [
    "I'm back. Tell me it went well, then go prove it.",
    "Back on. Whatever happened in there, the next hour is still yours to waste or not.",
    "Missed me? Don't answer. Open your task list.",
]


class Judge:
    """For everything that isn't hard-blocked: the local model decides if it's a waste, and nudges gently."""

    def __init__(self):
        self.day = today()
        self.verdicts: dict[str, dict] = {}
        self.pending: set[str] = set()
        self.key = None
        self.since = 0.0
        self.waste_secs = 0.0
        self.last_nudge = 0.0
        self.warn_on, self.warn_last = None, {}  # warn-only apps: what's in front now, last warning per app

    def warn(self, cfg: dict, what: str) -> bool:
        """Discord, WhatsApp & co.: never closed, but she notices the moment they're in front.
        Returns True if `what` is one of them (and then the AI judge stays out of it)."""
        now = time.time()
        if self.warn_on != what:  # just switched to it
            self.warn_on = what
            if now - self.warn_last.get(what, 0) >= cfg.get("warn_cooldown_minutes", 2) * 60:
                self.warn_last[what] = now
                notify(fresh(WARN_LINES).format(app=what), f"🐯 Tiger Mom · {what}", sound="Funk")
                log(f"warned: {what}")
        elif now - self.warn_last.get(what, now) >= cfg.get("warn_repeat_minutes", 5) * 60:  # still there
            mins = int((now - self.warn_last[what]) // 60)
            self.warn_last[what] = now
            notify(f"Still on {what}. At this point, invite your homework to the chat.",
                   f"🐯 Tiger Mom · {what}", sound="Funk")
            log(f"warned again: {what} (+{mins} min)")
        return True

    def decay(self, dt_s: float):
        self.waste_secs = max(0.0, self.waste_secs - dt_s)

    def observe(self, cfg: dict, app: str, url: str, title: str, dt_s: float):
        if self.day != today():
            self.__init__()
        host = (urlparse(url).hostname or "") if url else ""
        warn_app = next((a for a in cfg.get("warn_apps", []) if a == app), None) or next(
            (w for w in cfg.get("warn_sites", []) if host == w or host.endswith("." + w)), None)
        if warn_app:
            self.key = None
            ACT.add("chat", warn_app, dt_s)
            self.warn(cfg, warn_app)
            return
        self.warn_on = None
        if app in cfg["productive_apps"]:
            self.key = None
            self.decay(dt_s)
            ACT.add("focus", app, dt_s)
            add_focus(cfg, dt_s)
            return
        hit = next((k for k in cfg.get("productive_titles", []) if title and k.lower() in title.lower()), None) or \
            next((host for k in cfg.get("productive_sites", []) if host and k in host), None)
        if hit:
            self.key = None
            self.decay(dt_s)
            ACT.add("focus", "Canvas" if "instructure" in hit or hit.startswith("canvas.") else hit, dt_s)
            add_focus(cfg, dt_s)
            return
        if not cfg["ai_judge"] or not app or app in cfg["always_fine_apps"] or url.startswith("file:"):
            self.key = None
            self.decay(dt_s)
            ACT.add("other", app, dt_s)
            return
        host = (urlparse(url).hostname or "") if url else ""
        key = f"{app}|{host}|{title[:80]}"
        now = time.time()
        if key != self.key:
            self.key, self.since = key, now
        v = self.verdicts.get(key)
        if v is None:
            ACT.add("other", host or app, dt_s)
            if now - self.since >= cfg["ai_judge_after_seconds"] and key not in self.pending:
                self.pending.add(key)
                threading.Thread(target=self.judge, args=(cfg, key, app, url, title), daemon=True).start()
            return
        if v["verdict"] != "waste":
            self.decay(dt_s)
            if v["verdict"] == "productive":
                ACT.add("focus", host or app, dt_s)
                add_focus(cfg, dt_s)
            else:
                ACT.add("other", host or app, dt_s)
            return

        label = host or app
        ACT.add("waste", label, dt_s)
        combo_break(label)
        self.waste_secs += dt_s
        d = today()

        def add(s):
            day = s.setdefault("waste", {}).setdefault(d, {})
            day[label] = day.get(label, 0) + dt_s
        update_state(add)

        if (self.waste_secs >= cfg["nudge_after_minutes"] * 60
                and now - self.last_nudge >= cfg["nudge_cooldown_minutes"] * 60):
            self.last_nudge = now
            notify(remember(v["nudge"]) if v["nudge"] else f"{int(self.waste_secs // 60)} minutes on {label}. Is this the plan?",
                   f"Tiger Mom · {label}")
            log(f"nudge {label}: {v['nudge']}")

    def judge(self, cfg: dict, key: str, app: str, url: str, title: str):
        host = urlparse(url).hostname if url else ""
        what = f"App: {app}" + (f"\nSite: {host}\nPage title: {title[:160]}" if url else "")
        _, current, _ = CAL.snapshot()
        now_on = f"Calendar right now: {current[0]['title']}\n" if current else ""
        v = ask_json(cfg, (
            "Someone has this on screen. Sort it into one of three groups.\n"
            "productive: work, study, coding, writing, research, reading documentation, job applications, courses.\n"
            "neutral: email, messages, music, maps, banking, shopping for needs, news in passing, settings, search "
            "results, anything you're unsure about.\n"
            "waste: clearly entertainment. Funny videos, streams, celebrity gossip, memes, games, endless feeds.\n"
            "Examples: \"Two Sum - LeetCode\" productive. \"Inbox (3)\" neutral. \"Top 10 funniest fails\" waste. "
            "\"Checkout\" neutral. \"Introduction to Linear Algebra\" productive. \"Play Slope unblocked\" waste.\n"
            + (f"Their goals: {cfg['goals']}\n" if cfg["goals"] else "") + now_on + f"\n{what}\n\n"
            "reason: at most 8 words."),
            {"type": "object", "properties": {"reason": {"type": "string"},
                                              "verdict": {"type": "string", "enum": ["productive", "neutral", "waste"]}},
             "required": ["reason", "verdict"], "additionalProperties": False},
            timeout=90, max_tokens=80, temperature=0.1, system="You sort screens into groups. You are fair and brief.")
        verdict = v.get("verdict") if v.get("verdict") in ("productive", "neutral", "waste") else "neutral"
        nudge = ""
        if verdict == "waste":  # only now is a joke needed
            facts = f"{what}\n\nTrue facts:\n{mom_facts(cfg, pick=2)}"
            nudge = tidy(honest(ask_llm(cfg, (
                f"They should be working, and this is on their screen:\n{facts}\n\n"
                f"Write ONE dry line to them, at most 18 words, about what's on their screen. {not_again()}"),
                timeout=60, max_tokens=60), facts), 160)
        self.verdicts[key] = {"verdict": verdict, "nudge": nudge}
        self.pending.discard(key)
        log(f"judged {host or app}: {verdict}")  # the page title stays out of the log


# ---------------------------------------------------------------- watcher

class Watcher:
    def __init__(self):
        self.streak = 0.0          # seconds of mostly-continuous slacking
        self.last_nag = 0.0
        self.last_ai_nag = 0.0
        self.closed_once = False
        self.last_block = (None, 0.0)
        self.last_block_notice = 0.0
        self.seen = (None, 0.0, 0.0)  # (blocked thing on screen, first seen, last seen): must stay before a block
        self.pass_warned: set[str] = set()
        self.judge = Judge()

    def stop(self, cfg: dict, app: str, label: str):
        """Block mode: kick you off whatever it is, right now."""
        now = time.time()
        st = load_state()
        # Time ran out on something you were allowed to do (an earned unlock, fun minutes, a break) and it was
        # still open: close it, but that's not a "try". Once per thing per timer; opening it again counts.
        ended, why = st.get("unlocks", {}).get(label, 0), "reward"
        if not (0 < ended <= now < ended + 12 * 3600):
            ended, why = max(st.get("treat_until", 0), st.get("break_until", 0)), "fun minutes"
        forgiven = st.get("timer_closed", {})
        if 0 < ended <= now < ended + (12 * 3600 if why == "reward" else 1800) \
                and label not in forgiven.get(str(ended), []) and st.get("unlock_closed", {}).get(label) != ended:
            update_state(lambda s: s.__setitem__("timer_closed", {
                str(ended): s.get("timer_closed", {}).get(str(ended), []) + [label]}))
            self.last_block = (label, now)
            if app in BROWSERS:
                redirect_tab(app, blocked_url(label, 0, break_left(cfg)))
            else:
                quit_app(app)
            log(f"{why} over: closed {label} (not counted as a try)")
            notify(f"Time's up on your {why}. I closed {label}. That one doesn't count against you.", "Tiger Mom")
            return
        new_attempt = self.last_block[0] != label or now - self.last_block[1] > 15
        self.last_block = (label, now)
        d = today()
        attempts = load_state().get("attempts", {}).get(d, {}).get(label, 0)
        if new_attempt:
            attempts += 1

            def add(s):
                day = s.setdefault("attempts", {}).setdefault(d, {})
                day[label] = day.get(label, 0) + 1
            update_state(add)

        combo_break(label)
        if app in BROWSERS:
            redirect_tab(app, blocked_url(label, attempts, break_left(cfg)))
        else:
            quit_app(app)
        log(f"blocked {label} (try #{attempts} today)")

        if new_attempt and now - self.last_block_notice > 20:
            self.last_block_notice = now
            suffix = "" if attempts < 2 else f" That's {attempts} times today."
            notify(f"{label}? No.{suffix}", "Tiger Mom")
            if attempts >= 3 and now - self.last_nag >= cfg["nag_cooldown_seconds"]:
                self.streak = attempts * 60  # feeds the roast's "minutes" with something
                self.nag(cfg, label, 2)

    def nag(self, cfg: dict, label: str, level: int):
        mins = max(1, int(self.streak // 60))
        name = cfg["name"] or "kid"
        line = fresh(CANNED_NAGS).format(site=label, mins=mins, name=name)

        def go(line=line):
            if time.time() - self.last_ai_nag > 180:
                self.last_ai_nag = time.time()
                what = (f"They keep trying to open {label}; you've blocked it {mins} times today"
                        if cfg["mode"] == "block" else
                        f"They've been on {label} for {mins} minutes straight instead of working")
                facts = f"What just happened: {what}.\n\nFacts you can use:\n{mom_facts(cfg, pick=2)}"
                ai = tidy(honest(ask_llm(cfg, (
                    f"{facts}\n\nWrite ONE line, at most 18 words, that makes them laugh and close {label}. "
                    + ("Dry side-eye. " if level < 2 else "Theatrical exasperation. ")
                    + "Use at most one of the facts, the funniest one. If a task or calendar event fits, point them "
                    f"at it.\n{not_again()}"), timeout=60, max_tokens=60, temperature=0.9), facts), 160)
                if ai:
                    line = remember(ai)
            unit = "tries" if cfg["mode"] == "block" else "min"
            notify(line, f"Tiger Mom · {label} · {mins} {unit}")
            if level >= 2:
                speak(line, cfg)
            log(f"nag L{level} {label} {mins}m: {line}")

        threading.Thread(target=go, daemon=True).start()
        self.last_nag = time.time()

    def tick(self, cfg: dict, dt_s: float):
        st = load_state()
        if max(st.get("break_until", 0), st.get("treat_until", 0)) > time.time():
            ACT.add("break", "", dt_s)
            return
        if idle_seconds() > 300:
            self.streak = max(0.0, self.streak - dt_s)
            return
        app = front_app()
        url, title = active_tab(app) if app in BROWSERS else ("", "")

        label = classify(app, url, title, cfg)
        if label and unlocked(label) > 0:  # an unlock you earned (gaming reward): enjoy it, I'm counting
            left = unlocked(label)
            ACT.add("break", label, dt_s)
            if left < 60 and label not in self.pass_warned:
                self.pass_warned.add(label)
                notify(f"One minute left on {label}. Wrap it up.", "🎮 Unlock ending", sound="Funk")
            return
        self.pass_warned.discard(label)
        if not label:
            self.seen = (None, 0.0, 0.0)
            self.streak = max(0.0, self.streak - 2 * dt_s)
            if self.streak == 0:
                self.closed_once = False
            self.judge.observe(cfg, app, url, title, dt_s)
            return

        if cfg["mode"] == "block":
            # Only block what is really on screen: it must still be the visible tab on the next check.
            # A tab you flick past while switching windows, or a click to pause a video, isn't a try.
            now = time.time()
            same, first, last_seen = self.seen
            if same != label or now - last_seen > 2 * TICK + 1:
                first = now
            self.seen = (label, first, now)
            if now - first < TICK - 0.5:
                return
            self.stop(cfg, app, label)
            return

        self.streak += dt_s
        ACT.add("waste", label, dt_s)
        d = today()

        def add(s):
            day = s.setdefault("waste", {}).setdefault(d, {})
            day[label] = day.get(label, 0) + dt_s
        update_state(add)

        g, v, c = (cfg["grace_minutes"] * 60, cfg["voice_after_minutes"] * 60, cfg["close_tab_after_minutes"] * 60)
        cooled = time.time() - self.last_nag >= cfg["nag_cooldown_seconds"]
        if self.streak >= c and cfg["allow_close_tabs"] and app in BROWSERS:
            close_tab(app)
            msg = f"That's {int(self.streak // 60)} minutes on {label}. I closed it for you. You're welcome."
            notify(msg)
            speak(msg, cfg)
            log("closed tab:", label)
            self.streak = v  # come back and she starts at "loud"
            self.last_nag = time.time()
        elif self.streak >= v and cooled:
            self.nag(cfg, label, 2)
        elif self.streak >= g and cooled:
            self.nag(cfg, label, 1)


def calendar_loop():
    reminded: set[str] = set()
    while True:
        try:
            cfg = load_config()
            CAL.refresh(cfg)
            sync_calendar_tasks(cfg)
            _, _, upcoming = CAL.snapshot()
            now = dt.datetime.now().astimezone()
            for e in upcoming:
                key = e["title"] + e["start"].isoformat()
                if key not in reminded and (e["start"] - now).total_seconds() <= cfg["event_reminder_minutes"] * 60:
                    reminded.add(key)
                    where = f" ({e['where']})" if e["where"] else ""
                    notify(f"{e['title']}{where} at {hm(e['start'])}. Wrap up what you're doing.", "Tiger Mom · Calendar")
        except Exception as ex:
            log("calendar error:", repr(ex))
        time.sleep(30)


def watch_loop():
    watcher = Watcher()
    last = time.time()
    while True:
        time.sleep(TICK)
        now = time.time()
        gap = now - last
        last = now
        try:
            cfg = load_config()
            if not cfg["setup_done"]:  # watch nothing until they've said what to watch
                continue
            st = load_state()
            hour = dt.datetime.now().hour
            if (cfg["morning_briefing"] and hour >= cfg["morning_after_hour"] and st.get("last_morning") != today() and idle_seconds() < 60):
                d = today()
                update_state(lambda s: s.__setitem__("last_morning", d))
                threading.Thread(target=morning, args=(cfg,), daemon=True).start()
            if gap > 120:  # we just woke from sleep; don't count the gap
                log(f"woke after {int(gap)}s")
                continue
            watcher.tick(cfg, gap)
            quests_check(cfg)
            records_check(cfg)
            level_check(cfg)
        except Exception as ex:  # keep the daemon alive no matter what
            log("error:", repr(ex))


# Quit completely: for tests and proctored exams. Stops the background process itself.
LABEL = "app.tigermom.agent"
PLIST = Path("~/Library/LaunchAgents/app.tigermom.agent.plist").expanduser()


def daemon_running() -> bool:
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
                          capture_output=True).returncode == 0


def quit_completely() -> str:
    if not daemon_running():
        return "Tiger Mom is already off."
    update_state(lambda s: s.__setitem__("quit_at", time.time()))
    ACT.flush()
    log("quit completely: off until started again")
    # A plain exit would be restarted by launchd (KeepAlive), so unload the job. The launchctl call runs in its
    # own session so it survives launchd stopping this process when we're the one being unloaded.
    subprocess.Popen(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return ("Tiger Mom is off: nothing running, nothing watching. She comes back when you open "
            "\"Open Tiger Mom\" (Spotlight), run `tiger-mom start`, or log in again.")


def start_daemon() -> str:
    if daemon_running():
        return "Tiger Mom is already running."
    for _ in range(10):  # right after a quit, launchd can still be tearing the old one down
        if subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)],
                          capture_output=True).returncode == 0:
            return "Tiger Mom is back on."
        time.sleep(1)
    return f"Couldn't start her. Try: launchctl bootstrap gui/{os.getuid()} {PLIST}"


def take_break(cfg: dict, minutes: int) -> str:
    left = break_left(cfg)
    if load_state().get("break_until", 0) > time.time():
        return "You are already on a break. Greedy."
    if left <= 0:
        return f"Break? You used all {cfg['break_minutes_per_day']} minutes today. Back to work."
    mins = max(1, min(minutes, 20, left))
    d = today()

    def take(s):
        s["break_until"] = time.time() + mins * 60
        s.setdefault("breaks", {})[d] = s.get("breaks", {}).get(d, 0) + mins
    update_state(take)
    msg = (f"{minutes} minutes? You get {mins}. I'm timing you." if minutes > mins
           else f"Fine. {mins} minutes. Not one more.")
    return msg + f" ({left - mins} min of breaks left today.)"


def short(text: str, n: int = 28) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def make_side_panel(on_dismiss, stats_fn, on_order, on_spend, on_task, on_pass=None, on_rate=None):
    """Tiger Mom's tab, docked on the right edge of the screen at all times.
    Collapsed: 🐯, your level, a focus bar, and a count of unread messages.
    Expanded: level and XP, focus today, streak, fun minutes, today's tasks (tick, add, edit, delete),
    her messages.
    It never takes focus away from what you're typing. Main thread only."""
    from AppKit import (NSAppearance, NSAttributedString, NSBackingStoreBuffered, NSBox, NSButton, NSColor,
                        NSFloatingWindowLevel, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                        NSMakeRect, NSPanel, NSScreen, NSScrollView, NSText, NSTextField, NSView,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSObject

    rgb = NSColor.colorWithCalibratedRed_green_blue_alpha_
    # Graphite console: one surface split by hairline seams; color only means something.
    BG = rgb(0.071, 0.090, 0.078, 0.985)                  # graphite panel
    WHITE = rgb(0.894, 0.914, 0.898, 1.0)                 # ink (named WHITE from the first dark theme)
    GRAY = rgb(0.553, 0.596, 0.569, 1.0)                  # muted
    DIM = rgb(0.498, 0.541, 0.514, 1.0)                   # quiet text, still readable
    TRACK = rgb(0.137, 0.165, 0.149, 1.0)                 # seams and unlit meter segments
    GREEN = rgb(0.373, 0.827, 0.553, 1.0)                 # jade: earned / done
    ORANGE = rgb(0.890, 0.710, 0.373, 1.0)                # amber: in progress, rewards
    PINK = rgb(0.910, 0.412, 0.373, 1.0)                  # coral: waste
    FIELD = rgb(0.047, 0.059, 0.051, 1.0)

    def font(size, bold=False):
        return NSFont.systemFontOfSize_weight_(size, 0.3 if bold else 0.0)

    def mono(size, bold=False):
        return NSFont.monospacedSystemFontOfSize_weight_(size, 0.23 if bold else 0.0)
    TAB_W, TAB_H, W, PAD, MAX_SHOWN = 44, 104, 320, 14, 3
    SECTIONS = ["level", "today", "quests", "rewards", "rate", "tasks", "mom"]
    INNER = W - 2 * PAD

    class TigerSideTarget(NSObject):
        def expand_(self, _):
            side.expanded = True
            side.render(force=True)

        def collapse_(self, _):
            side.save_edits()
            side.expanded = side.edit_mode = False
            side.render(force=True)

        def dismiss_(self, _):
            side.dismiss()

        def order_(self, sender):
            on_order(int(sender.tag()))
            side.render(force=True)

        def spend_(self, _):  # first click only asks
            side.confirm_spend = time.time()
            side.render(force=True)

        def spendYes_(self, _):
            side.confirm_spend = 0.0
            on_spend()
            side.render(force=True)

        def spendNo_(self, _):
            side.confirm_spend = 0.0
            side.render(force=True)

        def usePass_(self, sender):
            if on_pass:
                on_pass(int(sender.tag()))
                side.render(force=True)

        def toggleSection_(self, sender):
            key = SECTIONS[int(sender.tag())]
            side.closed ^= {key}
            closed = sorted(side.closed)
            update_state(lambda s: s.__setitem__("panel_closed", closed))
            side.render(force=True)

        def toggleEdit_(self, _):
            if side.edit_mode:
                side.save_edits()
            side.edit_mode = not side.edit_mode
            side.render(force=True)

        def addTask_(self, sender):
            text = str(sender.stringValue()).strip()
            if text:
                on_task("add", -1, text)
                side.render(force=True)
                side.focus_add()  # keep typing the next one

        def editTask_(self, sender):
            on_task("edit", int(sender.tag()), str(sender.stringValue()))

        def removeTask_(self, sender):
            i = int(sender.tag())
            if i in side.task_fields:
                side.task_fields[i].setStringValue_("")  # an empty box is deleted when edits are saved
                side.save_edits()
            else:
                on_task("remove", i, "")
            side.render(force=True)

    class TigerSideTargetToast(NSObject):
        def closeToast_(self, _):
            side.hide_toast()

        def rate_(self, sender):  # tag = reward id * 100 + score
            side.hide_toast()
            if on_rate:
                rid, score = divmod(int(sender.tag()), 100)
                on_rate(rid, score)
            side.render(force=True)

    toast_target = TigerSideTargetToast.alloc().init()

    class TigerPanel(NSPanel):
        def canBecomeKeyWindow(self):  # so you can type into the task boxes
            return True

    target = TigerSideTarget.alloc().init()

    def label(text, size, color, bold=False, wrap=None, code=False):
        f = NSTextField.labelWithString_(text)
        f.setFont_(mono(size, bold) if code else font(size, bold))
        f.setTextColor_(color)
        if wrap:
            f.cell().setWraps_(True)
            f.setLineBreakMode_(0)  # word wrap
            f.setMaximumNumberOfLines_(0)
            f.setPreferredMaxLayoutWidth_(wrap)
            h = f.cell().cellSizeForBounds_(NSMakeRect(0, 0, wrap, 10000)).height
            f.setFrame_(NSMakeRect(0, 0, wrap, h))
        else:
            f.sizeToFit()
        return f

    def button(title, action, frame, tip, size=15, color=GRAY, tag=0, code=False):
        b = NSButton.alloc().initWithFrame_(frame)
        b.setBordered_(False)
        b.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(
            title, {NSForegroundColorAttributeName: color, NSFontAttributeName: mono(size) if code else font(size)}))
        b.setTarget_(target)
        b.setAction_(action)
        b.setTag_(tag)
        if tip:
            b.setToolTip_(tip)
        return b

    def field(text, action, w, placeholder="", tag=0):
        f = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, w, 22))
        f.setStringValue_(text)
        f.setPlaceholderString_(placeholder)
        f.setFont_(font(12))
        f.setBezeled_(True)
        f.setBezelStyle_(0)  # square
        f.setDrawsBackground_(True)
        f.setBackgroundColor_(FIELD)
        f.setTextColor_(WHITE)
        f.cell().setScrollable_(True)
        f.setTarget_(target)
        f.setAction_(action)  # fires on Enter
        f.setTag_(tag)
        return f

    def rect(w, h, fill, radius=0, border=None):
        b = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        b.setBoxType_(4)  # custom
        b.setTitlePosition_(0)
        b.setFillColor_(fill)
        b.setCornerRadius_(radius)
        if border:
            b.setBorderColor_(border)
            b.setBorderWidth_(1)
        else:
            b.setBorderWidth_(0)
        return b

    def score_row(rid, width, tgt):
        """Ten square buttons, 1 to 10, laid out across `width` starting at x=0. Low = coral, high = jade."""
        gap = 3
        bw = (width - 9 * gap) / 10
        out = []
        for n in range(1, 11):
            col = PINK if n <= 4 else GREEN if n >= 7 else WHITE
            box = NSView.alloc().initWithFrame_(NSMakeRect((n - 1) * (bw + gap), 0, bw, 22))
            box.addSubview_(rect(bw, 22, TRACK))
            b = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, bw, 22))
            b.setBordered_(False)
            b.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(
                str(n), {NSForegroundColorAttributeName: col, NSFontAttributeName: mono(11, True)}))
            b.setTarget_(tgt)
            b.setAction_("rate:")
            b.setTag_(rid * 100 + n)
            b.setToolTip_(f"{n}/10 · teaches the AI what rewards you actually want")
            box.addSubview_(b)
            out.append(box)
        return out

    def background(w, h):
        # 12pt wider than the panel, so the right-hand rounded corners hang off the screen edge.
        v = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        v.addSubview_(rect(w + 18, h, BG, 6, TRACK))
        return v

    class Stack:
        """Lays views out top to bottom; AppKit counts y from the bottom, so positions are fixed up at the end."""
        def __init__(self):
            self.items, self.y = [], PAD

        def add(self, view, x=PAD, gap=8, same_row=False):
            h = view.frame().size.height
            if same_row:  # align with the previous item instead of going below it
                _, _, top, ph = self.items[-1]
                self.items.append((view, x, top + (ph - h) / 2, h))
                return
            self.items.append((view, x, self.y, h))
            self.y += h + gap

        def bar(self, frac, color, gap=10, x=PAD, w=INNER, segs=10, h=6):
            """Segmented meter: lit segments are progress, unlit ones stay as seams."""
            lit = segs if frac >= 1 else min(segs - 1, int(max(0.0, frac) * segs + 1e-9))
            if 0 < frac < 1 and lit == 0:
                lit = 1
            sw = (w - (segs - 1) * 2) / segs
            for k in range(segs):
                self.add(rect(sw, h, color if k < lit else TRACK), x=x + k * (sw + 2),
                         gap=0, same_row=k > 0)
            self.y += gap

        def seam(self, gap=14):
            self.y += 2
            self.add(rect(W, 1, TRACK), x=0, gap=gap)

        def build(self, w):
            h = self.y - 8 + PAD
            v = background(w, h)
            for view, x, top, vh in self.items:
                f = view.frame()
                view.setFrame_(NSMakeRect(x, h - top - vh, f.size.width, vh))
                v.addSubview_(view)
            return v, h

    class Side:
        @staticmethod
        def new_panel(cls, level):
            p = cls.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, TAB_W, TAB_H), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
                NSBackingStoreBuffered, False)
            p.setLevel_(level)
            p.setOpaque_(False)
            p.setBackgroundColor_(NSColor.clearColor())
            p.setHasShadow_(True)
            p.setHidesOnDeactivate_(False)
            p.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
            p.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | NSWindowCollectionBehaviorStationary
                                     | NSWindowCollectionBehaviorFullScreenAuxiliary)
            return p

        def __init__(self):
            p = self.new_panel(TigerPanel, NSFloatingWindowLevel)
            self.toast_panel = self.new_panel(NSPanel, NSFloatingWindowLevel + 1)  # above the side tab
            self.toast_until = 0.0
            self.panel, self.msgs, self.expanded, self.edit_mode = p, [], False, False
            self.task_fields, self.add_field = {}, None
            self.closed = set(load_state().get("panel_closed", []))
            self.confirm_spend = 0.0  # when you clicked "spend", so the panel asks before spending

        def toast(self, title, text, seconds=7, rate=None):
            """Her banner: top-right corner, gone after a few seconds or when you click it.
            With `rate`, it asks you to score the reward 1-10 and stays up longer."""
            tw, inner = 340, 340 - 2 * PAD
            t = label(title, 11, GREEN, code=True)
            body = label(text, 13, WHITE, wrap=inner)
            rows = 50 if rate else 0
            h = PAD + t.frame().size.height + 4 + body.frame().size.height + rows + PAD
            v = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, tw, h))
            v.addSubview_(rect(tw, h, BG, 6, TRACK))
            t.setFrameOrigin_((PAD, h - PAD - t.frame().size.height))
            body.setFrameOrigin_((PAD, PAD + rows))
            v.addSubview_(t)
            v.addSubview_(body)
            b = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, tw, h))
            b.setTransparent_(True)
            b.setTarget_(toast_target)
            b.setAction_("closeToast:")
            b.setToolTip_("Click to dismiss")
            v.addSubview_(b)
            if rate:
                seconds = max(seconds, 45)
                q = label("rate it · 1 never again · 10 more of this", 11, GRAY, code=True)
                q.setFrameOrigin_((PAD, PAD + 26))
                v.addSubview_(q)
                for b_ in score_row(rate, inner, toast_target):
                    f_ = b_.frame()
                    b_.setFrameOrigin_((PAD + f_.origin.x, PAD - 2))
                    v.addSubview_(b_)
            vf = NSScreen.mainScreen().visibleFrame()
            self.toast_panel.setContentView_(v)
            self.toast_panel.setFrame_display_(NSMakeRect(vf.origin.x + vf.size.width - tw - 12,
                                                          vf.origin.y + vf.size.height - h - 10, tw, h), True)
            self.toast_panel.orderFrontRegardless()
            self.toast_until = time.time() + seconds

        def hide_toast(self):
            self.toast_until = 0.0
            self.toast_panel.orderOut_(None)

        def tick(self):
            if self.toast_until and time.time() > self.toast_until:
                self.hide_toast()

        def add(self, msgs):
            self.msgs += msgs
            self.render(force=not (self.edit_mode or self.typing()))

        def save_edits(self):
            """Edit mode: store whatever is in the task boxes (an emptied box deletes its task)."""
            if not self.edit_mode:
                return
            for i in sorted(self.task_fields, reverse=True):  # from the end, so deletions don't shift the rest
                on_task("edit", i, str(self.task_fields[i].stringValue()))
            self.task_fields = {}

        def focus_add(self):
            if self.add_field is not None:
                self.panel.makeKeyWindow()
                self.panel.makeFirstResponder_(self.add_field)

        def open(self, add=False):
            self.expanded = True
            self.render(force=True)
            if add:
                self.focus_add()

        def in_box(self):
            """The cursor is in one of the panel's text boxes (it stays there after you leave the panel)."""
            return bool(self.panel.isKeyWindow()) and isinstance(self.panel.firstResponder(), NSText)

        def typing(self):
            """Something half-typed that a redraw would throw away. An empty box with the cursor in it doesn't
            count, or the panel would stop refreshing for good after you add a task."""
            return self.in_box() and self.add_field is not None and bool(str(self.add_field.stringValue()).strip())

        def dismiss(self):
            msgs, self.msgs = self.msgs, []
            self.render(force=True)
            if msgs:
                on_dismiss(msgs)

        def tab_view(self, st):
            v = background(TAB_W, TAB_H)

            def put(view, y):
                view.setFrameOrigin_(((TAB_W - view.frame().size.width) / 2, y))
                v.addSubview_(view)
            if self.msgs:
                dot = rect(6, 6, GREEN)
                put(dot, 90)
            zmin, mult = st["combo"]
            if zmin >= 1:  # live combo: minutes so far, then the multiplier
                put(label(f"×{mult}" if mult >= 2 else f"{int(zmin)}m", 11, ORANGE if mult >= 2 else GRAY,
                          bold=True, code=True), 70)
            put(label("LV", 9, GRAY, code=True), 52)
            put(label(str(st["lvl"]), 20, WHITE, bold=True, code=True), 26)
            frac = st["focus"] / max(st["goal"], 1)
            lit = min(5, int(frac * 5 + 1e-9))
            for k in range(5):
                seg = rect(4, 6, (GREEN if frac >= 1 else ORANGE) if k < lit else TRACK)
                seg.setFrameOrigin_((9 + k * 6, 12))
                v.addSubview_(seg)
            tip = f"Lv {st['lvl']} · {st['xp']} XP · focus {st['focus']}/{st['goal']} min" + \
                  (f" (+{st['focus'] - st['goal']} overtime)" if st["focus"] > st["goal"] else "") + \
                  (f" · combo x{st['combo'][1]}, {int(st['combo'][0])} min unbroken" if st["combo"][0] >= 1 else "") + \
                  (f" · {len(self.msgs)} new from Tiger Mom" if self.msgs else "") + ". Click to open."
            v.addSubview_(button("", "expand:", NSMakeRect(0, 0, TAB_W, TAB_H), tip))
            return v, TAB_W, TAB_H

        def full_view(self, st):
            s = Stack()

            def right(text, size=11, color=GRAY, code=True):  # pinned to the right edge of the current row
                lab = label(text, size, color, code=code)
                s.add(lab, x=W - PAD - lab.frame().size.width, same_row=True)

            def head(text, meta=None, color=WHITE):
                s.add(label(text, 11, color, bold=True, code=True), gap=10)
                if meta:
                    right(meta)

            def section(key, title, meta=None):
                """A foldable block: a clickable header row; returns whether the body is showing."""
                is_open = key not in self.closed
                row = label(("− " if is_open else "+ ") + title, 11, WHITE, bold=True, code=True)
                s.add(row, gap=10 if is_open else 4)
                if meta:
                    right(meta)
                top = s.items[-1][2] if not meta else s.items[-2][2]
                hit = button("", "toggleSection:", NSMakeRect(0, 0, W, 26),
                             ("Fold " if is_open else "Unfold ") + title, tag=SECTIONS.index(key))
                s.items.append((hit, 0, top - 6, 26))
                return is_open

            def mark(state):  # a drawn square: open = outline, done = filled jade, missed = filled dim
                return rect(10, 10, GREEN if state == "done" else DIM if state == "missed" else BG, 0,
                            None if state != "open" else GRAY)

            s.add(label("tigermom", 12, WHITE, code=True), x=PAD + 13, gap=4)
            s.add(rect(7, 7, GREEN), same_row=True)
            s.add(button("›", "collapse:", NSMakeRect(0, 0, 24, 24), "Tuck it back to the side", 18),
                  x=W - PAD - 18, same_row=True)
            s.seam()

            # level + the four things the next one needs
            s.add(label(str(st["lvl"]), 30, WHITE, bold=True, code=True), gap=4)
            num_w = s.items[-1][0].frame().size.width
            s.add(label(st["rank"], 14, WHITE, bold=True), x=PAD + num_w + 10, same_row=True)
            if st["gates"]:
                met = sum(g[3] for g in st["gates"])
                s.y += 8
                open_ = section("level", f"next level · lv {st['lvl'] + 1}", f"{met} of {len(st['gates'])} met")
                for name, have, need, ok in (st["gates"] if open_ else []):
                    s.add(label(name.lower(), 12, WHITE if ok else GRAY), gap=5)
                    right(f"{gate_num(have)}/{gate_num(need)}" + (" ✓" if ok else ""), color=GREEN if ok else GRAY)
                    s.bar(min(1.0, have / need) if need else 1.0,
                          GREEN if ok else ORANGE if have else GRAY, gap=12)
            else:
                s.add(label(f"{st['xp']:,} xp · the top. Stay there.", 11, GRAY, code=True), gap=12)
            s.seam()

            over = st["focus"] - st["goal"]
            zmin, mult = st["combo"]
            if section("today", "today", f"{st['focus']}/{st['goal']} min · combo ×{mult}"):
                self.today_body(s, st, head, right, over)
            s.seam()
            self.rest(s, st, head, right, section, mark)
            v, h = s.build(W)
            return v, W, h

        def today_body(self, s, st, head, right, over):
            head("focus today", f"{st['focus']}/{st['goal']} min")
            s.bar(st["focus"] / max(st["goal"], 1), GREEN if over >= 0 else ORANGE, gap=8 if over > 0 else 14)
            if over > 0:
                s.add(label(f"goal met · +{fmt_mins(over * 60)} overtime", 11, GREEN, code=True), gap=14)
            zmin, mult = st["combo"]
            nxt = next(((t, m) for t, m in COMBO_TIERS if m > mult), None)
            if nxt:
                lo = max(t for t, m in COMBO_TIERS if m == mult)
                head(f"combo ×{mult}", f"{int(zmin)} min · ×{nxt[1]} at {nxt[0]}")
                s.bar((zmin - lo) / (nxt[0] - lo), ORANGE, gap=14)
            else:
                head(f"combo ×{mult}", f"{int(zmin)} min · max")
                s.bar(1.0, ORANGE, gap=14)
            for name, val in (("streak", f"{st['streak']} day{'s' if st['streak'] != 1 else ''}"),
                              ("fun minutes", f"{st['fun']} banked")):
                s.add(label(name, 12, GRAY), gap=7)
                right(val, color=WHITE)
            if time.time() - self.confirm_spend < 20:  # asked, not answered yet (gives up after 20 s)
                s.add(label(f"spend 10 of your {st['fun']} fun minutes?", 11, WHITE, bold=True, code=True), gap=6)
                s.add(label("everything unblocks for 10 minutes", 11, GRAY, code=True), gap=8)
                s.add(button("yes, spend 10", "spendYes:", NSMakeRect(0, 0, 110, 20),
                             "Spend 10 fun minutes now", 11, ORANGE, code=True), x=PAD - 2, gap=4)
                s.add(button("cancel", "spendNo:", NSMakeRect(0, 0, 60, 20), "Keep your fun minutes", 11, GRAY,
                             code=True), x=W - PAD - 56, same_row=True)
            else:
                s.add(button("spend 10 fun minutes →", "spend:", NSMakeRect(0, 0, 170, 18),
                             "Unblock everything for 10 minutes, paid from your fun minutes (asks first)", 11,
                             ORANGE, code=True), x=PAD - 2, gap=4)

        def rest(self, s, st, head, right, section, mark):
            qs = st["quests"]
            done_n = sum(q["status"] == "done" for q in qs)
            quests_open = section("quests", "quests", "chest opened" if done_n == len(qs) else f"{done_n}/{len(qs)} done")
            for q in (qs if quests_open else []):
                text = label(q["text"], 12, GRAY if q["status"] != "open" else WHITE, wrap=INNER - 20)
                s.add(text, x=PAD + 20, gap=3)
                box = mark(q["status"])
                box.setFrame_(NSMakeRect(0, 0, 10, 10))
                s.items.append((box, PAD, s.items[-1][2] + 3, 10))
                reward = (q["reward"] or "").replace("🎁", "").strip()
                pay = f"+{q['xp']} xp" + (f" · {reward}" if reward and q["status"] == "open" else "")
                s.add(label(pay, 11, ORANGE if q["status"] == "open" else DIM, code=True), x=PAD + 20, gap=9)
            if quests_open and done_n < len(qs):
                chest = st["chest_reward"].replace("🎁", "").strip()
                s.add(label(f"all three → {chest}", 11, ORANGE, code=True, wrap=INNER), gap=10)
            games = [v for k, v in st["unlocks"].items() if k in st["blocked_apps"]]
            shown = ([("games", max(games))] if games else []) + \
                [(k, v) for k, v in st["unlocks"].items() if k not in st["blocked_apps"]]
            for name, secs in shown:
                s.add(label(f"{name} unblocked · {int(secs // 60) + 1} min left", 12, GREEN, bold=True, code=True), gap=8)
            drops = st["drops"]
            if quests_open:
                got = " · ".join(f"{k} {drops[k]}" for k in ("common", "rare", "epic", "legendary") if drops.get(k))
                s.add(label("drops today · " + (got or "none yet, they're random"), 11, DIM, code=True), gap=6)
            s.seam()
            if (st["earned"] or st["taken"]) and section("rewards", "rewards", f"{len(st['earned'])} waiting" if st["earned"] else f"undo for {UNDO_MIN} min"):
                for i, x in enumerate(st["taken"]):  # tag -1, -2, …: undo
                    s.add(label("taken · " + x["text"], 12, GRAY, wrap=INNER - 64), gap=2)
                    s.add(button("undo", "usePass:", NSMakeRect(0, 0, 60, 20), "Didn't start it? Put it back",
                                 11, ORANGE, tag=-(i + 1), code=True), x=W - PAD - 56, same_row=True)
                    s.y += 6
                for i, x in enumerate(st["earned"]):
                    s.add(label(x["text"], 12, WHITE, wrap=INNER - 64), gap=2)
                    s.add(button("start →" if x.get("unlock") else "done", "usePass:", NSMakeRect(0, 0, 60, 20),
                                 "Taking it now" + (": starts the timer" if x.get("unlock") else ""),
                                 11, GREEN, tag=i, code=True), x=W - PAD - 56, same_row=True)
                    s.add(label(reward_when(x), 11, DIM, code=True), gap=8)
            if st["unrated"] and section("rate", "rate rewards", "10 = more of this"):
                for x in st["unrated"][-3:]:
                    s.add(label(x["text"], 12, WHITE, wrap=INNER), gap=6)
                    for k, box in enumerate(score_row(x["id"], INNER, toast_target)):
                        s.add(box, x=PAD + box.frame().origin.x, gap=0, same_row=k > 0)
                    s.y += 12
            if st["earned"] or st["taken"] or st["unrated"]:
                s.seam()

            n_done = sum(o["done"] for o in st["orders"])
            tasks_open = section("tasks", "tasks", f"{n_done}/{len(st['orders'])} done" if st["orders"] else "none yet")
            if tasks_open and (st["orders"] or self.edit_mode):
                meta_x = s.items[-2][1]  # the "n/m done" text, pinned right
                title = "save" if self.edit_mode else "edit"
                bw = 44
                b = button(title, "toggleEdit:", NSMakeRect(0, 0, bw, 18),
                           "Save your changes" if self.edit_mode else "Rename or delete tasks", 11,
                           GREEN if self.edit_mode else ORANGE, code=True)
                s.add(b, x=meta_x - bw - 6, same_row=True)
            self.task_fields = {}
            for i, o in enumerate(st["orders"] if tasks_open else []):
                if self.edit_mode:
                    f = field(o["text"], "editTask:", INNER - 58, tag=i)
                    self.task_fields[i] = f
                    s.add(f, gap=8)
                    s.add(button("delete", "removeTask:", NSMakeRect(0, 0, 52, 22), "Delete this task", 11,
                                 PINK, tag=i, code=True), x=W - PAD - 52, same_row=True)
                    continue
                text = label(o["text"], 12, GRAY if o["done"] else WHITE, wrap=INNER - 22)
                s.add(text, x=PAD + 20, gap=8)
                top = s.items[-1][2]
                box = mark("done" if o["done"] else "open")
                s.items.append((box, PAD, top + 3, 10))
                if not o["done"]:
                    hit = button("", "order:", NSMakeRect(0, 0, INNER, text.frame().size.height + 4), "Done? +50 XP",
                                 tag=i)
                    s.items.append((hit, PAD, top - 2, text.frame().size.height + 4))
            self.add_field = None
            if tasks_open:
                self.add_field = field("", "addTask:", INNER, "add a task, press enter")
                s.add(self.add_field, gap=10)
            s.add(label(f"wasted today {fmt_mins(st['wasted'])} · blocked {st['tries']}×", 11,
                        PINK if st["tries"] else DIM, code=True), gap=6)

            if self.msgs:
                s.seam()
                mom_open = section("mom", "mom", f"{len(self.msgs)} new")
                for m in (self.msgs[-MAX_SHOWN:][::-1] if mom_open else []):
                    s.add(label(dt.datetime.fromtimestamp(m["t"]).strftime("%-I:%M %p").lower(), 11, DIM, code=True), gap=3)
                    s.add(label(m["text"], 13, WHITE, wrap=INNER), gap=12)
                older = len(self.msgs) - MAX_SHOWN
                if mom_open and older > 0:
                    s.add(label(f"+{older} earlier", 11, DIM, code=True), gap=6)
                if mom_open:  # destructive-ish, so it sits alone at the bottom
                    s.add(button("clear messages", "dismiss:", NSMakeRect(0, 0, 120, 18),
                                 "Clear these: her latest line moves up to the menu bar", 11, GRAY, code=True),
                          x=PAD - 2, gap=4)

        def render(self, force=False):
            if not force and (self.edit_mode or self.typing()):
                return  # don't rebuild under your fingers
            refocus = self.in_box() and not self.edit_mode  # the empty "add a task" box had the cursor: keep it
            try:
                st = stats_fn()
            except Exception as ex:  # never let a bad state file take the panel down
                log("side panel stats failed:", repr(ex))
                return
            old = self.panel.contentView()
            from_top = None  # how far down you had scrolled, so a refresh doesn't throw you back up
            if self.expanded and isinstance(old, NSScrollView):
                doc_h = old.documentView().frame().size.height
                clip = old.contentView().bounds()
                from_top = doc_h - (clip.origin.y + clip.size.height)
            v, w, h = self.full_view(st) if self.expanded else self.tab_view(st)
            vf = NSScreen.mainScreen().visibleFrame()
            right, bottom, height = vf.origin.x + vf.size.width, vf.origin.y, vf.size.height
            room = height - 16
            if h > room:  # too tall for the screen: scroll inside the panel
                sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, w, room))
                sv.setDrawsBackground_(False)
                sv.setHasVerticalScroller_(True)
                sv.setHasHorizontalScroller_(False)
                sv.setScrollerStyle_(1)  # overlay: only shows while scrolling
                sv.setDocumentView_(v)
                off = max(0.0, min(h - room, (h - room) - (from_top or 0.0)))
                sv.contentView().scrollToPoint_((0, off))  # AppKit counts y from the bottom
                sv.reflectScrolledClipView_(sv.contentView())
                v, h = sv, room
            top = min(bottom + height * 0.62 + TAB_H / 2, bottom + height - 8)  # a bit above the middle
            y = max(bottom + 8, top - h)
            self.panel.setContentView_(v)
            self.panel.setFrame_display_(NSMakeRect(right - w, y, w, h), True)
            self.panel.orderFrontRegardless()
            if refocus and self.expanded:
                self.focus_add()

    side = Side()
    side.render(force=True)
    return side


def make_takeover():
    """The morning briefing, full screen, over everything (menu bar and Dock included), on every Space.
    "Start my day" or Esc closes it. Links open in your normal browser. Main thread only."""
    from AppKit import (NSApp, NSAttributedString, NSBackingStoreBuffered, NSButton, NSColor, NSFont,
                        NSFontAttributeName, NSForegroundColorAttributeName, NSMakeRect, NSScreen,
                        NSScreenSaverWindowLevel, NSViewHeightSizable, NSViewMinXMargin, NSViewMinYMargin,
                        NSViewWidthSizable, NSWindow, NSWindowCollectionBehaviorCanJoinAllSpaces,
                        NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless)
    from Foundation import NSURL, NSObject
    from WebKit import WKWebView, WKWebViewConfiguration

    class TakeoverWindow(NSWindow):
        def canBecomeKeyWindow(self):
            return True

        def cancelOperation_(self, _):  # Esc
            take.close()

    class Delegate(NSObject):
        def close_(self, _):
            take.close()

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, handler):
            url = action.request().URL()
            if action.navigationType() == 0 and url and url.scheme() in ("http", "https"):
                open_urls([str(url.absoluteString())])  # links open in your browser, not in here
                handler(0)
                return
            handler(1)

    class Takeover:
        def __init__(self):
            self.win = None
            self.path = None

        def is_open(self):
            return bool(self.win and self.win.isVisible())

        def show(self, path: str, visible: bool = True):
            self.path = path
            frame = NSScreen.mainScreen().frame()
            if not self.win:
                w = TakeoverWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                    frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
                w.setLevel_(NSScreenSaverWindowLevel)
                w.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                         | NSWindowCollectionBehaviorFullScreenAuxiliary)
                w.setBackgroundColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(0.043, 0.055, 0.047, 1))
                w.setReleasedWhenClosed_(False)
                web = WKWebView.alloc().initWithFrame_configuration_(
                    NSMakeRect(0, 0, frame.size.width, frame.size.height), WKWebViewConfiguration.alloc().init())
                web.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
                web.setNavigationDelegate_(delegate)
                w.contentView().addSubview_(web)
                b = NSButton.alloc().initWithFrame_(NSMakeRect(frame.size.width - 190, frame.size.height - 58, 166, 36))
                b.setBezelStyle_(1)
                b.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(
                    "Start my day  ✕", {NSForegroundColorAttributeName: NSColor.whiteColor(),
                                        NSFontAttributeName: NSFont.boldSystemFontOfSize_(14)}))
                b.setBezelColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.35, 0.21, 1))
                b.setToolTip_("Close the briefing (Esc). It's in the 🐯 menu as Open today's report.")
                b.setTarget_(delegate)
                b.setAction_("close:")
                b.setAutoresizingMask_(NSViewMinXMargin | NSViewMinYMargin)
                w.contentView().addSubview_(b)
                self.win, self.web = w, web
            self.win.setFrame_display_(frame, True)
            p = Path(path)
            self.web.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(p)),
                                                          NSURL.fileURLWithPath_(str(p.parent)))
            if visible:  # (tests render it without putting it on screen)
                NSApp.activateIgnoringOtherApps_(True)
                self.win.makeKeyAndOrderFront_(None)
                self.win.makeFirstResponder_(self.web)

        def update(self, path: str):
            """The full briefing is ready: swap it in if the quick one is still up."""
            if self.is_open():
                self.show(path)
            else:
                notify("Your full briefing is ready: 🐯 menu → Open today's report.", "🐯 Morning briefing", sound="Glass")

        def close(self):
            if self.win:
                self.win.orderOut_(None)
            log("briefing closed")

    delegate = Delegate.alloc().init()
    take = Takeover()
    return take


def run_menubar():
    """Your schedule in the menu bar, always visible. Runs on the main thread."""
    import rumps
    from AppKit import NSApplication

    class TigerBar(rumps.App):
        def __init__(self):
            super().__init__("Tiger Mom", title="🐯", quit_button=None)
            self.sig = None
            self.flash_text, self.flash_until = "", 0.0
            self.takeover = None
            try:
                self.side = make_side_panel(self.dismissed, stats, lambda i: self.order(i),
                                            lambda: self.do_spend(), lambda op, i, text: self.task(op, i, text),
                                            lambda i: self.use_pass(i), lambda rid, score: self.rate(rid, score))
            except Exception as ex:  # no side tab? messages go straight to the menu bar
                log("side panel unavailable:", repr(ex))
                self.side = None
            try:
                self.inbox_pos = INBOX.stat().st_size  # don't replay old messages after a restart
            except OSError:
                self.inbox_pos = 0
            if load_state().get("quit_at"):  # started again after "Quit completely"
                update_state(lambda st: st.pop("quit_at", None))
                notify(fresh(BACK_LINES), sound="Glass")
            self.timer = rumps.Timer(self.refresh, 20)
            self.timer.start()
            self.poller = rumps.Timer(self.poll, 1)
            self.poller.start()

        def poll(self, _=None):
            if self.side and load_config()["setup_done"]:
                self.side.tick()
            try:
                size = INBOX.stat().st_size
            except OSError:
                return
            if size < self.inbox_pos:
                self.inbox_pos = 0
            if size == self.inbox_pos:
                return
            with open(INBOX, "rb") as f:
                f.seek(self.inbox_pos)
                data = f.read()
            end = data.rfind(b"\n") + 1  # only whole lines
            self.inbox_pos += end
            msgs = []
            for ln in data[:end].splitlines():
                try:
                    msgs.append(json.loads(ln))
                except ValueError:
                    pass
            for m in msgs:
                if m.get("takeover"):
                    try:
                        if self.takeover is None:
                            self.takeover = make_takeover()
                        (self.takeover.update if m.get("update") else self.takeover.show)(m["takeover"])
                    except Exception as ex:  # no WebKit? fall back to a browser tab
                        log("takeover unavailable:", repr(ex))
                        open_urls([Path(m["takeover"]).as_uri()])
            toasts = [m for m in msgs if m.get("toast")]
            msgs = [m for m in msgs if not m.get("toast") and m.get("text")]
            if toasts:
                if self.side:
                    self.side.toast(toasts[-1].get("title", "Tiger Mom"), toasts[-1]["text"], rate=toasts[-1].get("rate"))
                else:
                    osa("on run argv", "display notification (item 1 of argv) with title (item 2 of argv)",
                        "end run", args=[toasts[-1]["text"], toasts[-1].get("title", "Tiger Mom")])
            if msgs:
                (self.side.add if self.side else self.dismissed)(msgs)

        def dismissed(self, msgs):
            """✕ on the side tab: her latest line rides in the menu bar for a few minutes."""
            self.flash_text, self.flash_until = msgs[-1]["text"], time.time() + 180
            self.sig = None
            self.refresh()

        def refresh(self, _=None):
            cfg = load_config()
            if self.side and cfg["setup_done"]:
                self.side.render()
            if not cfg["setup_done"]:
                if self.sig != "setup":
                    self.sig, self.title = "setup", "🐯 set me up"
                    self.menu.clear()
                    self.menu.update([rumps.MenuItem("Finish setting up…", callback=lambda _: subprocess.run(["open", setup_url()])),
                                      rumps.MenuItem("⏻ Quit completely…", callback=self.quit_fully)])
                return
            evs, current, upcoming = CAL.snapshot()
            # Kept short on purpose: macOS hides a menu bar item that doesn't fit beside the notch.
            # Event names, streak and her lines live in the menu and the side tab instead.
            if current:
                title = f"🐯 till {hm(current[0]['end'])}"
            elif upcoming:
                title = f"🐯 next {hm(upcoming[0]['start'])}"
            else:
                title = "🐯"
            st = load_state()
            if st.get("treat_until", 0) > time.time():
                title += f" · fun {int((st['treat_until'] - time.time()) // 60) + 1}m"
            elif st.get("break_until", 0) > time.time():
                title += " · break"
            ul = [u for u in st.get("unlocks", {}).values() if u > time.time()]
            if ul:
                title += f" · 🎮{int((max(ul) - time.time()) // 60) + 1}m"
            if combo()[1] >= 2:
                title += f" ×{combo()[1]}"
            if self.flash_until > time.time():
                title = "🐯 💬"
            self.title = title

            agenda = CAL.agenda()
            wasted = sum(waste_summary(today()).values())
            tries = sum(st.get("attempts", {}).get(today(), {}).values())
            xp = st.get("xp", 0)
            lvl, rname, nxt = rank(xp)
            fmin, goal = int(focus_today() // 60), cfg["daily_focus_goal_minutes"]
            fun = int(st.get("fun_bank", 0))
            paper = st.get("paper")
            orders = st.get("orders", {}).get(today(), [])
            recent = inbox_tail(5)
            sig = (json.dumps(paper), int((time.time() - paper["since"]) // 60) if paper else 0,
                   tuple(agenda), int(wasted // 60), tries, break_left(cfg), CAL.error, xp, fmin, fun,
                   streak(), json.dumps(orders), recent[-1]["t"] if recent else 0, combo()[1],
                   json.dumps(quest_list(cfg)), json.dumps(earned()), json.dumps(st.get("unlocks", {})),
                   json.dumps(unrated()), lvl, gates_text(st))
            if sig == self.sig:
                return
            self.sig = sig
            filled = min(10, fmin * 10 // max(goal, 1))
            items = [
                rumps.MenuItem("⏻ Quit completely…", callback=self.quit_fully),
                rumps.MenuItem("Settings…", callback=lambda _: subprocess.run(["open", setup_url()])),
                None,
                rumps.MenuItem("Open side panel", callback=lambda _: self.side and self.side.open()),
                rumps.MenuItem("Add a task…", callback=self.add_task_prompt),
                None,
                rumps.MenuItem(f"Lv {lvl} · {rname} · {xp:,} XP"),
                *[rumps.MenuItem(f"    {'✓' if ok else '☐'} Lv {lvl + 1}: " + (f"{int(have):,}/{int(need):,} XP"
                                 if name == "XP" else f"{gate_num(have)}/{gate_num(need)} {name}")) for name, have, need, ok in next_gates(st)],
                rumps.MenuItem(f"Focus today {'▰' * filled}{'▱' * (10 - filled)} {fmin}/{goal} min"
                               + (f" ✓ +{fmin - goal} overtime" if fmin > goal else "")),
                rumps.MenuItem(f"Streak 🔥 {streak()} day{'s' if streak() != 1 else ''}"),
                rumps.MenuItem(f"Combo ⚡x{combo()[1]} · {int(combo()[0])} min unbroken"),
                *[rumps.MenuItem(f"{ {'done': '☑', 'missed': '✕', 'open': '☐'}[q['status']] } Quest: {q['text']} "
                                 f"→ {q['reward'] or ''} (+{q['xp']} XP)")
                  for q in quest_list(cfg)],
                self.rewards_menu(),
                rumps.MenuItem(f"Spend 10 fun minutes ({fun} banked)", callback=self.spend),
                (rumps.MenuItem(f"📝 Back from paper: count {int((time.time() - paper['since']) // 60)} min "
                                f"of {paper['what']}", callback=self.paper_done) if paper else
                 rumps.MenuItem("📝 Working on paper (exam, problem set)…", callback=self.paper_go)),
                None,
            ]
            for i, o in enumerate(orders):
                items.append(rumps.MenuItem(("☑ " if o["done"] else "☐ ") + short(o["text"], 60),
                                            callback=(None if o["done"] else (lambda _, i=i: self.order(i)))))
            if orders:
                items.append(None)
            now = dt.datetime.now().astimezone()
            for ev, line in zip(evs, agenda):
                mark = "▶ " if (not ev["all_day"] and ev["start"] <= now < ev["end"]) else \
                       ("✓ " if not ev["all_day"] and ev["end"] <= now else "    ")
                items.append(rumps.MenuItem(mark + line))
            if not agenda:
                items.append(rumps.MenuItem("Nothing scheduled today" if cfg.get("calendar_ics_url")
                                            else "No calendar connected (Settings…)"))
            items += [
                None,
                rumps.MenuItem("Open Google Calendar", callback=lambda _: open_urls([cfg["calendar_web_url"]])),
                rumps.MenuItem("Open today's report", callback=self.open_report),
                None,
                rumps.MenuItem(f"Wasted today: {fmt_mins(wasted)} · blocked {tries}x"),
                rumps.MenuItem(f"Take a 10-minute break ({break_left(cfg)} min left)", callback=self.brk),
            ]
            if recent:
                said = rumps.MenuItem("Tiger Mom said…")
                for m in reversed(recent):
                    said.add(rumps.MenuItem(f"{dt.datetime.fromtimestamp(m['t']):%-I:%M %p} · {short(m['text'], 90)}"))
                items += [None, said]
            self.menu.clear()
            self.menu.update(items)

        def open_report(self, _):
            p = REPORTS / f"{today()}.html"
            open_urls([p.as_uri()]) if p.exists() else notify("No report yet today.")

        def spend(self, _):
            fun = int(load_state().get("fun_bank", 0))
            if rumps.alert("Spend 10 fun minutes?", f"Everything unblocks for 10 minutes. You have {fun} banked.",
                           ok="Spend 10", cancel="Cancel") == 1:
                self.do_spend()

        def do_spend(self):
            notify(treat(load_config(), 10), sound="Glass")
            self.sig = None
            self.refresh()

        def order(self, i):
            complete_order(load_config(), i)
            self.sig = None
            self.refresh()

        def task(self, op, i, text):
            edit_tasks(op, i, text)
            self.sig = None
            self.refresh()

        def add_task_prompt(self, _):
            if self.side:
                self.side.open(add=True)
                return
            w = rumps.Window("What do you need to get done today?", "Add a task", ok="Add", cancel="Cancel",
                             dimensions=(320, 24))
            r = w.run()
            if r.clicked and r.text.strip():
                self.task("add", -1, r.text)

        def rewards_menu(self):
            es = earned()
            m = rumps.MenuItem(f"🎁 Rewards ({len(es)})")
            for i, x in enumerate(es):
                m.add(rumps.MenuItem(f"Taking it: {short(x['text'], 50)} ({reward_when(x)})",
                                     callback=lambda _, i=i: self.use_pass(i)))
            for i, x in enumerate(taken()):
                m.add(rumps.MenuItem(f"Undo: {short(x['text'], 50)} (put it back)",
                                     callback=lambda _, i=i: self.use_pass(-i - 1)))
            if not es:
                m.add(rumps.MenuItem("None yet. Quests pay them."))
            for x in unrated()[-3:]:
                m.add(None)
                sub = rumps.MenuItem(f"Rate 1-10: {short(x['text'], 50)}")
                for n in range(10, 0, -1):
                    sub.add(rumps.MenuItem(f"{n}" + (" · more of this" if n == 10 else " · never again" if n == 1 else ""),
                                           callback=lambda _, r=x["id"], n=n: self.rate(r, n)))
                m.add(sub)
            return m

        def rate(self, rid, score):
            notify(rate_reward(load_config(), rid, score), "🎁 Rewards", sound="Pop")
            self.sig = None
            self.refresh()

        def paper_go(self, _):
            w = rumps.Window("What are you working on away from the Mac? It counts as focus until you stop it "
                             "from this menu.", "📝 Working on paper", default_text="",
                             ok="Start", cancel="Cancel", dimensions=(320, 24))
            r = w.run()
            if r.clicked:
                notify(paper_start(r.text.strip() or "On paper"), "📝 On paper", sound="Pop")
                self.sig = None
                self.refresh()

        def paper_done(self, _):
            notify(paper_stop(load_config()), "📝 On paper", sound="Glass")
            self.sig = None
            self.refresh()

        def use_pass(self, i):  # i < 0: undo the (-i)th reward you took
            notify(unclaim(-i - 1) if i < 0 else claim(load_config(), i), "🎁 Reward", sound="Pop" if i < 0 else "Glass")
            self.sig = None
            self.refresh()

        def quit_fully(self, _):
            if rumps.alert("Quit Tiger Mom completely?",
                           "Stops her background process, not just the banners. She stays off until you open "
                           "\"Open Tiger Mom\" (Spotlight), run tiger-mom start, or log in again.\n\n"
                           "Do this before a proctored exam or if you're sharing your screen.", ok="Quit", cancel="Cancel") == 1:
                quit_completely()

        def brk(self, _):
            notify(take_break(load_config(), 10))
            self.sig = None
            self.refresh()

    app = TigerBar()
    NSApplication.sharedApplication().setActivationPolicy_(1)  # menu bar only, no Dock icon
    app.refresh()
    app.run()


def run_daemon():
    HOME.mkdir(parents=True, exist_ok=True)
    os.chmod(HOME, 0o700)  # what you do all day is nobody else's business
    LOG = HOME / "tigermom.log"
    if LOG.exists() and LOG.stat().st_size > 2_000_000:  # launchd keeps it open, so shorten it in place
        tail = LOG.read_bytes()[-200_000:]
        with open(LOG, "r+b") as f:
            f.write(tail)
            f.truncate()
    log("tiger mom is watching")
    threading.Thread(target=calendar_loop, daemon=True).start()
    threading.Thread(target=watch_loop, daemon=True).start()
    threading.Thread(target=bridge_loop, daemon=True).start()
    threading.Thread(target=reward_loop, daemon=True).start()
    try:
        run_menubar()
    except ImportError as ex:
        log("menu bar unavailable:", repr(ex))
        while True:
            time.sleep(3600)


# ---------------------------------------------------------------- CLI

def main():
    p = argparse.ArgumentParser(prog="tiger-mom", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    p.add_argument("--version", action="version", version=VERSION)
    sub.add_parser("run")
    sub.add_parser("setup")
    sub.add_parser("morning")
    sub.add_parser("roast")
    b = sub.add_parser("break")
    b.add_argument("minutes", type=int)
    sub.add_parser("status")
    pp = sub.add_parser("paper", help="count work away from the Mac: paper start [what] / paper stop / paper MIN [what]")
    pp.add_argument("op")
    pp.add_argument("what", nargs="*")
    sub.add_parser("check")
    t = sub.add_parser("treat")
    t.add_argument("minutes", type=int)
    rp = sub.add_parser("report")
    rp.add_argument("--for", dest="for_day", default="today", help="today (default) or tomorrow: preview "
                    "tomorrow's briefing, built from today's data")
    rw = sub.add_parser("rewards")
    rw.add_argument("--new", action="store_true", help="have the AI write a fresh batch now")
    rt = sub.add_parser("rate")
    rt.add_argument("score", type=int, choices=range(1, 11), metavar="1-10")
    cl_ = sub.add_parser("claim")
    cl_.add_argument("n", type=int)
    sub.add_parser("wake")
    sub.add_parser("quit")
    sub.add_parser("start")
    o = sub.add_parser("done")
    o.add_argument("n", type=int)
    tk = sub.add_parser("task")
    tk.add_argument("op", choices=["add", "edit", "rm"])
    tk.add_argument("rest", nargs="*")
    c = sub.add_parser("calendar")
    c.add_argument("url", nargs="?")
    a = p.parse_args()
    cfg = load_config()

    if a.cmd == "run":
        run_daemon()
    elif a.cmd == "setup":
        print(open_setup())
    elif a.cmd == "morning":
        morning(cfg)
    elif a.cmd == "roast":
        resume = Path(cfg["resume_path"]).expanduser() if cfg["resume_path"] else None
        resume_txt = file_text(resume) if resume and resume.exists() else "(no resume on file)"
        line = ask_llm(cfg, "Roast me in two sentences, max 45 words. Build it on one specific thing quoted from my "
                       "resume, and if it's funnier, one fact about today. No emoji, no quotes around it.\n\n"
                       f"Facts about today:\n{mom_facts(cfg)}\n\n<my_resume>\n{resume_txt}\n</my_resume>",
                       timeout=180, temperature=1.0) or fresh(CANNED_ROASTS)
        print(line)
        notify(line)
        speak(line, cfg)
    elif a.cmd == "break":
        msg = take_break(cfg, a.minutes)
        print(msg)
        notify(msg)
    elif a.cmd == "paper":
        what = " ".join(a.what) or "On paper"
        print(paper_start(what) if a.op == "start" else paper_stop(cfg) if a.op == "stop"
              else offline_credit(cfg, int(a.op), what) if a.op.isdigit() else "Use: paper start [what] | stop | MIN [what]")
    elif a.cmd == "status":
        st = load_state()
        lvl, rname, nxt = rank(st.get("xp", 0))
        print(f"Lv {lvl} {rname} · {st.get('xp', 0):,} XP")
        if lvl < TIGER_LEVEL:
            print(f"  Lv {lvl + 1} needs: " + gates_text(st))
        fmin, goal = int(focus_today() // 60), cfg["daily_focus_goal_minutes"]
        print(f"Focus today: {fmin}/{goal} min" + (f" (+{fmin - goal} overtime)" if fmin > goal else "")
              + f" · streak {streak()} · "
              f"fun minutes banked {int(st.get('fun_bank', 0))}")
        for i, o in enumerate(st.get("orders", {}).get(today(), []), 1):
            print(f"  {i}. [{'x' if o['done'] else ' '}] {o['text']}")
        w = waste_summary(today())
        total = sum(w.values())
        print(f"Wasted today: {fmt_mins(total)}")
        for k, v in sorted(w.items(), key=lambda x: -x[1]):
            print(f"  {k:<20} {fmt_mins(v)}")
        tries = load_state().get("attempts", {}).get(today(), {})
        if tries:
            print(f"Blocked tries today: {sum(tries.values())}")
            for k, v in sorted(tries.items(), key=lambda x: -x[1]):
                print(f"  {k:<20} {v}")
        bu = load_state().get("break_until", 0)
        if bu > time.time():
            print(f"On a break for {int((bu - time.time()) // 60)} more min.")
        print(f"Break minutes left today: {break_left(cfg)}  (mode: {cfg['mode']})")
    elif a.cmd == "check":
        app = front_app()
        url, title = active_tab(app) if app in BROWSERS else ("", "")
        print("front app:   ", app)
        print("tab:         ", url, "|", title)
        print("verdict:     ", classify(app, url, title, cfg) or "fine", f"(mode: {cfg['mode']})")
        print("idle:        ", f"{idle_seconds():.0f}s")
        print("model:       ", ollama_status(cfg))
        r = Path(cfg["resume_path"]).expanduser() if cfg["resume_path"] else None
        print("resume:      ", r if r and r.exists() else "none")
        print("setup done:  ", cfg["setup_done"])
        print("last morning:", load_state().get("last_morning", "never"))
    elif a.cmd == "report":  # a preview: doesn't replace today's tasks
        ACT.flush()
        ref = today_date() + dt.timedelta(days=1 if a.for_day == "tomorrow" else 0)
        print("Writing the briefing (the local model can take a few minutes)...")
        path = render_report(build_report(cfg, ref), cfg, REPORTS / f"preview-{ref.isoformat()}.html")
        print(path)
        open_urls([path.as_uri()])
    elif a.cmd == "rate":  # the most recent reward you haven't rated
        u = unrated(24 * 7)
        print(rate_reward(cfg, u[-1]["id"], a.score) if u else "Nothing to rate.")
    elif a.cmd == "rewards":
        if a.new:
            print(f"The AI wrote {refill_rewards(cfg, 'asked for')} new rewards. They stay a surprise.")
        prefs = reward_prefs()
        avg = sum(x["score"] for x in prefs["scores"]) / len(prefs["scores"]) if prefs["scores"] else 0
        print(f"Rated: {len(prefs['scores'])} rewards, average {avg:.1f}/10. What she's learned: "
              f"{prefs['profile'] or 'nothing yet, rate a few'}")
        print(f"In stock from the AI: {len(load_state().get('reward_pool', []))}")
        for i, x in enumerate(earned(), 1):
            print(f"  {i}. {x['text']} ({reward_when(x)})")
        print("Taking one: tiger-mom claim N" if earned() else "No rewards waiting. Quests pay them.")
        print("What the next quest pays is a surprise.")
    elif a.cmd == "claim":
        print(claim(cfg, a.n - 1))
    elif a.cmd == "wake":  # what you'll see in the morning: newest briefing, full screen
        latest = max(REPORTS.glob("*.html"), key=lambda q: q.stat().st_mtime, default=None)
        if not latest:
            print("No briefing yet. Try: tiger-mom report")
        else:
            to_inbox({"takeover": str(latest)})
            print(f"Showing {latest.name} full screen. Esc or Start my day closes it.")
    elif a.cmd == "quit":
        print(quit_completely())
    elif a.cmd == "start":
        print(start_daemon())
    elif a.cmd == "treat":
        msg = treat(cfg, a.minutes)
        print(msg)
        notify(msg, sound="Glass")
    elif a.cmd == "done":
        print(complete_order(cfg, a.n - 1))
    elif a.cmd == "task":
        if a.op == "add":
            print(edit_tasks("add", text=" ".join(a.rest)))
        elif a.rest and a.rest[0].isdigit():
            print(edit_tasks("edit" if a.op == "edit" else "remove", int(a.rest[0]) - 1, " ".join(a.rest[1:])))
        else:
            print("Usage: tiger-mom task add TEXT | task edit N TEXT | task rm N")
    elif a.cmd == "calendar":
        if a.url:
            write_config({"calendar_ics_url": a.url.strip()})
            cfg = load_config()
            print("Saved. Checking it...")
        CAL.refresh(cfg, force=True)
        if CAL.error:
            print(CAL.error)
        print("Today:")
        for line in CAL.agenda() or ["(nothing scheduled)"]:
            print("  " + line)
        print(CAL.summary())


if __name__ == "__main__":
    main()
