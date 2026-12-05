"""Sendcloud wants the house number apart from the street; orders keep one free-text address line."""

import re
from typing import Tuple

_TRAILING = re.compile(r"^(?P<street>.+?)[\s,]+(?P<number>\d+[A-Za-z]?(?:\s*[/-]\s*[0-9A-Za-z]+)?)$")
_LEADING = re.compile(r"^(?P<number>\d+\s*[A-Za-z]?)[\s,]+(?P<street>.+)$")


def split_address(line: str) -> Tuple[str, str]:
    """``("Via Roma", "12/A")`` from ``"Via Roma 12/A"``; ``("Via Roma", "")`` when no number is found."""
    text = " ".join((line or "").split())
    match = _TRAILING.match(text) or _LEADING.match(text)
    if not match:
        return text, ""
    return match.group("street").strip(" ,"), match.group("number").replace(" ", "")
