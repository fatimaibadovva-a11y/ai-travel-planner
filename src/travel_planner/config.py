"""Application settings loaded from environment variables (and `.env` via python-dotenv).

Only settings that existing code uses are defined here; more are added by the tasks that need them.
"""

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    database_path: Path
    checkpoint_db_path: Path
    log_dir: Path
    open_meteo_base_url: str
    osrm_base_url: str
    http_timeout_seconds: float
    http_max_retries: int
    agent_recursion_limit: int
    max_tool_calls: int
    max_tokens_per_task: int
    max_optimization_rounds: int
    taxi_price_per_km: Decimal
    taxi_seats: int
    walk_max_km: Decimal
    walk_max_km_bad_weather: Decimal
    walk_speed_kmh: Decimal
    public_transport_fare: Decimal | None  # None (empty) = public transport is not offered
    public_transport_time_factor: Decimal
    meals_per_day: int
    demo_password: str  # empty = no password gate (local run)
    max_requests_per_session: int
    allowed_models: tuple[str, ...]  # model keys the UI may offer besides MODEL_SECOND


def _get(name: str, default: str) -> str:
    """An environment value, or ``default`` when it is missing or empty."""
    return os.environ.get(name) or default


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Read settings. Values already in the environment win over values in ``env_file``."""
    if env_file is not None:
        load_dotenv(env_file, override=False)
    fare = _get("PUBLIC_TRANSPORT_FARE", "")
    return Settings(
        database_path=Path(_get("DATABASE_PATH", "data/travel_planner.db")),
        checkpoint_db_path=Path(_get("CHECKPOINT_DB_PATH", "data/checkpoints.db")),
        log_dir=Path(_get("LOG_DIR", "logs")),
        open_meteo_base_url=_get("OPEN_METEO_BASE_URL", "https://api.open-meteo.com/v1"),
        osrm_base_url=_get("OSRM_BASE_URL", "https://router.project-osrm.org"),
        http_timeout_seconds=float(_get("HTTP_TIMEOUT_SECONDS", "10")),
        http_max_retries=int(_get("HTTP_MAX_RETRIES", "3")),
        agent_recursion_limit=int(_get("AGENT_RECURSION_LIMIT", "50")),
        max_tool_calls=int(_get("MAX_TOOL_CALLS", "25")),
        max_tokens_per_task=int(_get("MAX_TOKENS_PER_TASK", "60000")),
        max_optimization_rounds=int(_get("MAX_OPTIMIZATION_ROUNDS", "3")),
        taxi_price_per_km=Decimal(_get("TAXI_PRICE_PER_KM", "0.8")),
        taxi_seats=int(_get("TAXI_SEATS", "4")),
        walk_max_km=Decimal(_get("WALK_MAX_KM", "1.5")),
        walk_max_km_bad_weather=Decimal(_get("WALK_MAX_KM_BAD_WEATHER", "0.5")),
        walk_speed_kmh=Decimal(_get("WALK_SPEED_KMH", "4.5")),
        public_transport_fare=Decimal(fare) if fare else None,
        public_transport_time_factor=Decimal(_get("PUBLIC_TRANSPORT_TIME_FACTOR", "1.5")),
        meals_per_day=int(_get("MEALS_PER_DAY", "3")),
        demo_password=_get("DEMO_PASSWORD", ""),
        max_requests_per_session=int(_get("MAX_REQUESTS_PER_SESSION", "10")),
        allowed_models=tuple(
            key.strip().upper() for key in _get("ALLOWED_MODELS", "").split(",") if key.strip()
        ),
    )
