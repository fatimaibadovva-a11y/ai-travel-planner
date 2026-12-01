"""Application settings loaded from environment variables (and `.env` via python-dotenv).

Only settings that existing code uses are defined here; more are added by the tasks that need them.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_DATABASE_PATH = "data/travel_planner.db"
DEFAULT_OVERPASS_URL_PRIMARY = "https://overpass-api.de/api/interpreter"
DEFAULT_OVERPASS_URL_FALLBACK = "https://overpass.kumi.systems/api/interpreter"


@dataclass(frozen=True)
class Settings:
    database_path: Path
    overpass_endpoints: tuple[str, ...]
    """Primary first, then the fallback (if configured)."""


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Read settings. Values already in the environment win over values in ``env_file``.

    An empty ``OVERPASS_URL_FALLBACK=`` disables the fallback.
    """
    if env_file is not None:
        load_dotenv(env_file, override=False)
    primary = os.environ.get("OVERPASS_URL_PRIMARY") or DEFAULT_OVERPASS_URL_PRIMARY
    fallback = os.environ.get("OVERPASS_URL_FALLBACK", DEFAULT_OVERPASS_URL_FALLBACK)
    endpoints = tuple(dict.fromkeys(url for url in (primary, fallback) if url))
    return Settings(
        database_path=Path(os.environ.get("DATABASE_PATH") or DEFAULT_DATABASE_PATH),
        overpass_endpoints=endpoints,
    )
