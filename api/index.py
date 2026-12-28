"""Vercel Python ASGI entrypoint exporting the AXO Starlette application."""

from axo.server import app

__all__ = ["app"]
