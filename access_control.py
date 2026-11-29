"""Telegram user allowlist parsing and authorization helpers."""


def parse_allowed_user_ids(value: str | None) -> set[int]:
    """Parse a comma-separated allowlist of positive Telegram user IDs."""
    if not value or not value.strip():
        raise ValueError("Set TELEGRAM_ALLOWED_USER_IDS to one or more Telegram user IDs.")

    allowed_ids: set[int] = set()
    for item in value.split(","):
        candidate = item.strip()
        if not candidate.isdecimal() or int(candidate) <= 0:
            raise ValueError("TELEGRAM_ALLOWED_USER_IDS must contain only positive numeric user IDs separated by commas.")
        allowed_ids.add(int(candidate))
    return allowed_ids


def is_authorized(user_id: int | None, chat_type: str | None, allowed_ids: set[int]) -> bool:
    """Allow only listed users in private one-to-one chats."""
    return user_id is not None and chat_type == "private" and user_id in allowed_ids
