"""Layer 3: strip contact details from resume text before it leaves our server.

Limit: names and street addresses are NOT reliably removed by patterns. Say so in the UI.
"""
import re

_RULES = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[email]"),
    (re.compile(r"(https?://|www\.)\S+|\b(linkedin|github)\.com/\S+", re.I), "[link]"),
    # Indian and international numbers: 10 to 14 digits, optional spaces or dashes.
    (re.compile(r"(?<![\w])\+?\d(?:[\s().-]{0,2}\d){9,13}(?![\w])"), "[phone]"),
]


def redact(text: str) -> str:
    for pattern, token in _RULES:
        text = pattern.sub(token, text)
    return text
