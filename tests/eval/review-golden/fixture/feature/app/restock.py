"""Low-stock alerts for the back office.

Operators change the alert threshold by setting STORE_RESTOCK_LEVEL
(default 5) in the service environment.
"""

import os


def restock_level():
    return int(os.environ.get("RESTOCK_LEVEL", "5"))


def needs_restock(count):
    """True when count is below the alert threshold."""
    return count < restock_level()
