"""Serve the built Web client and API together for local use."""
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .config import settings
from .main import app

# A local preview needs no broker. Respect explicit Redis settings from .env or the shell.
if "redis_url" not in settings.model_fields_set:
    settings.redis_url = ""

dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if not (dist / "index.html").is_file():
    raise RuntimeError(
        "Missing frontend/dist/index.html. Run 'npm ci' and 'npm run build' in frontend/ first."
    )

# HashRouter only needs index.html at /. Existing API and public routes take priority.
app.mount("/", StaticFiles(directory=dist, html=True), name="web")
