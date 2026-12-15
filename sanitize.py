"""API key sanitization for error messages and logs."""
import re

_API_KEY_PATTERNS = [
    re.compile(r'AIza[A-Za-z0-9_\-%+/=]{35,}'),
    re.compile(r'ya29\.[A-Za-z0-9_.\-%+/=]{20,}'),
    re.compile(r"(?i)((?:^|[\?&\s\"'({,;])(?:api[_-]?)?key\s*[:=]\s*['\"]?)[A-Za-z0-9_.\-%+/=]{16,}"),
    re.compile(r"(?i)(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[A-Za-z0-9_.\-%+/=]{16,}"),
    re.compile(r'(?i)(Bearer\s+)[A-Za-z0-9_.\-%+/=~]{16,}'),
]


def sanitize_error(s: object) -> str:
    """Strip API keys and bearer tokens from error/exception strings before disk write or logging."""
    text = "" if s is None else str(s)
    for pattern in _API_KEY_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.lastindex else m.group(0)[:4]) + '***REDACTED***', text)
    return text
