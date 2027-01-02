"""Checks for the storage and system alerts in app/hub.py. Run: python3 tests/test_system_alerts.py"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

os.environ["REPORT_DIR"] = tempfile.mkdtemp()
os.environ["TZ"] = "America/New_York"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import homebase as core  # noqa: E402
sys.modules["homebase"] = core
core.wire_modules()
import hub  # noqa: E402
import settings  # noqa: E402
import webpush  # noqa: E402


class Answer:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, *a):
        return b""


class SystemAlerts(unittest.TestCase):
    def setUp(self):
        for f in ("logs.json", "settings.json", "updates.json"):
            p = os.path.join(hub.DATA_DIR, f)
            if os.path.exists(p):
                os.remove(p)
        self.clock, self.disk, self.up, self.online = dt.datetime(2027, 1, 15, 12, 0, tzinfo=core.TZ).timestamp(), 50, True, True
        self.sent = []
        self.restart()
        for p in (mock.patch.object(hub.time, "time", lambda: self.clock),
                  mock.patch.object(hub, "pi_stats", lambda: {"disk": {"label": "", "pct": self.disk}}),
                  mock.patch.object(hub, "STATUS_URLS", "Grafana=http://grafana"),
                  mock.patch.object(hub, "_check", lambda url: self.up),
                  mock.patch.object(core, "NTFY_TOPIC", "test"),
                  mock.patch.object(core, "log", lambda *a: None),
                  mock.patch.object(core.urllib.request, "urlopen", self.ntfy)):
            p.start()
            self.addCleanup(p.stop)

    def ntfy(self, req, timeout=None):
        if not self.online:
            raise urllib.error.URLError("offline")
        self.sent.append(json.loads(req.data)["title"])
        return Answer()

    def restart(self):
        hub._sys.clear()
        hub._sys.update({"t": 0.0, "hot": 0, "mem": 0, "down": {}})

    def check(self, minutes=11):
        """Let time pass, run the check the way the scheduler does, and return the new alerts."""
        self.clock += minutes * 60
        self.sent = []
        try:
            hub.system_check()
        except Exception:  # noqa: BLE001  (hub_jobs logs it and carries on)
            pass
        return self.sent

    def test_quiet_below_85(self):
        self.disk = 84
        self.assertEqual(self.check(), [])

    def test_once_a_day(self):
        self.disk = 86
        self.assertEqual(self.check(), ["Pi storage is 86% full"])
        self.assertEqual(self.check(), [])
        self.restart()
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(24 * 60), ["Pi storage is 86% full"])

    def test_night_alert_comes_again_in_the_morning(self):
        self.disk = 90
        self.clock = dt.datetime(2027, 1, 15, 1, 55, tzinfo=core.TZ).timestamp()
        self.assertEqual(self.check(), ["Pi storage is 90% full"])  # 2:06 AM
        self.assertEqual(self.check(), [])
        self.clock = dt.datetime(2027, 1, 15, core.QUIET_END, 0, tzinfo=core.TZ).timestamp()
        self.assertEqual(self.check(), ["Pi storage is 90% full"])
        self.assertEqual(self.check(12 * 60), [])
        self.assertEqual(self.check(12 * 60), ["Pi storage is 90% full"])

    def test_alerts_again_when_it_gets_worse(self):
        self.disk = 86
        self.check()
        self.disk = 96
        self.assertEqual(self.check(), ["Pi storage is 96% full"])
        self.disk = 94  # hovering around the line is not news
        self.assertEqual(self.check(), [])
        self.disk = 96
        self.assertEqual(self.check(), [])

    def test_failed_send_is_retried(self):
        self.disk, self.online = 90, False
        self.assertEqual(self.check(), [])
        self.online = True
        self.assertEqual(self.check(), ["Pi storage is 90% full"])

    def test_failed_send_is_retried_after_restart(self):
        self.disk, self.online = 90, False
        self.check()
        self.restart()
        self.online = True
        self.assertEqual(self.check(), ["Pi storage is 90% full"])

    def test_full_drive_still_alerts(self):
        self.disk = 100
        with mock.patch.object(hub, "save_logs", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.check(), ["Pi storage is 100% full"])
            self.assertEqual(self.check(), [])  # and doesn't repeat every 10 minutes

    def test_bad_updates_file_does_not_block_it(self):
        with open(os.path.join(hub.DATA_DIR, "updates.json"), "w") as f:
            json.dump({"checked": "2026-12-30T02:20-07:00", "images": [{"update": True}], "os": {}}, f)
        self.disk = 90
        self.assertEqual(self.check(), ["Pi storage is 90% full"])

    def test_switched_off_then_on(self):
        self.disk = 90
        settings.update({"alert_system": False})
        self.assertEqual(self.check(), [])
        settings.update({"alert_system": True})
        self.assertEqual(self.check(), ["Pi storage is 90% full"])

    def test_push_delivered_but_ntfy_down_is_not_repeated(self):
        self.disk, self.online = 90, False
        with mock.patch.object(webpush, "send", return_value=1) as push:
            self.check()
            self.check()
            self.assertEqual(push.call_count, 1)

    def test_app_down_and_back(self):
        self.up = False
        self.assertEqual(self.check(), [])
        self.online = False
        self.assertEqual(self.check(), [])  # due now, but the send failed
        self.online = True
        self.assertEqual(self.check(), ["Grafana isn't responding"])
        self.assertEqual(self.check(), [])
        self.up = True
        self.assertEqual(self.check(), ["Grafana is back"])
        self.assertEqual(self.check(), [])


if __name__ == "__main__":
    unittest.main()
