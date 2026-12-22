"""Messages and language preferences shared by the admin and player."""

import json
from pathlib import Path

LANGUAGES = {"en": "English", "sv": "Svenska"}
CATALOG = json.loads((Path(__file__).parent / "static" / "sv.json").read_text(encoding="utf-8"))


def translate(language, message):
    return CATALOG.get(message, message) if language == "sv" else message
