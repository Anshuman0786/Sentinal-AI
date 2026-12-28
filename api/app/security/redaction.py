"""Sensitive-data redaction applied to telemetry before it is persisted.

Redaction is best-effort pattern matching. It reduces accidental exposure; it is
not a guarantee, and INTEGRATION_GUIDE.md tells customers what not to send.
"""

import re

REDACTED = "[REDACTED]"

SENSITIVE_KEY = re.compile(
    r"(password|passwd|passphrase|pwd|secret|token|authorization|api[-_]?key|apikey|cookie|credential|"
    r"private[-_]?key|session[-_]?id|ssn|credit[-_]?card|card[-_]?number|cvv|x-sentinel-key)",
    re.IGNORECASE,
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization schemes and bare bearer tokens
    (re.compile(r"\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE), r"\1 " + REDACTED),
    # JSON Web Tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b"), REDACTED),
    # key=value / key: value secrets in free text and query strings
    (
        re.compile(
            r"(?i)\b(pass(?:word|wd)?|secret|token|api[-_]?key|apikey|access[-_]?key|auth)"
            r"(\s*[=:]\s*|\"\s*:\s*\")([^\s&\",;]{3,})"
        ),
        r"\1\2" + REDACTED,
    ),
    # Credentials embedded in URLs
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + REDACTED + "@"),
    # Cloud / vendor key shapes
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), REDACTED),
    (re.compile(r"\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{16,}\b"), REDACTED),
    (re.compile(r"\bsnt_[A-Za-z0-9_-]{20,}\b"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), REDACTED),
    # Email addresses
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[EMAIL]"),
    # US social security numbers
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
]

_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _redact_cards(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group())
        return "[CARD]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else match.group()

    return _CARD.sub(repl, text)


def redact_text(text: str) -> str:
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return _redact_cards(text) if any(c.isdigit() for c in text) else text


def redact_attributes(attrs: dict) -> dict:
    """Redact by key name first, then by value pattern."""
    out: dict = {}
    for key, value in attrs.items():
        if SENSITIVE_KEY.search(key):
            out[key] = REDACTED
        elif isinstance(value, str):
            out[key] = redact_text(value)
        else:
            out[key] = value
    return out
