import unittest

from app.alerts import render_alerts


class AlertsTest(unittest.TestCase):
    def test_low_sku_is_listed(self):
        self.assertIn("LOW", render_alerts({"A1": 2}, 5))
