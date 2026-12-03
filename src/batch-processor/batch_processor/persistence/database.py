import logging
import time
from typing import Callable

import psycopg

from batch_processor.config import Settings
from batch_processor.exceptions import PersistenceException

log = logging.getLogger(__name__)


def connect(
    settings: Settings,
    connector: Callable[..., psycopg.Connection] = psycopg.connect,
    sleep: Callable[[float], None] = time.sleep,
) -> psycopg.Connection:
    """Open the database connection, retrying while PostgreSQL is still starting up."""
    for attempt in range(1, settings.connect_retries + 1):
        try:
            connection = connector(
                host=settings.postgres_host,
                port=settings.postgres_port,
                dbname=settings.postgres_db,
                user=settings.postgres_user,
                password=settings.postgres_password,
                # each file gets its own explicit transaction (repository.save), nothing else stays open
                autocommit=True,
                connect_timeout=10,
            )
            log.info("Connected to PostgreSQL at %s:%s, database '%s'",
                     settings.postgres_host, settings.postgres_port, settings.postgres_db)
            return connection
        except psycopg.OperationalError as ex:
            log.warning("PostgreSQL not reachable (attempt %d/%d): %s", attempt, settings.connect_retries, ex)
            if attempt < settings.connect_retries:
                sleep(settings.connect_retry_delay)
    raise PersistenceException(
        f"Could not connect to PostgreSQL at {settings.postgres_host}:{settings.postgres_port} "
        f"after {settings.connect_retries} attempts"
    )
