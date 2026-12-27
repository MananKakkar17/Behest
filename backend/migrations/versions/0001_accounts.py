"""Accounts: workspaces, teams, users, sessions, invites, sign-in attempts and the audit log."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = ("workspaces", "teams", "users", "sessions", "invites", "login_attempts")


def _pk() -> sa.Column:
    return sa.Column("id", sa.Uuid, primary_key=True)


def _big_pk() -> sa.Column:
    return sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True)


def _ref(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Uuid, sa.ForeignKey(target), nullable=nullable)


def _time(name: str, default: bool = False, nullable: bool = False) -> sa.Column:
    server_default = sa.func.now() if default else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=server_default, nullable=nullable)


def _text(name: str, length: int) -> sa.Column:
    return sa.Column(name, sa.String(length), nullable=False)


def upgrade() -> None:
    op.create_table("workspaces", _pk(), _text("name", 80), _text("timezone", 64), _time("created_at", True))
    op.create_table(
        "teams",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _text("name", 40),
        sa.UniqueConstraint("workspace_id", "name"),
    )
    op.create_table(
        "users",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("team_id", "teams.id", nullable=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        _text("name", 80),
        _text("password_hash", 200),
        _text("role", 20),
        sa.Column("is_active", sa.Boolean, nullable=False),
        _time("created_at", True),
        sa.CheckConstraint("role IN ('founder','team_lead','member','finance')", name="users_role"),
    )
    op.create_table(
        "sessions",
        _pk(),
        _ref("user_id", "users.id"),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _text("csrf_token", 64),
        _time("created_at", True),
        _time("last_seen_at", True),
        _time("expires_at"),
    )
    op.create_table(
        "invites",
        _pk(),
        _ref("workspace_id", "workspaces.id"),
        _ref("team_id", "teams.id", nullable=True),
        _text("email", 254),
        _text("role", 20),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _ref("created_by", "users.id"),
        _time("created_at", True),
        _time("expires_at"),
        _time("used_at", nullable=True),
        sa.CheckConstraint("role IN ('team_lead','member','finance')", name="invites_role"),
    )
    op.create_table(
        "login_attempts", _big_pk(), _text("email", 254), _text("ip", 64), _time("created_at", True)
    )
    op.create_table(
        "audit_log",
        _big_pk(),
        sa.Column("workspace_id", sa.Uuid, nullable=False),
        sa.Column("actor_id", sa.Uuid),
        _text("action", 60),
        _text("target", 254),
        sa.Column("detail", postgresql.JSONB, nullable=False),
        _time("created_at", True),
    )
    for table, column in (
        ("teams", "workspace_id"),
        ("users", "workspace_id"),
        ("sessions", "user_id"),
        ("invites", "workspace_id"),
        ("login_attempts", "email"),
        ("audit_log", "workspace_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])

    op.execute(
        """
        CREATE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append only';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only()"
    )
    # Least privilege: the app's role can read and write rows, but cannot change tables or history.
    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT USAGE ON SCHEMA public TO behest_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON {", ".join(TABLES)} TO behest_app;
                GRANT SELECT, INSERT ON audit_log TO behest_app;
            END IF;
        END $$
        """  # nosec B608 - the table names are a constant in this file
    )


def downgrade() -> None:
    op.drop_table("audit_log")
    op.execute("DROP FUNCTION audit_log_is_append_only()")
    for table in reversed(TABLES):
        op.drop_table(table)
