"""Production server for Windows (gunicorn does not run on Windows):  python scripts/serve_windows.py"""
import os

from waitress import serve

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
from config.wsgi import application  # noqa: E402

if __name__ == "__main__":
    serve(application, host="127.0.0.1", port=int(os.getenv("PORT", "8000")), threads=8)
