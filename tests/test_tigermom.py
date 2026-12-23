"""Run with:  ~/.tiger-mom/venv/bin/python -m unittest discover tests   (uses a throwaway folder, no AI needed)"""
import base64
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["TIGERMOM_HOME"] = tempfile.mkdtemp(prefix="tigermom-test-")
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import tigermom as t  # noqa: E402

shutil.copy(ROOT / "setup.html", t.HOME)
shutil.copy(ROOT / "blocked.html", t.HOME)
CALENDAR = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\n%sEND:VCALENDAR\r\n"


def event(title, h0, h1):
    d = t.today_date().strftime("%Y%m%d")
    return (f"BEGIN:VEVENT\r\nUID:{title}\r\nDTSTAMP:{d}T000000\r\nDTSTART:{d}T{h0:02}0000\r\nDTEND:{d}T{h1:02}0000\r\n"
            f"SUMMARY:{title}\r\nEND:VEVENT\r\n")


class Base(unittest.TestCase):
    def setUp(self):
        for p in (t.CONFIG_PATH, t.STATE_PATH, t.ACTIVITY, t.INBOX, t.HOME / "deadlines.json", t.HOME / "calendar.ics"):
            p.unlink(missing_ok=True)
        t.write_config({"ai": False, "setup_done": True})
        t.ACT.buf.clear()
        with t.CAL.lock:
            t.CAL.events, t.CAL.error, t.CAL.day = [], "", t.today()

    def past_days(self, n, focus=90):
        hours = {"9": {"focus": focus * 60}, "15": {"waste": 1800}}
        days = [(t.today_date() - dt.timedelta(days=i)).isoformat() for i in range(1, n + 1)]
        t.ACTIVITY.write_text(json.dumps({d: {"h": hours, "focus": {"Notion": focus * 60}, "waste": {"example.com": 1800}} for d in days}))
        t.update_state(lambda s: s.update(
            focus={d: focus * 60 for d in days}, waste={d: {"example.com": 1800} for d in days},
            attempts={d: {"reddit.com": 4} for d in days},
            orders={days[0]: [{"text": "Email the landlord", "done": False}, {"text": "Run 5k", "done": True}]}))


