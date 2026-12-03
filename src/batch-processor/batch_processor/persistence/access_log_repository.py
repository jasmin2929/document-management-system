import logging
from typing import Iterable, Set

import psycopg

from batch_processor.exceptions import PersistenceException
from batch_processor.model import AccessLog

log = logging.getLogger(__name__)

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS document_access_log (
    id            BIGSERIAL    PRIMARY KEY,
    document_id   BIGINT       NOT NULL,
    access_date   DATE         NOT NULL,
    source_system VARCHAR(100) NOT NULL,
    access_count  INTEGER      NOT NULL CHECK (access_count >= 0),
    source_file   VARCHAR(255) NOT NULL,
    imported_at   TIMESTAMP    NOT NULL DEFAULT now(),
    CONSTRAINT uq_document_access UNIQUE (document_id, access_date, source_system)
)
"""

CREATE_INDEX = "CREATE INDEX IF NOT EXISTS idx_document_access_log_date ON document_access_log (access_date)"

# A file holds the complete count of one system for one day, so importing it again
# replaces the old values instead of adding them twice (the batch can safely run twice).
UPSERT = """
INSERT INTO document_access_log (document_id, access_date, source_system, access_count, source_file)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (document_id, access_date, source_system)
DO UPDATE SET access_count = EXCLUDED.access_count,
              source_file  = EXCLUDED.source_file,
              imported_at  = now()
"""

# the documents table belongs to the REST API and may not exist yet on a fresh database
DOCUMENTS_TABLE_EXISTS = "SELECT to_regclass('public.documents') IS NOT NULL"
EXISTING_DOCUMENT_IDS = "SELECT id FROM documents WHERE id = ANY(%s)"


class AccessLogRepository:

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def ensure_schema(self) -> None:
        try:
            with self._connection.transaction():
                self._connection.execute(CREATE_TABLE)
                self._connection.execute(CREATE_INDEX)
        except psycopg.Error as ex:
            raise PersistenceException(f"Could not create table document_access_log: {ex}") from ex
        log.info("Table document_access_log ready")

    def save(self, access_log: AccessLog, source_file: str) -> int:
        """Store all entries of one file in one transaction: either the whole file is imported or nothing.

        Returns:
            The number of stored entries.
        """
        rows = [
            (entry.document_id, access_log.access_date, access_log.source_system, entry.access_count, source_file)
            for entry in access_log.entries
        ]
        try:
            with self._connection.transaction():
                with self._connection.cursor() as cursor:
                    # parameters (%s), never string formatting: values from the file cannot inject SQL
                    cursor.executemany(UPSERT, rows)
        except psycopg.Error as ex:
            raise PersistenceException(f"Could not store access log '{source_file}': {ex}") from ex
        return len(rows)

    def unknown_document_ids(self, document_ids: Iterable[int]) -> Set[int]:
        """Return the IDs that do not belong to a document in the DMS (only used for a warning)."""
        ids = set(document_ids)
        if not ids:
            return set()
        try:
            if not self._connection.execute(DOCUMENTS_TABLE_EXISTS).fetchone()[0]:
                return set()
            existing = {row[0] for row in self._connection.execute(EXISTING_DOCUMENT_IDS, (list(ids),))}
        except psycopg.Error as ex:
            raise PersistenceException(f"Could not check document IDs: {ex}") from ex
        return ids - existing
