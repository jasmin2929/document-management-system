import os
import re
from dataclasses import dataclass
from datetime import time
from enum import Enum
from pathlib import Path
from typing import Mapping, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from batch_processor.exceptions import ConfigurationException

_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}

# strict 24h "HH:MM": "1:00" or "25:00" are rejected instead of being guessed
_TIME_FORMAT = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

DEFAULT_SCHEDULE = "01:00"
DEFAULT_TIMEZONE = "Europe/Vienna"
DEFAULT_FILE_PATTERNS = "*.xml"


class ProcessedFileAction(str, Enum):
    """What happens to a file after its content was stored in the database."""

    ARCHIVE = "archive"  # move it to the archive folder (default, keeps an audit trail)
    DELETE = "delete"    # remove it
    KEEP = "keep"        # leave it in place, e.g. for a read-only input folder (re-imported on every run)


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
    # scheduling
    schedule_times: Tuple[time, ...] = (time(1, 0),)
    timezone: ZoneInfo = ZoneInfo("UTC")
    run_on_startup: bool = False
    run_once: bool = False
    # input files and what happens to them afterwards
    file_patterns: Tuple[str, ...] = (DEFAULT_FILE_PATTERNS,)
    processed_action: ProcessedFileAction = ProcessedFileAction.ARCHIVE
    archive_dir: Path = Path("/data/archive")
    error_dir: Optional[Path] = Path("/data/error")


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


def _get_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("true", "1", "yes"):
        return True
    if raw in ("false", "0", "no"):
        return False
    raise ConfigurationException(f"{name} must be true or false, got '{raw}'")


def _get_required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigurationException(f"Environment variable {name} is required")
    return value


def _split_list(raw: str) -> Tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def parse_schedule(raw: str) -> Tuple[time, ...]:
    """Parse a comma-separated list of daily run times, e.g. "01:00" or "01:00,13:30"."""
    times = set()
    for item in _split_list(raw):
        match = _TIME_FORMAT.match(item)
        if not match:
            raise ConfigurationException(f"BATCH_SCHEDULE must contain times in 24h format HH:MM, got '{item}'")
        times.add(time(int(match.group(1)), int(match.group(2))))
    if not times:
        raise ConfigurationException("BATCH_SCHEDULE must contain at least one time (HH:MM)")
    return tuple(sorted(times))


def parse_timezone(raw: str) -> ZoneInfo:
    try:
        return ZoneInfo(raw.strip())
    except (ZoneInfoNotFoundError, ValueError) as ex:
        # ValueError: malformed keys such as absolute paths or "../" are refused by zoneinfo itself
        raise ConfigurationException(f"BATCH_TIMEZONE must be an IANA time zone like 'Europe/Vienna', got '{raw}'") from ex


def parse_file_patterns(raw: str) -> Tuple[str, ...]:
    """Parse a comma-separated list of glob patterns for file names, e.g. "access-log-*.xml,*.log.xml".

    Patterns are matched against plain file names only, so a pattern must not contain a path:
    "../secrets/*" or "sub/*.xml" could otherwise reach files outside the input folder.
    """
    patterns = _split_list(raw)
    if not patterns:
        raise ConfigurationException("BATCH_FILE_PATTERNS must contain at least one pattern")
    for pattern in patterns:
        if "/" in pattern or "\\" in pattern or ".." in pattern:
            raise ConfigurationException(f"BATCH_FILE_PATTERNS must only match file names, not paths: '{pattern}'")
    # dict.fromkeys removes duplicates but keeps the configured order
    return tuple(dict.fromkeys(patterns))


def _get_action(env: Mapping[str, str]) -> ProcessedFileAction:
    raw = env.get("BATCH_PROCESSED_ACTION", ProcessedFileAction.ARCHIVE.value).strip().lower()
    try:
        return ProcessedFileAction(raw)
    except ValueError as ex:
        allowed = ", ".join(a.value for a in ProcessedFileAction)
        raise ConfigurationException(f"BATCH_PROCESSED_ACTION must be one of {allowed}, got '{raw}'") from ex


def load_settings(env: Optional[Mapping[str, str]] = None) -> Settings:
    env = os.environ if env is None else env

    log_level = env.get("LOG_LEVEL", "INFO").upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigurationException(
            f"LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}, got '{log_level}'"
        )

    # an empty BATCH_ERROR_DIR disables moving rejected files: they stay in the input folder
    error_dir_raw = env.get("BATCH_ERROR_DIR", "/data/error").strip()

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
        schedule_times=parse_schedule(env.get("BATCH_SCHEDULE", DEFAULT_SCHEDULE)),
        timezone=parse_timezone(env.get("BATCH_TIMEZONE", DEFAULT_TIMEZONE)),
        run_on_startup=_get_bool(env, "BATCH_RUN_ON_STARTUP", False),
        run_once=_get_bool(env, "BATCH_RUN_ONCE", False),
        file_patterns=parse_file_patterns(env.get("BATCH_FILE_PATTERNS", DEFAULT_FILE_PATTERNS)),
        processed_action=_get_action(env),
        archive_dir=Path(env.get("BATCH_ARCHIVE_DIR", "/data/archive")),
        error_dir=Path(error_dir_raw) if error_dir_raw else None,
    )
