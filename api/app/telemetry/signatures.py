"""Log message templating: mask variable parts so repeated errors share one signature."""

import hashlib
import re

_MASKS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"), "<ts>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<hex>"),
    (re.compile(r"(?<=[=:/_\s-])[A-Za-z]*\d[\w-]*"), "<*>"),  # identifiers containing digits: ord-1234, v2, user_42
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
    (re.compile(r"'[^']{1,80}'|\"[^\"]{1,80}\""), "<str>"),
]
_SPACE = re.compile(r"\s+")


def template_of(message: str) -> str:
    text = message[:1000]
    for pattern, replacement in _MASKS:
        text = pattern.sub(replacement, text)
    return _SPACE.sub(" ", text).strip()[:400]


def signature_of(service: str, message: str) -> tuple[str, str]:
    """Return (signature hash, template)."""
    template = template_of(message)
    return hashlib.md5(f"{service}\x00{template}".encode(), usedforsecurity=False).hexdigest(), template
