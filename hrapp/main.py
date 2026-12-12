"""Punctul de intrare: uvicorn hrapp.main:app (sau python -m hrapp, start.bat, docker compose up)."""
from .web import create_app

app = create_app()
