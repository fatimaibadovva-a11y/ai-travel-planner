"""Application settings loaded from environment variables (and `.env` via python-dotenv).

Only settings that existing code uses are defined here; more are added by the tasks that need them.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_DATABASE_PATH = "data/travel_planner.db"


@dataclass(frozen=True)
class Settings:
    database_path: Path


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Read settings. Values already in the environment win over values in ``env_file``."""
    if env_file is not None:
        load_dotenv(env_file, override=False)
    return Settings(database_path=Path(os.environ.get("DATABASE_PATH") or DEFAULT_DATABASE_PATH))
