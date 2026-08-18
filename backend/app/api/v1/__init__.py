"""Version 1 API: assembles every router into the single `api_router`.

Two routers are mounted without the global bearer-token dependency because
they are, by contract, unauthenticated: `POST /api/auth/login` (the auth router
also exposes `/me`, which enforces its own `get_current_user` dependency) and
`POST /api/webhooks/github` (a simulated CI push carries no user token). The
SSE stream at `GET /api/events` is mounted the same way for a different reason:
`EventSource` cannot send an `Authorization` header, so that route validates a
token passed as a query parameter itself. Every other router is included with
`Depends(get_current_user)` attached at inclusion time, so individual route
modules do not need to repeat it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.api.v1.routers import (
    assets,
    audit,
    auth,
    change_report,
    chat,
    dashboard,
    deployment,
    events,
    lineage,
    migration,
    notifications,
    rollback,
    schema,
    webhooks,
)

__all__ = ["api_router"]

api_router = APIRouter()

# -- Unauthenticated ---------------------------------------------------------- #
api_router.include_router(auth.router)
api_router.include_router(webhooks.router)
# Authenticates itself: see the module docstring.
api_router.include_router(events.router)

# -- Everything else requires a valid bearer token ---------------------------- #
_protected_routers = (
    dashboard.router,
    schema.router,
    lineage.router,
    change_report.router,
    migration.router,
    rollback.router,
    assets.router,
    deployment.router,
    chat.router,
    notifications.router,
    audit.router,
)
for _router in _protected_routers:
    api_router.include_router(_router, dependencies=[Depends(get_current_user)])
