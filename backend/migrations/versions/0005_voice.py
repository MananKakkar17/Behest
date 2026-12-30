"""Counts voice recordings, for the daily limits. No audio and no words are stored."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voice_uses",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("seconds", sa.Integer, nullable=False),
        sa.Column("uses_server_key", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_voice_uses_created_at", "voice_uses", ["created_at"])
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT SELECT, INSERT ON voice_uses TO behest_app;
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.drop_table("voice_uses")
