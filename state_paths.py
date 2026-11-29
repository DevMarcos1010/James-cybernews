"""Path validation helpers for the bot's persistent state."""

from pathlib import Path


def get_state_path(state_dir: Path, filename: str) -> Path:
    """Resolve a JSON filename inside a dedicated state directory."""
    if Path(filename).name != filename or "\\" in filename or filename in {".", ".."}:
        raise ValueError("STATE_FILE must be a filename inside the data directory")
    if Path(filename).suffix != ".json":
        raise ValueError("STATE_FILE must end in .json")

    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    resolved_dir = state_dir.resolve()
    state_path = (resolved_dir / filename).resolve()
    if not state_path.is_relative_to(resolved_dir):
        raise ValueError("STATE_FILE must stay inside the data directory")
    return state_path
