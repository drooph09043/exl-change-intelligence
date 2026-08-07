"""Demo data seeding for the EXL Change Intelligence Platform.

`seed_demo_data` (see `app.db.seed.demo_seed`) is the single entry point,
called from `app.services.bootstrap.bootstrap_platform` on every process
start; it is safe to import and call repeatedly.
"""

from __future__ import annotations

from app.db.seed.demo_seed import seed_demo_data

__all__ = ["seed_demo_data"]
