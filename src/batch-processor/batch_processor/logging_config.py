import logging
import re
import sys

LOG_FORMAT = "%(asctime)s %(levelname)-5s [%(name)s] %(message)s"

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=level, format=LOG_FORMAT, stream=sys.stdout, force=True)


def sanitize(value: object, max_length: int = 200) -> str:
    """Make an externally controlled value (file name, XML content) safe for one log line.

    Line breaks would let a crafted file name forge additional log entries (log injection, CWE-117).
    """
    text = _CONTROL_CHARS.sub("_", str(value))
    return text if len(text) <= max_length else text[:max_length] + "...(truncated)"
