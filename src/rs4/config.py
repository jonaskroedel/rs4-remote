"""Remembered settings: the address of the last gimbal that connected successfully.

Stored in ``~/.config/rs4/config.json`` (override the directory with ``RS4_CONFIG_DIR``).
The address can also be given with the ``RS4_ADDRESS`` environment variable.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def config_path() -> Path:
    base = os.environ.get("RS4_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".config" / "rs4") / "config.json"


def load() -> dict:
    try:
        data = json.loads(config_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**values) -> None:
    data = load()
    data.update(values)
    p = config_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2))
    except OSError:
        pass  # remembering is a convenience, never an error


def known_address() -> str | None:
    return os.environ.get("RS4_ADDRESS") or load().get("address")
