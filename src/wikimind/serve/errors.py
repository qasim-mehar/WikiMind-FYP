"""Read-surface errors.

Project *reference* resolution (name or UUID) is owned by the canonical
``wikimind.compile.resolve_project`` helper; ``serve`` delegates to it and
lets its typed ``CompileError`` subclasses surface unchanged.  The classes
here cover failures that happen after a project id is known: a missing row
or a caller-supplied value outside the frozen schema domains.
"""

from __future__ import annotations


class ServeError(Exception):
    """Base class for read-surface failures."""


class NotFoundError(ServeError, LookupError):
    """The requested project row, node slug, or claim id does not exist."""


class InvalidRequestError(ServeError, ValueError):
    """A filter, id, or pagination value is malformed or outside its domain."""
