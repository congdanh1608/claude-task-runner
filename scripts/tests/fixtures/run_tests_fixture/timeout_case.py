import time
import unittest


class HangTests(unittest.TestCase):
    def test_hang(self):
        time.sleep(10)
