"""Errors raised while preparing or retrieving HMDA schema context."""


class SchemaRetrievalError(RuntimeError):
    """Raised when schema context cannot be built safely."""
