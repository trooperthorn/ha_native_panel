"""Escaping of untrusted Home Assistant text for one log line."""

MAX_LOG_TEXT = 255


def escape_log_text(value: str, limit: int = MAX_LOG_TEXT) -> str:
    """Untrusted text made safe for one log line: ASCII only, control characters escaped."""
    text = value[:limit].encode("ascii", "backslashreplace").decode("ascii")
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)
