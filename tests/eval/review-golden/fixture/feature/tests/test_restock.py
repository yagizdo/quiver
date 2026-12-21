import unittest

from app.restock import needs_restock


class RestockTest(unittest.TestCase):
    def test_below_default_level(self):
        self.assertTrue(needs_restock(4))

    def test_at_default_level(self):
        self.assertFalse(needs_restock(5))