class Setup(Base):
    def setUp(self):
        super().setUp()
        t.CONFIG_PATH.unlink()
        self.server = t.make_bridge(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.token = t.TOKEN_PATH.read_text()

    def call(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}", headers=headers,
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            return code, json.loads(raw or b"{}")
        except ValueError:
            return code, raw.decode()

    def save(self, **body):
        return self.call("/setup/save", body, **{"X-Setup-Token": self.token})

    def test_strangers_are_kept_out(self):
        for path, body, headers in (("/setup", None, {}), ("/setup?k=wrong", None, {}), ("/setup/state", None, {}),
                                    ("/setup/save", {"name": "x"}, {}), ("/setup/save", {}, {"X-Setup-Token": "no"}),
                                    ("/setup/pull", {"model": "x"}, {"Origin": "https://evil.example"}),
                                    ("/setup/browser", {}, {"Origin": "chrome-extension://abc"}),
                                    ("/setup?k=" + self.token, None, {"Host": "evil.example"})):
            self.assertEqual(self.call(path, body, **headers)[0], 403, (path, headers))
        self.assertFalse(t.CONFIG_PATH.exists())
        self.assertEqual(self.call("/setup?k=" + self.token)[0], 200)
        self.assertEqual(t.TOKEN_PATH.stat().st_mode & 0o777, 0o600)

    def test_first_save(self):
        self.assertFalse(t.load_config()["setup_done"])
        code, got = self.save(name="  Sam ", goals="Write a book", daily_focus_goal_minutes=9999, mode="block", ai=False,
                              blocked_sites=["https://www.Twitch.tv/directory", "reddit.com", "reddit.com", ""],
                              blocked_apps=["Steam", " "], morning_briefing=True,
                              resume={"name": "me.txt", "data": base64.b64encode(b"Baker, 2019").decode()})
        self.assertEqual((code, got), (200, {"ok": True}))
        c = t.load_config()
        self.assertEqual((c["name"], c["blocked_sites"], c["blocked_apps"], c["daily_focus_goal_minutes"], c["setup_done"]),
                         ("Sam", ["twitch.tv", "reddit.com"], ["Steam"], 720, True))
        self.assertEqual(Path(c["resume_path"]).read_text(), "Baker, 2019")
        self.assertEqual(t.CONFIG_PATH.stat().st_mode & 0o777, 0o600)
        self.assertEqual(t.load_state()["last_morning"], t.today())
        self.save(resume_remove=True)
        self.assertEqual((t.load_config()["resume_path"], list(t.HOME.glob("resume.*"))), ("", []))

    def test_bad_input_changes_nothing(self):
        for bad in ({"blocked_sites": ["not a site"]}, {"mode": "scream"}, {"calendar_ics_url": "file:///etc/passwd"},
                    {"name": 4}, {"daily_focus_goal_minutes": True}, {"resume": {"name": "x.exe", "data": "aGk="}},
                    {"resume": "zzz"}):
            code, got = self.save(**bad)
            self.assertEqual(code, 400, bad)
            self.assertTrue(got["error"])
        self.assertFalse(t.load_config()["setup_done"])

    def test_removing_the_calendar_removes_its_events(self):
        t.write_config({"calendar_ics_url": "https://example.com/a.ics"})
        (t.HOME / "calendar.ics").write_text("old")
        self.save(calendar_ics_url="")
        self.assertFalse((t.HOME / "calendar.ics").exists())

    def test_unknown_settings_are_ignored(self):
        self.save(name="A", ollama_url="http://evil.example", bridge_port=1)
        self.assertEqual(t.load_config()["ollama_url"], t.DEFAULTS["ollama_url"])


class Watching(Base):
    def test_classify(self):
        c = t.load_config()
        c["blocked_apps"] = ["Steam"]
        for app, url, title, want in (
                ("Steam", "", "", "Steam"), ("Safari", "https://www.youtube.com/watch?v=1", "Cat", "youtube.com"),
                ("Safari", "https://www.youtube.com/watch?v=1", "Lecture 4: Trees", None),
                ("Safari", "https://notyoutube.com/", "", None), ("Safari", "https://music.youtube.com/", "", None),
                ("Safari", "https://www.instagram.com/reels/abc/", "", "Instagram Reels"),
                ("Safari", "https://www.instagram.com/direct/inbox/", "", None)):
            self.assertEqual(t.classify(app, url, title, c), want, (app, url, title))
        c["block_reels"] = False
        self.assertIsNone(t.classify("Safari", "https://www.instagram.com/reels/abc/", "", c))

    def tick(self, mode, seconds, step=3):
        cfg = {**t.load_config(), "mode": mode}
        did, w = [], t.Watcher()
        real = {k: getattr(t, k) for k in ("front_app", "active_tab", "idle_seconds", "redirect_tab", "close_tab", "notify", "time")}
        clock = [time.time()]

        class Clock:
            strftime, sleep = staticmethod(time.strftime), staticmethod(lambda s: None)
            time = staticmethod(lambda: clock[0])
        t.front_app, t.idle_seconds, t.time = (lambda: "Safari"), (lambda: 0), Clock
        t.active_tab = lambda app: ("https://reddit.com/r/all", "all")
        t.redirect_tab = lambda app, url: did.append("redirect")
        t.close_tab = lambda app: did.append("close")
        t.notify = lambda *a, **k: did.append("say")
        try:
            for _ in range(0, seconds, step):
                clock[0] += step
                w.tick(cfg, step)
            for th in threading.enumerate():
                if th is not threading.current_thread() and "serve" not in th.name and "(go)" in th.name:
                    th.join(5)
        finally:
            for k, v in real.items():
                setattr(t, k, v)
        return did

    def test_warn_mode_never_closes_anything(self):
        self.assertEqual(self.tick("nag", 90), [])
        did = self.tick("nag", 15 * 60)
        self.assertIn("say", did)
        self.assertFalse({"close", "redirect"} & set(did))

    def test_block_mode_blocks(self):
        self.assertIn("redirect", self.tick("block", 12))


class Briefing(Base):
    def test_no_data_no_ai(self):
        c = t.load_config()
        r = t.build_report(c)
        self.assertEqual((r["_source"], len(r["todays_orders"])), ("offline", 3))
        for page in (t.render_report(r, c), t.render_report(t.quick_report(c), c)):
            text = page.read_text().lower()
            for word in ("none</", "{e(", "resume, weak"):
                self.assertNotIn(word, text)

    def test_with_data(self):
        self.past_days(9)
        r = t.build_report(t.load_config())
        self.assertIn("90 focused minutes against a goal of 120", r["yesterday_review"])
        self.assertEqual(r["todays_orders"][0], "Finish: Email the landlord")
        self.assertIn("focus / 30d", t.render_report(r, t.load_config()).read_text())

    def test_model_mess_is_cleaned_up(self):
        self.past_days(2)
        real = t.ask_llm
        t.ask_llm = lambda cfg, prompt, schema=None, **k: json.dumps(
            {"orders": ["1. Call the bank before 6 AM.", "x", "Call the bank before 6 AM."]} if "orders" in schema["properties"]
            else {"headline": '"Hello."', "verdict": "w " * 400, "closing": None})
        try:
            r = t.build_report({**t.load_config(), "ai": True})
        finally:
            t.ask_llm = real
        self.assertEqual(r["headline"], "Hello.")
        self.assertLessEqual(len(r["verdict"]), 321)
        self.assertTrue(r["closing"])
        self.assertEqual(r["todays_orders"][0], "Call the bank before 12 PM.")
        self.assertEqual(len(set(r["todays_orders"])), 3)

    def test_made_up_numbers_are_dropped(self):
        facts = "40 minutes wasted, 6 blocked tries, 1,200 XP."
        self.assertEqual(t.honest("Four tries. Forty is 40. Do better, Dr. Lin is waiting.", facts), "Forty is 40. Do better, Dr. Lin is waiting.")
        self.assertEqual(t.honest("Six tries and 1,200 XP.", facts), "Six tries and 1,200 XP.")
        self.assertEqual(t.honest("Eighty minutes gone.", facts), "")
        self.assertEqual(t.honest("The report is still just a rumor.", facts), "")
        self.assertEqual(t.tidy("5 minutes gone.", 99), "5 minutes gone.")
        self.assertEqual(t.tidy("2. Call home", 99), "Call home")
        self.assertEqual(t.honest("It isn't due until February. You may sit.", "due in May"), "You may sit.")
        self.assertEqual(t.honest(None, facts), "")

    def test_deadlines(self):
        ref = t.today_date()
        day = lambda n: (ref + dt.timedelta(days=n)).isoformat()  # noqa: E731
        (t.HOME / "deadlines.json").write_text(json.dumps({"items": [
            {"name": "Thesis", "due": day(40), "every_day": True, "step": "write 300 words"},
            {"name": "Talk", "due": day(20), "step": "one slide"}, {"name": "Old", "due": day(-3)}]}))
        got = " ".join(t.build_report(t.load_config())["todays_orders"])
        self.assertIn("Thesis (40 days left): write 300 words", got)
        self.assertIn("Talk", got)
        self.assertNotIn("Old", got)


class Game(Base):
    def test_there_are_always_quests(self):
        self.past_days(7)
        for with_calendar in (False, True):
            if with_calendar:
                (t.HOME / "calendar.ics").write_text(CALENDAR % (event("Math homework", 9, 12) + event("Essay", 13, 23)
                                                                 + event("Dinner", 18, 19)))
                self.assertEqual(len(t.calendar_blocks(t.load_config())), 2)
            for i in range(20):
                t.update_state(lambda s: s.pop("quests", None))
                real, t.random = t.random, type("R", (), {"Random": lambda self=None, seed=None, i=i: __import__("random").Random(i),
                                                          "choice": staticmethod(__import__("random").choice)})
                try:
                    q = t.quests_today(t.load_config())
                finally:
                    t.random = real
                self.assertGreaterEqual(len(q["list"]), 2)
                self.assertTrue(all(t.quest_state(x, t.quest_facts(t.load_config())) for x in q["list"]))
        self.assertEqual(len(t.stats()["gates"]), 4)  # XP and three gates

    def test_every_level_can_be_reached(self):
        top = {"goal_days": 999, "streak": 999, "run": 999, "quests": 999, "clean": 999}
        real, t.progress = t.progress, lambda st=None: top
        try:
            self.assertEqual(t.earned_level(10 ** 6, {}), t.TIGER_LEVEL)
        finally:
            t.progress = real

    def test_no_reward_for_unblocking_what_was_never_blocked(self):
        c = {**t.load_config(), "blocked_sites": ["reddit.com"], "blocked_apps": []}
        got = json.dumps(t.reward_catalog(c, "small") + t.reward_catalog(c, "big"))
        self.assertNotIn("YouTube", got)
        self.assertNotIn("blocked apps", got)

    def test_calendar_becomes_tasks(self):
        (t.HOME / "calendar.ics").write_text(CALENDAR % (event("Essay", 13, 15) + event("Dinner", 18, 19)))
        t.sync_calendar_tasks(t.load_config())
        texts = [o["text"] for o in t.load_state()["orders"][t.today()]]
        self.assertEqual(len(texts), 1)
        self.assertIn("Essay", texts[0])


if __name__ == "__main__":
    unittest.main()
