import unittest


class FailingTests(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)

    def test_boom(self):
        print("MARKER_FAIL_STDOUT_DETAIL")
        self.fail("MARKER_FAIL_ASSERTION")
