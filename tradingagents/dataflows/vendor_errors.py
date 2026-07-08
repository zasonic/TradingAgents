"""Common exception types shared by all data-vendor implementations.

Any vendor implementation that wants ``route_to_vendor`` to fall back to the
next vendor in the chain must raise (a subclass of) ``VendorDataError``.
Exceptions that do not derive from it propagate to the caller unchanged.
"""


class VendorDataError(Exception):
    """A vendor failed to produce usable data (rate limit, missing
    credentials, provider outage, empty result set, ...). Raising this from a
    vendor implementation triggers fallback to the next configured vendor."""


class MissingAPIKeyError(VendorDataError, ValueError):
    """A vendor's API key is not configured. Subclasses ValueError for
    backward compatibility with callers that caught the previous behavior."""
