import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from batch_processor.exceptions import ConfigurationException

_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


@dataclass(frozen=True)
class Settings:
    postgres_host: str
    postgres_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str
    input_dir: Path
    log_level: str = "INFO"
    max_file_bytes: int = 10 * 1024 * 1024
    connect_retries: int = 10
    connect_retry_delay: float = 3.0


def _get_int(env: Mapping[str, str], name: str, default: int, minimum: int) -> int:
    raw = env.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as ex:
        raise ConfigurationException(f"{name} must be an integer, got '{raw}'") from ex
    if value < minimum:
        raise ConfigurationException(f"{name} must be >= {minimum}, got {value}")
    return value


def _get_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, str(default))
    try:
        value = float(raw)
    except ValueError as ex:
        raise ConfigurationException(f"{name} must be a number, got '{raw}'") from ex
    if value < 0:
        raise ConfigurationException(f"{name} must not be negative, got {value}")
    return value


def _get_required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigurationException(f"Environment variable {name} is required")
    return value


def load_settings(env: Optional[Mapping[str, str]] = None) -> Settings:
    env = os.environ if env is None else env

    log_level = env.get("LOG_LEVEL", "INFO").upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigurationException(
            f"LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}, got '{log_level}'"
        )

    return Settings(
        postgres_host=env.get("POSTGRES_HOST", "postgres-db"),
        postgres_port=_get_int(env, "POSTGRES_PORT", 5432, minimum=1),
        postgres_db=env.get("POSTGRES_DB", "dms_db"),
        postgres_user=_get_required(env, "POSTGRES_USER"),
        postgres_password=_get_required(env, "POSTGRES_PASSWORD"),
        input_dir=Path(env.get("BATCH_INPUT_DIR", "/data/input")),
        log_level=log_level,
        max_file_bytes=_get_int(env, "BATCH_MAX_FILE_BYTES", 10 * 1024 * 1024, minimum=1024),
        connect_retries=_get_int(env, "POSTGRES_CONNECT_RETRIES", 10, minimum=1),
        connect_retry_delay=_get_float(env, "POSTGRES_CONNECT_RETRY_DELAY", 3.0),
    )
