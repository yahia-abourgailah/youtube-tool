import contextlib
import os
import json
import logging
import tempfile
from typing import Dict, Any

from ..schemas import Settings
from . import paths

logger = logging.getLogger(__name__)

DATA_PATH = paths.data_path()
SETTINGS_PATH = os.path.join(DATA_PATH, "settings.json")
SETTINGS_FILE_MODE = 0o644

DEFAULT_SETTINGS = Settings().model_dump()

def get_settings() -> Settings:
    """Stored settings merged over the defaults; defaults if the file is missing or unreadable."""
    if not os.path.exists(SETTINGS_PATH):
        return Settings()
    try:
        with open(SETTINGS_PATH, "r") as f:
            return Settings(**{**DEFAULT_SETTINGS, **json.load(f)})
    except (OSError, ValueError, TypeError) as exc:
        logger.error(f"Could not read {SETTINGS_PATH}, using defaults: {exc}")
        return Settings()

def save_settings(settings: Dict[str, Any]) -> None:
    """Replace the settings file atomically, so a crash mid-write leaves the previous file intact."""
    directory = os.path.dirname(SETTINGS_PATH)
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=directory, prefix="settings.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(settings, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp_path, SETTINGS_FILE_MODE)
        os.replace(temp_path, SETTINGS_PATH)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp_path)
        raise
