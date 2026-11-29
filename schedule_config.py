"""Parsing helpers for James's local daily delivery schedule."""


def parse_briefing_hours(value: str | None) -> list[int]:
    """Parse comma-separated local hours (0–23), preserving order and removing duplicates."""
    if not value or not value.strip():
        raise ValueError("Set DAILY_BRIEFING_HOURS to one or more hours from 0 to 23.")

    hours: list[int] = []
    for item in value.split(","):
        candidate = item.strip()
        if not candidate.isascii() or not candidate.isdigit():
            raise ValueError("DAILY_BRIEFING_HOURS must be comma-separated whole hours from 0 to 23.")
        hour = int(candidate)
        if not 0 <= hour <= 23:
            raise ValueError("DAILY_BRIEFING_HOURS values must be between 0 and 23.")
        if hour not in hours:
            hours.append(hour)
    return hours
