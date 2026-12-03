import os
import unittest


class AlphaTests(unittest.TestCase):
    def test_one(self):
        self.assertEqual(1 + 1, 2)

    @unittest.skip("intentional skip")
    def test_skipped(self):
        self.fail("should be skipped")


class BetaTests(unittest.TestCase):
    def test_isolated_env(self):
        self.assertTrue(os.environ.get("TMPDIR", "").endswith("/tmp"))
        self.assertTrue(os.environ.get("HOME", "").endswith("/home"))
