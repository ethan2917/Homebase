"""Checks for app/training.py with made-up workouts. Run: python3 tests/test_training.py"""
import datetime as dt
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

os.environ["REPORT_DIR"] = tempfile.mkdtemp()
os.environ["TZ"] = "America/New_York"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import homebase as core  # noqa: E402
sys.modules["homebase"] = core
core.wire_modules()
import coach  # noqa: E402
import hub  # noqa: E402
import training  # noqa: E402
import trends  # noqa: E402

TZ = ZoneInfo("America/New_York")
TODAY = dt.datetime.now(TZ).date()
PROGRAM = {"Day One": ["Bench Press", "Lateral Raise"], "Day Two": ["Leg Press", "Leg Curl", "Calf Raise"]}
MUSCLES = {"Bench Press": {"Chest": 3, "Triceps": 1.5}, "Lateral Raise": {"Side Delts": 3}, "Leg Press": {"Quads": 3, "Glutes": 1.5},
           "Leg Curl": {"Hamstrings": 3}, "Calf Raise": {"Calves": 3}}


def workbook(days, unit="lb", goal=True):
    """A MacroFactor-shaped summary export. days: {date: {exercise: (top, best reps, best set volume, sets)}}"""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    at = lambda d: dt.datetime.combine(d, dt.time())  # noqa: E731
    exs = list(dict.fromkeys(e for v in days.values() for e in v))

    def sheet(title, u, heads, cell):
        ws = wb.create_sheet(title)
        ws.append(["Date"] + [f"{h} ({u})" for h in heads])
        for d in days:
            ws.append([at(d)] + [cell(days[d], h) for h in heads])
    sheet("Muscle Groups - Sets", "sets", ["Chest", "Triceps", "Side Delts", "Quads", "Glutes", "Hamstrings", "Calves"],
          lambda v, m: sum(MUSCLES[e].get(m, 0) for e in v) or None)
    get = lambda f: lambda v, e: f(v[e]) if e in v else None  # noqa: E731
    sheet("Exercises - 1-RM", unit, exs, get(lambda x: x[0] * (1 + x[1] / 30)))
    sheet("Exercises - Heaviest Weight", unit, exs, get(lambda x: x[0]))
    sheet("Exercises - Best Set Reps", "reps", exs, get(lambda x: x[1]))
    sheet("Exercises - Best Set Volume", unit, exs, get(lambda x: x[2]))
    sheet("Exercises - Total Reps", "reps", exs, get(lambda x: x[1] * x[3]))
    sheet("Exercises - Total Volume", unit, exs, get(lambda x: x[2] * x[3]))
    sheet("Exercises - Total Sets", "sets", exs, get(lambda x: x[3]))
    a, b = wb.create_sheet("Scale Weight"), wb.create_sheet("Weight Trend")
    a.append(["Date", f"Weight ({unit})", "Fat Percent"])
    b.append(["Date", f"Trend Weight ({unit})"])
    for i in range(60, -1, -1):  # a steady 1 a week down to 150
        a.append([at(TODAY - dt.timedelta(days=i)), 150 + i / 7, 20 if i % 2 else None])
        b.append([at(TODAY - dt.timedelta(days=i)), 150 + i / 7])
    ws = wb.create_sheet("Weight Goals")
    ws.append(["Goal", "Status", "Start Date", "End Date", f"Goal Weight ({unit})", f"Starting Trend Weight ({unit})"])
    ws.append(["Lose", "Completed", "1/2/2020", "3/2/2020", 155.0, 165.0])
    if goal:
        ws.append(["Lose", "In Progress", "11/5/2026", None, 146.0, 158.0])
    ws = wb.create_sheet("Training Programs")
    for name, plan in (("Old plan", {"Push": ["Dip"], "Pull": ["Row"]}), ("Sample plan", PROGRAM)):
        ws.append([f"Program: {name}", "Cycles: 2"])
        ws.append(["Block 1"])
        for c in (1, 2):
            ws.append([f"Cycle {c}", "Exercise", "Skipped", "Notes", "Set 1 Type", "Set 1 Rep Range"])
            for w, es in plan.items():
                for i, e in enumerate(es):
                    ws.append([None if i else w, e, "No", None, "Standard Set", "4 - 6"])
            ws.append(["Rest"])
        ws.append([])
    f = io.BytesIO()
    wb.save(f)
    return f.getvalue()


