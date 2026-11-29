"""Validation and migration helpers for persisted bot state."""

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def normalize_state(value: object) -> dict[str, Any]:
    """Return state in the current shape, safely defaulting invalid legacy fields."""
    if not isinstance(value, dict):
        value = {}

    chats = value.get("chats")
    if not isinstance(chats, dict):
        chats = {}
    else:
        chats = {str(chat_id): prefs for chat_id, prefs in chats.items() if isinstance(prefs, dict)}

    sent = value.get("sent")
    if not isinstance(sent, dict):
        # Earlier state versions used a list here, without chat ownership.
        sent = {}
    else:
        sent = {
            str(chat_id): story_ids
            for chat_id, story_ids in sent.items()
            if isinstance(story_ids, list) and all(isinstance(story_id, str) for story_id in story_ids)
        }

    return {"chats": chats, "sent": sent}


def save_state_file(path: Path, value: dict[str, Any]) -> None:
    """Write state atomically so an interrupted save cannot leave truncated JSON."""
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(value, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
