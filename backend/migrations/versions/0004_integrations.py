"""A business's connected services, one-time sign-in states and the delivery queue."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = ("integrations", "oauth_states", "outbox")


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _ref(name: str, target: str, **more) -> sa.Column:
    return sa.Column(name, sa.Uuid, sa.ForeignKey(target), nullable=False, **more)


def _text(name: str, size: int) -> sa.Column:
    return sa.Column(name, sa.String(size), nullable=False, server_default="")


def upgrade() -> None:
    op.create_table(
        "integrations",
        _ref("workspace_id", "workspaces.id", primary_key=True),
        sa.Column("provider", sa.String(10), primary_key=True),
        sa.Column("sealed", sa.LargeBinary, nullable=False),
        _text("hint", 4),
        _text("account", 120),
        sa.Column("connected", sa.Boolean, nullable=False),
        sa.Column("settings", JSONB, nullable=False),
        _ref("created_by", "users.id"),
        _created(),
        sa.CheckConstraint("provider IN ('notion', 'slack', 'google')", name="integrations_provider"),
    )
    op.create_table(
        "oauth_states",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        _ref("workspace_id", "workspaces.id"),
        _ref("user_id", "users.id"),
        sa.Column("sealed", sa.LargeBinary, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid, primary_key=True),
        _ref("workspace_id", "workspaces.id"),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ref_id", sa.Uuid, nullable=False),
        _ref("task_id", "tasks.id"),
        sa.Column("key", sa.String(80), nullable=False, unique=True),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_try", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        _text("error", 200),
        _text("external_id", 200),
        _text("url", 500),
        _text("extra", 100),
        _created(),
        sa.CheckConstraint(
            "state IN ('pending', 'sending', 'done', 'failed', 'unknown')", name="outbox_state"
        ),
    )
    op.create_index("ix_outbox_due", "outbox", ["state", "next_try"])
    op.create_index("ix_outbox_task_id", "outbox", ["task_id"])

    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {", ".join(TABLES)} TO behest_app;
            END IF;
        END $$
        """  # nosec B608 - the table names are constants in this file
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
