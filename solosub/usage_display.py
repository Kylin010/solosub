"""Compact display units. Do not use rounded text for accounting or timestamps."""

from __future__ import annotations

import math


def compact_count(value):
    n = int(value)
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n < 1000:
        return str(value)
    for scale, suffix in ((1_000, "k"), (1_000_000, "M"), (1_000_000_000, "B")):
        units = n / scale
        if units >= 999.95 and suffix != "B":
            continue
        digits = 2 if units < 10 else 1
        return sign + f"{units:.{digits}f}".rstrip("0").rstrip(".") + suffix


def elapsed_time(seconds):
    value = max(0.0, float(seconds))
    if value < 59.95:
        return f"{value:.1f}".rstrip("0").rstrip(".") + "s"
    minutes, sec = divmod(max(60, math.floor(value)), 60)
    hours, minute = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minute:02d}m {sec:02d}s"
    return f"{minute}m {sec:02d}s"
