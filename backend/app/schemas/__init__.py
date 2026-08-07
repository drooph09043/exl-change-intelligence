"""Pydantic request/response DTOs for the HTTP layer.

Domain models (`app.domain.models`) are reused as response models wherever the
wire shape already matches `frontend/src/types/api.ts`. DTOs live here only
where the wire shape genuinely differs -- typically because the domain model
exposes a value as a Python ``@property`` or method that Pydantic would not
otherwise serialise (``RiskAssessment.deployment_confidence``,
``RiskFactor.contribution``, ``SchemaDiff.summary_counts()``).

Submodules are imported lazily by the routers; this package only advertises
them so that ``from app.schemas import auth`` reads naturally.
"""

from __future__ import annotations

__all__ = [
    "assets",
    "auth",
    "chat",
    "common",
    "dashboard",
    "deployment",
    "lineage",
    "report",
    "schema",
]
