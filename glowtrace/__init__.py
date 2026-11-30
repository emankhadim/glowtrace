"""glowtrace — watch your agents think, live."""
from __future__ import annotations

from .tracer import Tracer

__all__ = ["Tracer", "instrument"]
__version__ = "0.4.0"


def instrument(endpoint: str | None = None, service_name: str | None = None, token: str | None = None):
    """Stream OpenTelemetry spans to glowtrace live (span starts too). Needs glowtrace[live]."""
    from .live import instrument as _instrument
    return _instrument(endpoint, service_name, token)
