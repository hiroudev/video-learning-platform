"""WSGI entry points for gunicorn: app.wsgi:app (site) and app.wsgi:materials (materials host)."""
from . import create_app, create_material_app
from .config import Settings

_settings = Settings.from_env()
app = create_app(_settings)
materials = create_material_app(_settings)
