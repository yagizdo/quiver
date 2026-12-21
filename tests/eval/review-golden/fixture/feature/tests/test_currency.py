import unittest

from app.currency import is_currency_code


class CurrencyTest(unittest.TestCase):
    def test_uppercase_code(self):
        self.assertTrue(is_currency_code("USD"))

    def test_lowercase_code(self):
        self.assertFalse(is_currency_code("usd"))

    def test_short_code(self):
        self.assertFalse(is_currency_code("US"))
