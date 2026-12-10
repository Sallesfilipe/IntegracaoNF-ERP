"""WSGI entry point for gunicorn: `gunicorn nfe_bridge.wsgi:app`."""

from .__main__ import build_service
from .config import Settings
from .web import create_app

_settings = Settings.load()
app = create_app(build_service(_settings), secret_key=_settings.secret_key)
