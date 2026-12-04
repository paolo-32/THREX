"""Application entry point: `uv run uvicorn threx.main:app --reload`."""

from fastapi import FastAPI

from threx.api.v1 import health


def create_app() -> FastAPI:
    app = FastAPI(title="THREX", version="0.1.0")
    app.include_router(health.router, prefix="/api/v1")
    return app


app = create_app()