def sample():
    ago = lambda n: TODAY - dt.timedelta(days=n)  # noqa: E731
    return {ago(23): {"Bench Press": (100, 5, 500, 3), "Leg Press": (200, 8, 1600, 3)}, ago(16): {"Bench Press": (105, 5, 525, 3)},
            ago(9): {"Leg Press": (210, 8, 1680, 3), "Leg Curl": (80, 10, 800, 3)},
            ago(0): {"Bench Press": (110, 5, 550, 3), "Lateral Raise": (20, 15, 240, 3)}}  # raises: 15 reps weren't at 20


class Training(unittest.TestCase):
    def setUp(self):
        for n in ("training.json", "logs.json", "weight.json"):
            try:
                os.remove(os.path.join(os.environ["REPORT_DIR"], n))
            except OSError:
                pass
        trends._cache.clear()
        self.acts, self.sent = {}, []
        self.was = core.notify, trends._activity_rows
        core.notify = lambda *a, **k: self.sent.append((a, k))
        trends._activity_rows = lambda a, b: self.acts

    def tearDown(self):
        core.notify, trends._activity_rows = self.was

    def test_macrofactor(self):
        r = training.import_file(workbook(sample()))
        self.assertEqual((r["workouts"], r["new"], r["source"]), (4, 4, "MacroFactor"))
        v = training.view()
        sets = {g["name"]: g["sets"] for g in v["week"]["groups"]}
        self.assertTrue(v["week"]["current"])
        self.assertEqual(sets["Chest"], 3)
        self.assertEqual(sets["Triceps"], 1.5)
        s = v["session"]
        self.assertEqual((s["label"], s["when"], s["sets"]), ("Day One", "Today", 6))
        bench, raises = s["exercises"]
        self.assertTrue(bench["pr"])
        self.assertEqual(bench["detail"], "3 sets · 110 lb × 5")
        self.assertEqual(raises["detail"], "3 sets · 20 lb")  # no made-up 20 x 15
        self.assertEqual([p["name"] for p in v["prs"]], ["Bench Press"])
        self.assertEqual([x["name"] for x in v["lifts"]], ["Bench Press"])  # three sessions or more
        self.assertEqual(v["adherence"]["program"], "Sample plan")
        self.assertEqual(v["adherence"]["workouts"][0], {"name": "Day One", "done": 2, "total": 2})
        self.assertEqual({x["name"]: x["days"] for x in v["due"]}, {"Quads": 9, "Hamstrings": 9, "Glutes": 9})

    def test_body(self):
        training.import_file(workbook(sample()))
        b = training.view()["body"]
        self.assertEqual((b["now"], b["per_week"], b["fat"], b["lean"]), (150, -1, 20, 120))
        self.assertEqual(b["goal"]["date"], (TODAY + dt.timedelta(days=28)).isoformat())
        training.import_file(workbook(sample(), goal=False))  # goal ended in the app
        self.assertNotIn("goal", training.view()["body"])

    def test_old_export_falls_back(self):
        training.import_file(workbook({d - dt.timedelta(days=21): v for d, v in sample().items()}))
        v = training.view()
        self.assertFalse(v["week"]["current"])
        self.assertTrue(v["week"]["label"].startswith("Week of"))
        self.assertIn("21 days ago", v["due_text"])

    def test_merge(self):
        days = sample()
        training.import_file(workbook(days))
        first = min(days)
        training.import_file(workbook({first: {"Bench Press": (90, 5, 450, 2)}}))
        d = training.load()
        self.assertEqual(len(d["days"]), 4)
        self.assertEqual(list(d["days"][first.isoformat()]["ex"]), ["Bench Press"])  # the newer file wins that day
        # a file without muscles doesn't replace the app's own muscle counts, and its kg become lb
        raw = f"Date,Exercise,Weight (kg),Reps\n{TODAY},Bench Press,50,5\n".encode()
        training.import_file(raw, "strongsplit.csv")
        day = training.load()["days"][TODAY.isoformat()]
        self.assertEqual(day["muscles"]["Side Delts"], 3)
        self.assertAlmostEqual(day["ex"]["Bench Press"]["top"], 110.23, 1)

    def test_csv_and_json(self):
        raw = ("Workout Date;Exercise Name;Set;Weight (lb);Reps;Set Type\n"
               f"{TODAY:%m/%d/%Y} 7:10 AM;Incline Bench Press;1;45;10;Warmup\n{TODAY:%m/%d/%Y} 7:10 AM;Incline Bench Press;2;135;8;Normal\n"
               f"{TODAY:%m/%d/%Y} 7:10 AM;Incline Bench Press;3;145;5;Normal\n").encode()
        self.assertEqual(training.import_file(raw, "My Strongsplit export.csv")["source"], "Strongsplit")
        v = training.view()
        self.assertEqual(v["session"]["exercises"][0]["detail"], "2 sets · 145 lb × 5")
        self.assertTrue(v["week"]["estimated"])
        self.assertEqual(next(g["sets"] for g in v["week"]["groups"] if g["name"] == "Chest"), 2)
        data = {"workouts": [{"name": "Push", "startedAt": f"{TODAY}T12:00:00Z", "exercises": [
            {"name": "Overhead Press", "sets": [{"weight": 95, "reps": 5}, {"weight": 95, "reps": 4}]},
            {"exercise": {"name": "Cable Row", "id": 4}, "sets": [{"weight": 120, "reps": 10}]}]}]}
        m = training.parse_json(json.dumps(data).encode())
        self.assertEqual({k: e["sets"] for k, e in m["days"][TODAY.isoformat()]["ex"].items()}, {"Overhead Press": 2, "Cable Row": 1})

    def test_bad_files(self):
        for raw, words in ((b"", "No file"), (b"a,b\n1,2\n", "columns are: a, b"), (b"PK\x03\x04junk", "damaged"), (b"{oops", "damaged"),
                           (b"\x89PNG\x00\x00", ".xlsx")):
            with self.assertRaises(ValueError) as e:
                training.import_file(raw)
            self.assertIn(words, str(e.exception))
        self.assertIsNone(training.load())

    def test_garmin_and_reminder(self):
        now = int(dt.datetime.now().timestamp())
        self.acts = {str(now - 3600): dict(name="Strength", type="strength_training", seconds=1800, hr=121, calories=250, load=40)}
        training.reminder_check()
        self.assertEqual(self.sent, [])  # nothing imported yet: not someone who uses this
        training.import_file(workbook(sample()))
        self.assertEqual((training.view()["session"]["garmin"]["minutes"], training.view()["session"]["garmin"]["hr"]), (30, 121))
        training.reminder_check()
        self.assertEqual(self.sent, [])  # the export came after the workout
        d = {**training.load(), "imported_at": now - 7200}
        with open(training._path(), "w") as f:
            json.dump(d, f)
        training._mem["mtime"] = None
        training.reminder_check()
        training.reminder_check()
        self.assertEqual(len(self.sent), 1)  # once per workout
        self.assertEqual(self.sent[0][1]["kind"], "workouts")

    def test_http(self):
        srv = core.ThreadingHTTPServer(("127.0.0.1", 0), core.QuietHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}"
        raw = workbook(sample())
        form = b"--xx\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.xlsx\"\r\nContent-Type: application/octet-stream\r\n\r\n" + raw + b"\r\n--xx--\r\n"
        for body, ctype in ((raw, "application/octet-stream"), (form, "multipart/form-data; boundary=xx")):
            with urllib.request.urlopen(urllib.request.Request(url + "/api/training/import", body, {"Content-Type": ctype})) as r:
                self.assertEqual(json.load(r)["workouts"], 4)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url + "/api/training/import", b"x,y\n1,2"))
        self.assertEqual(e.exception.code, 400)
        self.assertIn("columns are", json.load(e.exception)["toast"])
        for p in ("/api/training", "/training.js", "/body.json", "/shortcut/training"):
            with urllib.request.urlopen(url + p) as r:
                self.assertEqual(r.status, 200)
        srv.shutdown(); srv.server_close()


