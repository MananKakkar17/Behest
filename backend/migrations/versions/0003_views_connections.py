"""Task money fields, a workspace's own model key and tokens for a customer's own agent."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NEW_TABLES = ("workspace_keys", "agent_tokens")


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.add_column("tasks", sa.Column("amount", sa.Numeric(12, 2)))
    op.add_column("tasks", sa.Column("vendor", sa.String(120), nullable=False, server_default=""))
    op.add_column("tasks", sa.Column("for_finance", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column(
        "tasks", sa.Column("payment_status", sa.String(10), nullable=False, server_default="unpaid")
    )
    op.add_column("tasks", sa.Column("notes", sa.String(2000), nullable=False, server_default=""))
    op.create_check_constraint("tasks_status", "tasks", "status IN ('open', 'in_progress', 'done')")
    op.create_check_constraint("tasks_payment", "tasks", "payment_status IN ('unpaid', 'paid')")
    op.create_check_constraint("tasks_amount", "tasks", "amount >= 0")

    op.add_column("commands", sa.Column("source", sa.String(60), nullable=False, server_default=""))
    op.add_column(
        "commands", sa.Column("uses_server_key", sa.Boolean, nullable=False, server_default=sa.true())
    )

    op.create_table(
        "workspace_keys",
        sa.Column("workspace_id", sa.Uuid, sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("encrypted", sa.LargeBinary, nullable=False),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("created_by", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        _created(),
    )
    op.create_table(
        "agent_tokens",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("workspace_id", sa.Uuid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("last4", sa.String(4), nullable=False),
        _created(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_agent_tokens_workspace_id", "agent_tokens", ["workspace_id"])

    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {", ".join(NEW_TABLES)} TO behest_app;
            END IF;
        END $$
        """  # nosec B608 - the table names are constants in this file
    )


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
    op.drop_column("commands", "uses_server_key")
    op.drop_column("commands", "source")
    for constraint in ("tasks_status", "tasks_payment", "tasks_amount"):
        op.drop_constraint(constraint, "tasks")
    for column in ("notes", "payment_status", "for_finance", "vendor", "amount"):
        op.drop_column("tasks", column)
