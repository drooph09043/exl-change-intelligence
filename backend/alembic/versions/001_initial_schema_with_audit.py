"""Initial schema creation with production-ready features.

This migration creates the initial database schema for the EXL Change Intelligence
Platform with:
- Soft deletes (deleted_at, deleted_by columns)
- Optimistic locking (version column)
- Proper indexes for performance
- Foreign key constraints

Revision ID: 001
Revises:
Create Date: 2026-08-19 00:00:00.000000

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the initial schema."""
    # User table
    op.create_table(
        "user",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("username", sa.String(128), nullable=False, unique=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("full_name", sa.String(255), nullable=True),
        sa.Column("hashed_password", sa.String(255), nullable=False),
        sa.Column("role", sa.String(32), nullable=False, default="viewer"),
        sa.Column("avatar_color", sa.String(7), nullable=False, default="#0B3D91"),
        sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(32), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, default=1),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_user_username", "username"),
        sa.Index("ix_user_deleted_at", "deleted_at"),
    )

    # Change report table
    op.create_table(
        "change_report",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("from_version", sa.String(32), nullable=False),
        sa.Column("to_version", sa.String(32), nullable=False),
        sa.Column("title", sa.String(512), nullable=True),
        sa.Column("author", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, default="analyzed"),
        sa.Column("diff_json", sa.JSON(), nullable=False),
        sa.Column("impacted_assets_json", sa.JSON(), nullable=False),
        sa.Column("risk_json", sa.JSON(), nullable=False),
        sa.Column("gate_json", sa.JSON(), nullable=False),
        sa.Column("migration_plan_json", sa.JSON(), nullable=True),
        sa.Column("rollback_plan_json", sa.JSON(), nullable=True),
        sa.Column("explanation_json", sa.JSON(), nullable=True),
        sa.Column("lineage_json", sa.JSON(), nullable=True),
        sa.Column("agent_trace_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(32), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, default=1),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_change_report_status", "status"),
        sa.Index("ix_change_report_created_at", "created_at"),
        sa.Index("ix_change_report_deleted_at", "deleted_at"),
    )

    # Deployment table
    op.create_table(
        "deployment",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("report_id", sa.String(32), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("blocking_reasons_json", sa.JSON(), nullable=True),
        sa.Column("conditions_json", sa.JSON(), nullable=True),
        sa.Column("required_approvers_json", sa.JSON(), nullable=True),
        sa.Column("simulation_log_json", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, default="pending"),
        sa.Column("approved_by", sa.String(32), nullable=True),
        sa.Column("rejected_by", sa.String(32), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(32), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, default=1),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["report_id"], ["change_report.id"]),
        sa.Index("ix_deployment_report_id", "report_id"),
        sa.Index("ix_deployment_status", "status"),
        sa.Index("ix_deployment_created_at", "created_at"),
        sa.Index("ix_deployment_deleted_at", "deleted_at"),
    )

    # Audit log table
    op.create_table(
        "audit_log",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("action", sa.String(256), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=True),
        sa.Column("resource_id", sa.String(256), nullable=True),
        sa.Column("detail_json", sa.JSON(), nullable=True),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_audit_log_actor", "actor"),
        sa.Index("ix_audit_log_action", "action"),
        sa.Index("ix_audit_log_resource_type_id", "resource_type", "resource_id"),
        sa.Index("ix_audit_log_created_at", "created_at"),
    )

    # Notification table
    op.create_table(
        "notification",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("recipient", sa.String(256), nullable=False),
        sa.Column("subject", sa.String(512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, default="pending"),
        sa.Column("report_id", sa.String(32), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(32), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_notification_status", "status"),
        sa.Index("ix_notification_report_id", "report_id"),
        sa.Index("ix_notification_created_at", "created_at"),
    )

    # Chat session table
    op.create_table(
        "chat_session",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("report_id", sa.String(32), nullable=True),
        sa.Column("title", sa.String(512), nullable=True),
        sa.Column("messages_json", sa.JSON(), nullable=False, default=[]),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(32), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["report_id"], ["change_report.id"]),
        sa.Index("ix_chat_session_user_id", "user_id"),
        sa.Index("ix_chat_session_report_id", "report_id"),
        sa.Index("ix_chat_session_created_at", "created_at"),
        sa.Index("ix_chat_session_deleted_at", "deleted_at"),
    )


def downgrade() -> None:
    """Drop all tables."""
    op.drop_table("chat_session")
    op.drop_table("notification")
    op.drop_table("audit_log")
    op.drop_table("deployment")
    op.drop_table("change_report")
    op.drop_table("user")
