"""HTTP layer: dependency providers and versioned routers.

`app.api.deps` holds the shared FastAPI dependencies; `app.api.v1` assembles the
routers into the single `api_router` that `app.main` mounts at
``settings.api_v1_prefix``.
"""

from __future__ import annotations

__all__ = ["deps", "v1"]
