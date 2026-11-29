"""Helpers for deciding when a Gemini request should use a backup model."""


FALLBACK_GEMINI_ERROR_CODES = {404, 408, 429, 500, 502, 503, 504}


def should_try_fallback(error_code: int | str | None) -> bool:
    """Return whether a Gemini API status is likely temporary or quota-related."""
    try:
        code = int(error_code)
    except (TypeError, ValueError):
        return False
    return code in FALLBACK_GEMINI_ERROR_CODES
