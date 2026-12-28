"""Commands, proposed actions, tasks, follow-ups and LangGraph's checkpoint tables."""

import sqlalchemy as sa
from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = ("commands", "proposed_actions", "tasks", "followups")
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations")


def _pk() -> sa.Column:
    return sa.Column("id", sa.Uuid, primary_key=True)


def _ref(name: str, target: str, nullable: bool = False, unique: bool = False) -> sa.Column:
    return sa.Column(name, sa.Uuid, sa.ForeignKey(target), nullable=nullable, unique=unique)


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "commands",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("user_id", "users.id"),
        sa.Column("text", sa.String(1000), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("tokens", sa.Integer, nullable=False),
        sa.Column("unclear", JSONB, nullable=False),
        _created(),
    )
    op.create_table(
        "proposed_actions",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("command_id", "commands.id"),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("notes", JSONB, nullable=False),
        _ref("depends_on", "proposed_actions.id", nullable=True),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("command_id", "position"),
        sa.CheckConstraint("state IN ('pending', 'approved', 'rejected')", name="actions_state"),
    )
    op.create_table(
        "tasks",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("team_id", "teams.id"),
        _ref("assignee_id", "users.id", nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("priority", sa.String(10), nullable=False),
        sa.Column("due_date", sa.Date),
        sa.Column("status", sa.String(20), nullable=False),
        _ref("created_by", "users.id"),
        _ref("action_id", "proposed_actions.id", unique=True),
        _created(),
        sa.CheckConstraint("priority IN ('low', 'medium', 'high')", name="tasks_priority"),
    )
    op.create_table(
        "followups",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("task_id", "tasks.id"),
        sa.Column("due_date", sa.Date, nullable=False),
        _ref("created_by", "users.id"),
        _ref("action_id", "proposed_actions.id", unique=True),
        _created(),
    )
    for table in TABLES:
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])
    op.create_index("ix_commands_user_id", "commands", ["user_id"])
    op.create_index("ix_proposed_actions_command_id", "proposed_actions", ["command_id"])
    op.create_index("ix_tasks_team_id", "tasks", ["team_id"])
    op.create_index("ix_followups_task_id", "followups", ["task_id"])

    # LangGraph would normally create its tables while the app runs, which the app's role may not do.
    # CONCURRENTLY is dropped because these tables are new and empty, and it cannot run in a transaction.
    for version, statement in enumerate(PostgresSaver.MIGRATIONS):
        op.execute(statement.replace(" CONCURRENTLY", ""))
        op.execute(f"INSERT INTO checkpoint_migrations (v) VALUES ({int(version)})")  # nosec B608

    grants = ", ".join(TABLES + CHECKPOINT_TABLES)
    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {grants} TO behest_app;
            END IF;
        END $$
        """  # nosec B608 - the table names are constants in this file
    )


def downgrade() -> None:
    for table in CHECKPOINT_TABLES:
        op.execute(f"DROP TABLE {table}")
    for table in reversed(TABLES):
        op.drop_table(table)
