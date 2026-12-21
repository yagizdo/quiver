"""Low-stock alert text for the back office."""

HEADER = "LOW STOCK ALERTS"


def render_alerts(counts, level):
    """HEADER, then one line per SKU at or below level, in SKU order."""
    lines = [HEADER]
    for sku in sorted(counts):
        if counts[sku] <= level:
            lines.append(sku + ": LOW (" + str(counts[sku]) + ")")
    return "\n".join(lines)
