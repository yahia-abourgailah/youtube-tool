import os
import json
import logging
from typing import Dict, Any

from ..schemas import Settings
from . import paths

logger = logging.getLogger(__name__)

DATA_PATH = paths.data_path()
SETTINGS_PATH = os.path.join(DATA_PATH, "settings.json")

DEFAULT_SETTINGS = Settings().model_dump()

def get_settings() -> Settings:
    """Stored settings merged over the defaults; defaults if the file is missing or unreadable."""
    if not os.path.exists(SETTINGS_PATH):
        save_settings(DEFAULT_SETTINGS)
        return Settings()
    try:
        with open(SETTINGS_PATH, "r") as f:
            return Settings(**{**DEFAULT_SETTINGS, **json.load(f)})
    except (OSError, ValueError) as exc:
        logger.error(f"Could not read {SETTINGS_PATH}, using defaults: {exc}")
        return Settings()

def save_settings(settings: Dict[str, Any]):
    """Save settings to JSON file."""
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    with open(SETTINGS_PATH, "w") as f:
        json.dump(settings, f, indent=4)
