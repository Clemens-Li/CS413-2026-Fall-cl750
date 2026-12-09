"""Password-authenticated, SQLite-backed LAMBDA-studio database service."""

from .app import create_app

__all__ = ["create_app"]
