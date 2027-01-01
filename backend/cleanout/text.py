"""Turning values into text for people, and into JSON."""

import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

NBSP = "\u00a0"


def size(count: int) -> str:
    """12300000000 -> "12.3 GB". Decimal units, as disks are sold in."""
    if count < 1000:
        return f"{count}{NBSP}B"
    value = float(count)
    for unit in ("kB", "MB", "GB", "TB", "PB"):
        value /= 1000
        # 999.6 would be written as "1000"
        if value < 999.5 or unit == "PB":
            break
    digits = 0 if value >= 99.95 else 1
    return f"{value:.{digits}f}".removesuffix(".0") + NBSP + unit


def ratio(value: float) -> str:
    """Cut off and not rounded, as on the page: 0.999 mustn't look as if a goal of 1 is met."""
    decimals = 0 if value >= 100 else 1 if value >= 10 else 2
    factor = 10**decimals
    # The small number makes up for 1.15 * 100 being 114.99999999999999
    return f"{math.floor(value * factor + 1e-9) / factor:.{decimals}f}"


def quote(name: str) -> str:
    return f"“{name}”"


def number(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count}{NBSP}{singular if count == 1 else plural or singular + 's'}"


def names(items: Sequence[str], most: int = 3) -> str:
    """“A”, “B” and 4 others"""
    quoted = [quote(item) for item in items]
    if len(quoted) > most:
        rest = len(quoted) - most + 1
        return f"{', '.join(quoted[: most - 1])} and {number(rest, 'other')}"
    if len(quoted) > 1:
        return f"{', '.join(quoted[:-1])} and {quoted[-1]}"
    return "".join(quoted)


def numbers(items: Sequence[int]) -> str:
    """[1, 2, 3, 7] -> "1-3 and 7" """
    parts: list[list[int]] = []
    for item in sorted(items):
        if parts and item == parts[-1][-1] + 1:
            parts[-1].append(item)
        else:
            parts.append([item])
    texts = [str(part[0]) if len(part) == 1 else f"{part[0]}–{part[-1]}" for part in parts]
    return texts[0] if len(texts) == 1 else f"{', '.join(texts[:-1])} and {texts[-1]}"


def days(seconds: int) -> str:
    if seconds < 3600:
        return number(seconds // 60, "minute")
    if seconds < 2 * 86400:
        return number(seconds // 3600, "hour")
    return number(seconds // 86400, "day")


def date(timestamp: int) -> str:
    """ "3 March 2024" """
    day = datetime.fromtimestamp(timestamp, UTC)
    return f"{day.day}{NBSP}{day:%B %Y}"


def iso(timestamp: float | None) -> str | None:
    """Services use 0 and negative numbers for "never"."""
    if not timestamp or timestamp <= 0:
        return None
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(text: str) -> str:
    """File names that aren't valid UTF-8 have surrogates in Python. Nothing outside accepts those."""
    try:
        return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:  # Surrogates that didn't come from a file name
        return text.encode("utf-8", "replace").decode("utf-8")


def to_json(value: Any) -> bytes:
    return clean(json.dumps(value, ensure_ascii=False, separators=(",", ":"))).encode()
