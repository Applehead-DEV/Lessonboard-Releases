"""Only explicit web destinations are actionable in a lesson."""
from urllib.parse import urlsplit


def safe_url(text):
    if not isinstance(text, str) or len(text) > 8192:
        return None
    uri = text.strip(" ")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c == "\\" for c in uri):
        return None
    try:
        parts = urlsplit(uri)
        if (parts.scheme in ("https", "http") and parts.hostname and parts.username is None
                and parts.port != 0):
            uri.encode("utf-8")
            return uri
    except ValueError:
        pass
    return None
