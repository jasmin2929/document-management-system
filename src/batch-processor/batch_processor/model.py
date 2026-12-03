from dataclasses import dataclass
from datetime import date
from typing import Tuple


@dataclass(frozen=True)
class AccessEntry:
    document_id: int
    access_count: int


@dataclass(frozen=True)
class AccessLog:
    """Content of one access-log file: how often each document was accessed in one external system on one day."""

    source_system: str
    access_date: date
    entries: Tuple[AccessEntry, ...]
