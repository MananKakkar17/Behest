"""Commands that change, list and undo tasks, and password reset links.

Undo marks a task or follow-up as cancelled; nothing is deleted.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ADDED = [
    ("commands", sa.Column("asks", postgresql.JSONB)),
    ("proposed_actions", sa.Column("undo", postgresql.JSONB)),
    ("proposed_actions", sa.Column("undone_at", sa.DateTime(timezone=True))),
    ("tasks", sa.Column("cancelled_at", sa.DateTime(timezone=True))),
    ("followups", sa.Column("cancelled_at", sa.DateTime(timezone=True))),
]


def upgrade() -> None:
    for table, column in ADDED:
        op.add_column(table, column)
    op.create_table(
        "password_resets",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_password_resets_user_id", "password_resets", ["user_id"])
    op.create_index("ix_password_resets_workspace_id", "password_resets", ["workspace_id"])
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON password_resets TO behest_app;
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.drop_table("password_resets")
    for table, column in reversed(ADDED):
        op.drop_column(table, column.name)
