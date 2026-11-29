"""The bot's fixed, HTTPS-only RSS source allowlist."""

from urllib.parse import urlsplit


FEEDS: tuple[tuple[str, str], ...] = (
    ("CISA", "https://www.cisa.gov/news.xml"),
    ("BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
    ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
    ("SecurityWeek", "https://www.securityweek.com/feed/"),
    ("CyberScoop", "https://cyberscoop.com/feed/"),
    ("The Record", "https://therecord.media/feed/"),
    ("Help Net Security", "https://www.helpnetsecurity.com/feed/"),
    ("Security Leaders", "https://securityleaders.com.br/feed/"),
)
MAX_FEED_BYTES = 5 * 1024 * 1024


def is_configured_feed(source: str, url: str) -> bool:
    """Accept only exact allowlisted HTTPS feeds, preventing arbitrary URL fetches."""
    if (source, url) not in FEEDS:
        return False
    parsed = urlsplit(url)
    return parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None and parsed.password is None
