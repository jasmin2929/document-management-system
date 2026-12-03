import unittest
from datetime import date
from pathlib import Path

from batch_processor.exceptions import InvalidAccessLogException
from batch_processor.model import AccessEntry
from batch_processor.parsing.access_log_parser import AccessLogParser

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

VALID = b"""<?xml version="1.0" encoding="UTF-8"?>
<accessLog sourceSystem="partner-portal" date="2026-11-29">
    <entry documentId="5" accessCount="12"/>
    <entry documentId="7" accessCount="0"/>
</accessLog>"""


def access_log(attributes='sourceSystem="portal" date="2026-11-29"', entries='<entry documentId="1" accessCount="1"/>'):
    return f"<accessLog {attributes}>{entries}</accessLog>".encode("utf-8")


class ValidFileTest(unittest.TestCase):
    def setUp(self):
        self.parser = AccessLogParser()

    def test_valid_file_is_parsed(self):
        result = self.parser.parse(VALID)

        self.assertEqual("partner-portal", result.source_system)
        self.assertEqual(date(2026, 11, 29), result.access_date)
        self.assertEqual((AccessEntry(5, 12), AccessEntry(7, 0)), result.entries)

    def test_file_without_entries_is_valid(self):
        self.assertEqual((), self.parser.parse(access_log(entries="")).entries)

    def test_all_shipped_sample_files_are_valid(self):
        samples = sorted(SAMPLES_DIR.glob("*.xml"))
        self.assertGreaterEqual(len(samples), 1)
        for sample in samples:
            with self.subTest(sample=sample.name):
                self.assertTrue(self.parser.parse(sample.read_bytes()).entries)


class InvalidFileTest(unittest.TestCase):
    def setUp(self):
        self.parser = AccessLogParser()

    def assert_rejected(self, content, message):
        with self.assertRaisesRegex(InvalidAccessLogException, message):
            self.parser.parse(content)

    def test_malformed_xml_is_rejected(self):
        self.assert_rejected(b"<accessLog sourceSystem='x' date='2026-11-29'>", "Not well-formed")

    def test_wrong_root_element_is_rejected(self):
        self.assert_rejected(b"<log/>", "access-log.xsd")

    def test_missing_date_is_rejected(self):
        self.assert_rejected(access_log(attributes='sourceSystem="portal"'), "date")

    def test_date_with_time_zone_is_rejected(self):
        self.assert_rejected(access_log(attributes='sourceSystem="portal" date="2026-11-29Z"'), "access-log.xsd")

    def test_impossible_date_is_rejected(self):
        self.assert_rejected(access_log(attributes='sourceSystem="portal" date="2026-02-30"'), "access-log.xsd")

    def test_negative_access_count_is_rejected(self):
        self.assert_rejected(access_log(entries='<entry documentId="1" accessCount="-3"/>'), "access-log.xsd")

    def test_document_id_zero_is_rejected(self):
        self.assert_rejected(access_log(entries='<entry documentId="0" accessCount="1"/>'), "access-log.xsd")

    def test_non_numeric_count_is_rejected(self):
        self.assert_rejected(access_log(entries='<entry documentId="1" accessCount="many"/>'), "access-log.xsd")

    def test_duplicate_document_id_is_rejected(self):
        entries = '<entry documentId="1" accessCount="1"/><entry documentId="1" accessCount="2"/>'
        self.assert_rejected(access_log(entries=entries), "access-log.xsd")

    def test_source_system_with_special_characters_is_rejected(self):
        self.assert_rejected(access_log(attributes='sourceSystem="x\'; DROP TABLE documents;--" date="2026-11-29"'),
                             "access-log.xsd")

    def test_unknown_element_is_rejected(self):
        self.assert_rejected(access_log(entries='<script>alert(1)</script>'), "access-log.xsd")

    def test_file_over_size_limit_is_rejected(self):
        with self.assertRaisesRegex(InvalidAccessLogException, "limit"):
            AccessLogParser(max_file_bytes=1024).parse(b" " * 2000 + VALID)


class XmlAttackTest(unittest.TestCase):
    """Files from external systems are untrusted: classic XML attacks must not work."""

    def setUp(self):
        self.parser = AccessLogParser()

    def test_external_entity_xxe_is_rejected_and_not_resolved(self):
        content = b"""<?xml version="1.0"?>
<!DOCTYPE accessLog [<!ENTITY secret SYSTEM "file:///etc/passwd">]>
<accessLog sourceSystem="&secret;" date="2026-11-29"/>"""
        with self.assertRaises(InvalidAccessLogException) as ctx:
            self.parser.parse(content)
        self.assertNotIn("root:", str(ctx.exception))

    def test_entity_expansion_billion_laughs_is_rejected(self):
        content = b"""<?xml version="1.0"?>
<!DOCTYPE accessLog [
  <!ENTITY a "aaaaaaaaaa">
  <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
  <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">
]>
<accessLog sourceSystem="&c;" date="2026-11-29"/>"""
        with self.assertRaises(InvalidAccessLogException):
            self.parser.parse(content)

    def test_any_doctype_is_rejected(self):
        content = b'<?xml version="1.0"?><!DOCTYPE accessLog><accessLog sourceSystem="p" date="2026-11-29"/>'
        with self.assertRaisesRegex(InvalidAccessLogException, "DOCTYPE"):
            self.parser.parse(content)


if __name__ == "__main__":
    unittest.main()
