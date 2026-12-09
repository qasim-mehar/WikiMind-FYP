"""Compile-lane errors."""

from __future__ import annotations


class CompileError(Exception):
    """Base class for compile-lane failures."""


class ProjectNotFoundError(CompileError):
    pass


class AmbiguousProjectError(CompileError):
    pass


class CompileRunInProgressError(CompileError):
    """Another compile run already holds the project's run guard."""


class ChannelDriftError(CompileError):
    """A re-parse produced different channels for a document with claims."""
