"""SQLAlchemy ORM models.

Importing this package registers every mapper on `app.db.session.Base.metadata`,
which is what `init_db()` relies on to create the schema.
"""

from __future__ import annotations

from app.db.models.audit import AuditLogRecord
from app.db.models.change_report import ChangeReportRecord
from app.db.models.chat import ChatMessageRecord, ChatSessionRecord
from app.db.models.deployment import DeploymentRecord
from app.db.models.notification import NotificationRecord
from app.db.models.user import User

__all__ = [
    "AuditLogRecord",
    "ChangeReportRecord",
    "ChatMessageRecord",
    "ChatSessionRecord",
    "DeploymentRecord",
    "NotificationRecord",
    "User",
]
