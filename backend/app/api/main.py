"""FastAPI application entrypoint for the ARGUS API layer.

See docs/api-model.md, "Purpose": this is the first ARGUS layer that
talks to the outside world. It contains no planning, routing, or
simulation logic -- see routes.py for every endpoint handler.
"""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router

app = FastAPI(title="ARGUS API", version="1.0.0")

# Browsers block a frontend on one origin (e.g. Vercel) from calling an API
# on another (e.g. Render) unless the API opts in. Set ARGUS_CORS_ORIGINS to
# a comma-separated list of allowed origins in deployment. The default only
# allows the local Vite dev server (which proxies anyway).
_origins = [
    origin.strip()
    for origin in os.environ.get("ARGUS_CORS_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

app.include_router(router)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Liveness probe for load balancers and hosting platforms."""
    return {"status": "ok"}
