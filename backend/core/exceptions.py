class DataForgeException(Exception):
    """Base exception for DataForge platform."""


class UnsupportedFileFormatError(DataForgeException):
    """Raised when an unsupported file extension or MIME type is provided."""


class FileParsingError(DataForgeException):
    """Raised when CSV, JSON, or XML parsing fails."""


class EmptyDatasetError(DataForgeException):
    """Raised when a dataset contains zero rows or columns."""


class FileSizeExceededError(DataForgeException):
    """Raised when an uploaded file exceeds configured size limits."""


class TransformationError(DataForgeException):
    """Raised when a cleaning or transformation rule fails to execute."""


class ValidationEngineError(DataForgeException):
    """Raised when validation rule configuration is malformed."""