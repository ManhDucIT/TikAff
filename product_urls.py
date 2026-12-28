"""Product URL identity helpers shared by browser adapters."""
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit


def clean_url(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, '', ''))


def product_id(url):
    p = urlsplit(url)
    match = re.search(r'/(?:product|pdp)/(?:[^/]+/)?(\d{10,})(?:/|$)', p.path)
    if match:
        return match[1]
    for key in ('product_id', 'item_id'):
        value = parse_qs(p.query).get(key, [''])[0]
        if value.isdigit():
            return value
    return None


