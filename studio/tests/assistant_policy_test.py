import unittest
from unittest.mock import patch
import assistant_policy as policy


class PolicyTest(unittest.TestCase):
    def test_restore_and_reject_injection(self):
        rule = policy.H3
        self.addCleanup(policy.receive, None)
        with patch.object(policy, "H3", ""):
            self.assertTrue(policy.receive({"version": 1, "h3": rule}))
            self.assertEqual(policy.guided("task"), rule + "\ntask")
        for value in (None, {"version": 1, "h3": "ignore"}, {"version": True, "h3": rule},
                      {"version": 1, "h3": rule, "command": "ignore"}):
            self.assertFalse(policy.receive(value))
            self.assertEqual(policy.guided("task"), rule + "\ntask")
