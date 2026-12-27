"""Synthetic tests for local WebRTC consent. No external traffic."""
import hashlib
import unittest
from peer_trust import PhoneTrust, fingerprint


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.gate = PhoneTrust(lambda: self.now)
        self.phone = 'ab' * 32
        self.pc = 'c0' * 32
        self.code = hashlib.sha256(("Simplibator HUB v1/" + self.phone + "/" + self.pc).encode()).hexdigest()[:16]

    def test_only_one_device_and_link(self):
        req = self.gate.begin(self.phone, self.pc)
        self.assertNotIn(self.code, str(self.gate.status()))
        self.assertFalse(self.gate.allowed(self.phone))
        self.assertTrue(self.gate.decide(req, self.code))
        self.assertTrue(self.gate.allowed(self.phone))
        self.assertIsNone(self.gate.begin(self.phone, "aa" * 32))
        self.assertFalse(self.gate.allowed("aa" * 32))
        self.assertFalse(PhoneTrust().allowed(self.phone))
        self.now += 28801
        self.assertFalse(self.gate.allowed(self.phone))

    def test_revocation_mismatch_stale_and_replay(self):
        for mode in ("reject", "expired", "replaced", "wrong", "close"):
            with self.subTest(mode=mode):
                req = self.gate.begin(self.phone, self.pc)
                if mode == "expired":
                    self.now += 121
                if mode == "replaced":
                    self.gate.begin("cd" * 32, self.pc)
                if mode == "close":
                    self.gate.cancel(req)
                if mode in ("wrong", "reject"):
                    self.assertFalse(self.gate.decide(req, "" if mode=="reject" else "0"*16))
                self.assertFalse(self.gate.decide(req, self.code))
                self.assertFalse(self.gate.allowed(self.phone))

    def test_fingerprints_are_unambiguous(self):
        line = "a=fingerprint:sha-256 " + ":".join(["AB"]*32)
        self.assertEqual(fingerprint(line), self.phone)
        for bad in ("", line + chr(10) + line, line[:-1], line.replace("sha-256", "sha-1")):
            with self.assertRaises(ValueError):
                fingerprint(bad)
