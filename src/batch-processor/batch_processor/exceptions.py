class BatchProcessorException(Exception):
    pass


class ConfigurationException(BatchProcessorException):
    """A setting is missing or invalid: the batch cannot start."""


class InvalidAccessLogException(BatchProcessorException):
    """Parsing layer: one file is not a valid access log. Only that file is skipped."""


class PersistenceException(BatchProcessorException):
    """Persistence layer: the database is unreachable or rejected the data."""
