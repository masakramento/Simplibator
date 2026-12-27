from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_schedule import due, seconds_until_check, once


class ClockTest(unittest.TestCase):
    def test_schedule(self):
        day = datetime(2026, 12, 23, 10)
        before = day - timedelta(seconds=5)
        self.assertFalse(due(before,None))
        self.assertEqual(seconds_until_check(before),5)
        self.assertTrue(due(day,None))
        self.assertFalse(due(day+timedelta(hours=1),day.date()))
        self.assertTrue(due(day+timedelta(days=1,hours=9),day.date()))
        self.assertFalse(due(day-timedelta(days=1),day.date()))

    def test_recovery_disables_news(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,"recovery.json").touch()
            self.assertEqual(once(folder), "off")
