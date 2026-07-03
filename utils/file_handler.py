"""
utils/file_handler.py
---------------------
Utilities for reading and writing source/output files in the formats
that RPG Maker uses (JSON, plain TXT, and simple JS data files).

All path arguments accept both ``str`` and ``pathlib.Path``.
"""

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------

def load_json(path: str | Path) -> Any:
    """Load and return parsed JSON from *path*.

    Args:
        path: Path to the ``.json`` file.

    Returns:
        Parsed Python object (dict, list, …).

    Raises:
        FileNotFoundError: If *path* does not exist.
        json.JSONDecodeError: If the file is not valid JSON.
    """
    p = Path(path)
    logger.debug("Loading JSON: %s", p)
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(data: Any, path: str | Path, indent: int = 2) -> None:
    """Serialise *data* to a JSON file at *path*.

    Creates parent directories if they do not exist.

    Args:
        data: Python object to serialise.
        path: Destination file path.
        indent: Pretty-print indent width (use 0 for compact output).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    logger.debug("Saving JSON: %s", p)
    with p.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=indent or None)


# ---------------------------------------------------------------------------
# File discovery helpers
# ---------------------------------------------------------------------------

def discover_files(
    folder: str | Path,
    pattern: str = "Map*.json",
    start_file: str = "",
    end_file: str = "",
) -> list[Path]:
    """Return a sorted list of files matching *pattern* within *folder*.

    Optionally restricts the range to filenames between *start_file* and
    *end_file* (inclusive).

    Args:
        folder: Directory to search.
        pattern: Glob pattern relative to *folder*.
        start_file: First filename to include (empty string = no lower limit).
        end_file: Last filename to include (empty string = no upper limit).

    Returns:
        Sorted list of matching ``Path`` objects.
    """
    folder = Path(folder)
    files = sorted(folder.glob(pattern))
    if not files:
        logger.warning("No files matching '%s' in %s", pattern, folder)
        return []

    names = [f.name for f in files]

    start_idx = names.index(start_file) if start_file and start_file in names else 0
    end_idx = (
        names.index(end_file) if end_file and end_file in names else len(files) - 1
    )
    selected = files[start_idx : end_idx + 1]
    logger.info("Discovered %d file(s) in range [%s … %s].", len(selected), start_file or "start", end_file or "end")
    return selected