def coached(n, top=lambda i: 100 + i, last=0, **more):
    """Saved data with two lifts every third day, oldest first. top(i) is the weight in session i."""
    days = {}
    for i in range(n):
        k = (TODAY - dt.timedelta(days=last + 3 * (n - 1 - i))).isoformat()
        name, other = ("Bench Press", "Lateral Raise") if i % 2 == 0 else ("Leg Press", "Leg Curl")
        days[k] = {"muscles": {"Chest": 3} if i % 2 == 0 else {"Quads": 3}, "ex": {
            x: {"sets": 3, "top": top(i), "best_reps": 5, "top_reps": 5, "e1rm": training.e1rm(top(i), 5)} for x in (name, other)}}
    prog = [{"name": w, "exercises": [{"name": x, "reps": "4 - 6"} for x in xs]} for w, xs in PROGRAM.items()]
    return {"unit": "lb", "days": days, "weight": {}, "trend": {}, "food": {}, "burn": {}, "goal": None,
            "programs": [{"name": "Plan", "workouts": prog}], "imported_at": 1, "source": "MacroFactor", **more}


class Coach(unittest.TestCase):
    def setUp(self):
        self.was = core.daily_range, trends._activity_rows
        self.nights, self.acts = {}, {}
        core.daily_range = lambda m, a, b: {k: v for k, v in self.nights.get(m, {}).items() if a <= k <= b}
        trends._activity_rows = lambda a, b: {k: v for k, v in self.acts.items() if a <= dt.datetime.fromtimestamp(int(k), TZ).date() <= b}

    def tearDown(self):
        core.daily_range, trends._activity_rows = self.was

    def lifts(self, d):
        return training._lifts(d, TODAY)

    def test_next_workout(self):
        d = coached(5, last=2)
        n = coach.next_workout(d, d["programs"][0], TODAY)
        self.assertEqual((n["name"], n["done_today"], n["after"]["name"], n["missing"]), ("Day Two", False, "Day One", 0))
        self.assertEqual([(x["name"], x["beat"], x["reps"]) for x in n["exercises"]],
                         [("Leg Press", "103 lb × 5", "4–6"), ("Leg Curl", "103 lb × 5", "4–6"), ("Calf Raise", "", "4–6")])
        self.acts = {str(int(dt.datetime.combine(TODAY - dt.timedelta(days=1), dt.time(9), TZ).timestamp())): {"type": "strength_training", "seconds": 60}}
        self.assertEqual(coach.next_workout(d, d["programs"][0], TODAY)["missing"], 1)
        d = coached(6)  # ends on Day Two: wraps around
        self.assertEqual(coach.next_workout(d, d["programs"][0], TODAY)["name"], "Day One")
        self.assertIsNone(coach.next_workout(d, None, TODAY))

    def test_freshness(self):
        d = coached(1, last=8)
        d["days"][(TODAY - dt.timedelta(days=3)).isoformat()] = {"muscles": {"Quads": 2}, "ex": {}}
        d["days"][TODAY.isoformat()] = {"muscles": {"Biceps": 2, "Calves": .5}, "ex": {}}
        self.assertEqual(coach.freshness(d, TODAY), {"chest": "due", "quadriceps": "fresh", "biceps": "worked"})

    def test_deload(self):
        flat, up = coached(12, top=lambda i: 100), coached(12)
        ago = lambda n: TODAY - dt.timedelta(days=n)  # noqa: E731
        self.nights["hrv"] = {ago(i): 50 if i < 7 else 60 for i in range(35)}
        r = coach.deload(flat, self.lifts(flat), TODAY)
        self.assertTrue(r["show"])
        self.assertEqual(r["hrv_pct"], -17)
        self.assertFalse(coach.deload(up, self.lifts(up), TODAY)["show"])  # lifts still going up
        self.nights["hrv"] = {ago(i): 60 for i in range(35)}
        self.assertFalse(coach.deload(flat, self.lifts(flat), TODAY)["show"])  # HRV steady
        self.nights = {}
        self.assertFalse(coach.deload(flat, self.lifts(flat), TODAY)["show"])  # no HRV at all
        old = coached(12, top=lambda i: 100, last=20)
        self.assertIsNone(coach.deload(old, self.lifts(old), TODAY))

    def test_cut_and_per_pound(self):
        ago = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()  # noqa: E731
        trend = {ago(i): 200 - (70 - i) / 7 for i in range(70, -1, -1)}  # 1 a week, 190 now
        goal = {"weight": 180, "start": ago(70), "start_weight": 200, "rate": 1, "days": 100}
        d = coached(20, top=lambda i: 100, trend=trend, goal=goal)
        c = coach.cut(d, training._body(d, TODAY), trend, TODAY)
        self.assertEqual((c["planned"], c["diff"], c["state"]), (186, 4, "4.0 lb behind plan"))
        self.assertEqual((c["plan_date"], c["date"]), ((TODAY + dt.timedelta(days=30)).isoformat(), (TODAY + dt.timedelta(days=70)).isoformat()))
        goal.update(rate=None, days=None)  # saved before the planned pace was read
        self.assertIn("new MacroFactor export", coach.cut(d, training._body(d, TODAY), trend, TODAY)["text"])
        lifts = self.lifts(d)
        coach.add_per_weight(lifts, trend)
        r = coach.relative(d, lifts, trend)
        self.assertEqual(r["max_pct"], 0)
        self.assertGreater(r["pct"], 3)  # same weights, lighter body
        d["goal"] = {"weight": 210, "start": ago(70), "start_weight": 200}
        self.assertIsNone(coach.relative(d, lifts, trend))  # only while cutting

    def test_recovery(self):
        d = coached(1)
        days = [TODAY - dt.timedelta(days=i) for i in range(1, 60)]
        d["food"] = {k.isoformat(): {"protein": 180 if k.toordinal() % 2 else 120} for k in days}
        nxt = lambda k, a, b: a if (k.toordinal() - 1) % 2 else b  # noqa: E731
        self.nights = {"hrv": {TODAY - dt.timedelta(days=i): 60 + i % 3 for i in range(90)},
                       "sleep_score": {k + dt.timedelta(days=1): nxt(k + dt.timedelta(days=1), 85, 75) + k.day % 3 for k in days}}
        r = {x["key"]: x for x in coach.recovery(d, TODAY)}
        self.assertEqual((r["protein"]["tone"], r["protein"]["text"]), ("good", "Sleep score 10 higher"))
        self.assertFalse(r["late"]["ready"])

    def test_celebration_and_recap(self):
        for n in ("training.json", "apple-health.json"):
            if os.path.exists(os.path.join(os.environ["REPORT_DIR"], n)):
                os.remove(os.path.join(os.environ["REPORT_DIR"], n))
        days = sample()
        training.import_file(workbook({k: v for k, v in days.items() if k != TODAY}))
        self.assertIsNone(training.view()["celebrate"])  # the first file is all new, so nothing to celebrate
        training.import_file(workbook(days))
        c = training.view()["celebrate"]
        self.assertEqual((c["count"], c["prs"][0]["name"], c["prs"][0]["detail"]), (1, "Bench Press", "110 lb × 5"))
        training.import_file(workbook(days))
        self.assertEqual(training.view()["celebrate"]["id"], c["id"])  # the same file again isn't news
        self.assertEqual(coach.summary()["celebrate"]["count"], 1)
        start = TODAY - dt.timedelta(days=TODAY.weekday())
        w = coach.week_summary(start, start + dt.timedelta(days=6))
        self.assertEqual((w["sessions"], w["sets"], w["prs"], w["program"]), (1, 6, ["Bench Press"], {"done": 2, "total": 5}))
        self.assertIsNone(coach.week_summary(start + dt.timedelta(days=7), start + dt.timedelta(days=13)))


if __name__ == "__main__":
    unittest.main()
