from datetime import date
from pathlib import Path

from lxml import etree

from batch_processor.exceptions import InvalidAccessLogException
from batch_processor.model import AccessEntry, AccessLog

SCHEMA_PATH = Path(__file__).with_name("access-log.xsd")


class AccessLogParser:
    """Turns the bytes of an access-log file into an :class:`AccessLog`.

    The files come from external systems, so they are treated as untrusted input:
    no DTDs or external entities (XXE), no network access, a size limit,
    and every file must match the XSD schema before any value is used.
    """

    def __init__(self, max_file_bytes: int = 10 * 1024 * 1024) -> None:
        self._max_file_bytes = max_file_bytes
        self._schema = etree.XMLSchema(etree.parse(str(SCHEMA_PATH)))
        self._parser = etree.XMLParser(
            resolve_entities=False,  # never expand entities: blocks XXE and "billion laughs"
            no_network=True,         # never download anything referenced in the file
            load_dtd=False,
            dtd_validation=False,
            huge_tree=False,         # keeps lxml's limits against oversized documents
            remove_comments=True,
        )

    def parse(self, content: bytes) -> AccessLog:
        if len(content) > self._max_file_bytes:
            raise InvalidAccessLogException(
                f"File is {len(content)} bytes, the limit is {self._max_file_bytes} bytes"
            )
        try:
            root = etree.fromstring(content, self._parser)
        except etree.XMLSyntaxError as ex:
            raise InvalidAccessLogException(f"Not well-formed XML: {ex}") from ex

        # The format needs no DTD; any DOCTYPE is a red flag (entity tricks), so the file is refused
        if root.getroottree().docinfo.doctype:
            raise InvalidAccessLogException("DOCTYPE declarations are not allowed")

        if not self._schema.validate(root):
            error = self._schema.error_log.last_error
            raise InvalidAccessLogException(f"Does not match access-log.xsd (line {error.line}): {error.message}")

        # Values are safe to convert now: the schema guarantees presence and ranges
        return AccessLog(
            source_system=root.get("sourceSystem"),
            access_date=date.fromisoformat(root.get("date")),
            entries=tuple(
                AccessEntry(document_id=int(entry.get("documentId")), access_count=int(entry.get("accessCount")))
                for entry in root.iterfind("entry")
            ),
        )
