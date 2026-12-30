"""Two-step login, and deleting a business's or a person's data.

The activity record stays append only for the application. It can be touched in just two ways, both
through functions that run as the database owner and refuse unless the data is already gone:

- erase_audit: removes the rows of a business that no longer exists;
- redact_audit: blanks an email address that no account holds any more.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("totp_enabled", sa.Boolean, server_default=sa.false(), nullable=False))
    op.add_column("users", sa.Column("totp_sealed", sa.LargeBinary))
    op.add_column("users", sa.Column("totp_last_step", sa.BigInteger, server_default="0", nullable=False))
    op.add_column("users", sa.Column("backup_codes", postgresql.JSONB, server_default="[]", nullable=False))
    op.create_table(
        "spent_quota",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_spent_quota_created_at", "spent_quota", ["created_at"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_LEVEL = 'ROW' AND current_setting('behest.erasing', true) = 'on' THEN
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'audit_log is append only';
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION erase_audit(gone uuid) RETURNS void LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM workspaces WHERE id = gone) THEN
                RAISE EXCEPTION 'that workspace still exists';
            END IF;
            PERFORM set_config('behest.erasing', 'on', true);
            DELETE FROM audit_log WHERE workspace_id = gone;
            PERFORM set_config('behest.erasing', '', true);
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION redact_audit(gone text) RETURNS void LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM users WHERE email = gone) THEN
                RAISE EXCEPTION 'that email still has an account';
            END IF;
            PERFORM set_config('behest.erasing', 'on', true);
            UPDATE audit_log SET target = '' WHERE target = gone;
            PERFORM set_config('behest.erasing', '', true);
        END $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION erase_audit(uuid), redact_audit(text) FROM PUBLIC")
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'behest_app') THEN
                GRANT EXECUTE ON FUNCTION erase_audit(uuid), redact_audit(text) TO behest_app;
                GRANT SELECT, INSERT, DELETE ON spent_quota TO behest_app;
                GRANT DELETE ON voice_uses TO behest_app;
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION erase_audit(uuid)")
    op.execute("DROP FUNCTION redact_audit(text)")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append only';
        END $$
        """
    )
    op.drop_table("spent_quota")
    for column in ("backup_codes", "totp_last_step", "totp_sealed", "totp_enabled"):
        op.drop_column("users", column)
