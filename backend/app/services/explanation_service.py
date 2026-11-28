"""Backward-compatible re-export of ExplanationService.

The canonical implementation lives in:
  app.services.explanation.explanation_service

This module re-exports it so that existing imports like
``from app.services.explanation_service import ExplanationService``
continue to work.
"""

from app.services.explanation.explanation_service import (  # noqa: F401
    ExplanationService,
)

__all__ = ["ExplanationService"]
