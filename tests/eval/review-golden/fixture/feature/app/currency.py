"""Currency code validation for imported price lists."""

import re

_CODE = re.compile(r"[A-Z]{3}")


def is_currency_code(code):
    """True only for a three-letter uppercase code such as USD."""
    return bool(_CODE.match(code))
