"""Custom exceptions for WebsiteSeller."""


class WebsiteSellerError(Exception):
    """Base exception for WebsiteSeller."""
    pass


class DatabaseError(WebsiteSellerError):
    """Database operation failed."""
    pass


class ImportError(WebsiteSellerError):
    """CSV import failed."""
    pass


class TemplateError(WebsiteSellerError):
    """Template operation failed."""
    pass


class EnrichmentError(WebsiteSellerError):
    """Data enrichment failed."""
    pass


class ConfigError(WebsiteSellerError):
    """Configuration error."""
    pass


class BusinessTypeNotFoundError(WebsiteSellerError):
    """Business type does not exist."""
    pass
