"""Explain the retired test support import to old callers."""

raise ModuleNotFoundError("flowguard.testing was removed in 4.0. Keep project-specific helpers in your own tests.",
                          name=__name__)
