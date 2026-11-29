"""Plain-text Telegram message formatting with Telegram's length limit."""


TELEGRAM_MESSAGE_LIMIT = 4096


def text_units(text: str) -> int:
    """Count Telegram message units (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def truncate_text(text: str, max_units: int) -> str:
    """Truncate text without splitting a Unicode character."""
    if max_units <= 0:
        return ""
    if text_units(text) <= max_units:
        return text

    output_limit = max_units - 1  # Reserve one unit for the ellipsis.
    result = []
    units = 0
    for character in text:
        character_units = 2 if ord(character) > 0xFFFF else 1
        if units + character_units > output_limit:
            return "".join(result).rstrip() + "…"
        result.append(character)
        units += character_units
    return "".join(result)


def format_story_message(title: str, body: str, source: str, link: str, language: str = "English") -> str:
    """Build a plain-text story message that fits Telegram's message limit."""
    header = title.strip()
    if language.lower().startswith("port"):
        footer = f"Leia a matéria completa — {source}: {link}"
    else:
        footer = f"Read the full article — {source}: {link}"
    fixed = f"{header}\n\n\n\n{footer}"
    available_units = TELEGRAM_MESSAGE_LIMIT - text_units(fixed)
    if available_units < 1:
        raise ValueError("Article title and link exceed Telegram's message limit")
    clipped_body = truncate_text(body.strip(), available_units)
    return f"{header}\n\n{clipped_body}\n\n{footer}"
