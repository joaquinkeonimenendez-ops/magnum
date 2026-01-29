"""Custom exceptions for Magnum."""


class MagnumError(Exception):
    """Base exception for Magnum."""
    pass


class DatabaseError(MagnumError):
    """Database operation failed."""
    pass


class ImportError(MagnumError):
    """CSV import failed."""
    pass


class TemplateError(MagnumError):
    """Template operation failed."""
    pass


class EnrichmentError(MagnumError):
    """Data enrichment failed."""
    pass


class ConfigError(MagnumError):
    """Configuration error."""
    pass


class BusinessTypeNotFoundError(MagnumError):
    """Business type does not exist."""
    pass
