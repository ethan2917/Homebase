"""Checks for app/applehealth.py with made-up samples. Run: python3 tests/test_applehealth.py"""
import datetime as dt
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_training import TODAY, Training, core, sample, training, trends, workbook  # noqa: E402
import applehealth  # noqa: E402
import weight  # noqa: E402

ago = lambda n: TODAY - dt.timedelta(days=n)  # noqa: E731


def text(**kinds):
    """What the Shortcut sends. Each kind is [(days ago, time, value)]."""
    out = []
    for k in applehealth.KINDS:
        rows = kinds.get(k, [])
        out += [k, "\n".join(str(v) for _, _, v in rows), f"{k} dates", "\n".join(f"{ago(n):%b} {ago(n).day}, {ago(n).year} at {t}" for n, t, _ in rows)]
    return "\n".join(out)


class AppleHealth(unittest.TestCase):
    def setUp(self):
        Training.setUp(self)
        try:
            os.remove(applehealth._path())
        except OSError:
            pass
        self.influx, core.influx_write = core.influx_write, lambda lines: None

    def tearDown(self):
        Training.tearDown(self)
        core.influx_write = self.influx

    def saved(self):
        return applehealth._load()

    def food(self, days, **more):
        """An export whose newest day is the first key. days: {days ago: (kcal, protein)}"""
        training.import_file(workbook(sample()))
        d = json.loads(json.dumps(training.load()))
        d["food"] = {ago(n).isoformat(): {"kcal": c, "protein": p} for n, (c, p) in days.items()}
        d.update(more)
        with open(training._path(), "w") as f:
            json.dump(d, f)
        training._mem["mtime"] = None

    def test_sums_and_repeats(self):
        body = text(calories=[(1, "8:00\u202fAM", "1,200 kcal"), (1, "7:00 PM", 800.4), (0, "8:00 AM", 300)], protein=[(1, "8:00 AM", 90), (1, "7:00 PM", 60)],
                    weight=[(1, "7:00 AM", 150.2), (0, "07:05", 150)], fat=[(1, "7:00 AM", 0.185), (0, "7:05 AM", 18.4)])
        self.assertEqual(applehealth.add(body)["weigh_ins"], 2)
        again = applehealth.add(body)
        self.assertEqual(again["weigh_ins"], 0)
        self.assertEqual(again["toast"], "Apple Health synced: 0 new weigh-ins, 2 days of food")
        d = self.saved()
        self.assertEqual(d["food"], {ago(1).isoformat(): {"kcal": 2000, "protein": 150}, ago(0).isoformat(): {"kcal": 300}})
        self.assertEqual(d["fat"], {ago(1).isoformat(): 18.5, ago(0).isoformat(): 18.4})
        self.assertAlmostEqual(weight.daily()[TODAY], 150 / weight.LB_PER_KG, 2)

    def test_partial_first_day(self):
        applehealth.add(text(calories=[(7, "9:00 PM", 200), (6, "8:00 AM", 2000), (0, "8:00 AM", 500)]))
        self.assertEqual(sorted(self.saved()["food"]), [ago(6).isoformat(), ago(0).isoformat()])

    def test_same_day_counts_once(self):
        self.food({n: (2000, 150) for n in range(3, 12)})
        applehealth.add(text(calories=[(n, "1:00 PM", 2600) for n in range(0, 6)], protein=[(n, "1:00 PM", 190) for n in range(0, 6)]))
        d = applehealth.fill(training.load())
        self.assertEqual(d["food"][ago(4).isoformat()]["kcal"], 2000)  # in both: the export wins
        self.assertEqual(d["food"][ago(3).isoformat()]["kcal"], 2600)  # the export's newest day was half logged
        self.assertEqual(d["food_through"], ago(1).isoformat())  # today isn't finished
        f = training.view()["body"]["food"]
        self.assertEqual((f["days"], f["kcal"]), (7, round((2600 * 3 + 2000 * 4) / 7)))

    def test_weight_counts_once(self):
        training.import_file(workbook(sample()))  # has a weigh-in every day up to today
        before = training.view()["body"]
        applehealth.add(text(weight=[(n, "7:00 AM", 190) for n in range(6)], fat=[(n, "7:00 AM", 25) for n in range(6)]))
        self.assertEqual(training.view()["body"]["points"], before["points"])
        self.assertEqual(training.load()["weight"][ago(2).isoformat()][1], None)  # the saved export isn't changed
        self.assertEqual(applehealth.fill(training.load())["weight"][ago(2).isoformat()][1], 25)  # only the gap is filled

    def test_newer_weight_carries_on(self):
        self.food({}, weight={ago(3).isoformat(): [150, 20]}, trend={ago(3).isoformat(): 150})
        applehealth.add(text(weight=[(1, "7:00 AM", 160)], fat=[(1, "7:00 AM", 21)]))
        b = training.view()["body"]
        self.assertEqual((b["now"], b["date"], b["fat"]), (151, ago(1).isoformat(), 21))

    def test_bad_text(self):
        for body, words in (("", "Nothing readable"), ("{}", "Nothing readable"), (text(), "no samples"), ("weight\n150\n151\nweight dates\nJan 1, 2027 at 7:00 AM", "2 values but 1 dates"),
                            (text(fat=[(0, "7:00 AM", 90)]), "body fat"), (text(weight=[(0, "7:00 AM", 5)]), "body weight")):
            with self.assertRaises(ValueError) as e:
                applehealth.add(body)
            self.assertIn(words, str(e.exception))
        self.assertIsNone(applehealth.synced())

    def test_http(self):
        srv = core.ThreadingHTTPServer(("127.0.0.1", 0), core.QuietHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}"
        send = lambda b: urllib.request.urlopen(urllib.request.Request(url + "/api/body", b.encode(), {"Content-Type": "text/plain"}))  # noqa: E731
        with send(text(calories=[(1, "8:00 AM", 2000)])) as r:
            self.assertEqual(json.load(r)["food_days"], 1)
        with self.assertRaises(urllib.error.HTTPError) as e:
            send("hello")
        self.assertEqual(e.exception.code, 400)
        self.assertIn("Nothing readable", json.load(e.exception)["toast"])
        with urllib.request.urlopen(url + "/api/training") as r:
            d = json.load(r)
            self.assertTrue(d["empty"] and d["health_synced"])
        with urllib.request.urlopen(url + "/shortcut/health") as r:
            self.assertIn(b"protein dates", r.read())
        srv.shutdown(); srv.server_close()


if __name__ == "__main__":
    unittest.main(defaultTest="AppleHealth")
