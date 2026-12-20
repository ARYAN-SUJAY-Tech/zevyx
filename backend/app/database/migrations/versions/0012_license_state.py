"""License key and trial start (ADR 0017).

``license_state`` holds exactly one row for the installation. An installation
that already has active agents starts its trial now, so an upgrade never pauses
an agent without the full trial and notice. ``agents.license_priority_at``
records which agents an owner chose to keep running above the limit.
"""

from alembic import op

revision = "0012_license_state"
down_revision = "0011_local_admin_login"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE license_state (
            id SMALLINT NOT NULL PRIMARY KEY,
            trial_started_at TIMESTAMPTZ,
            license_key TEXT,
            license_installed_at TIMESTAMPTZ,
            CONSTRAINT ck_license_state_single_row CHECK (id = 1)
        )
        """
    )
    op.execute(
        """
        INSERT INTO license_state (id, trial_started_at)
        SELECT 1, CASE WHEN EXISTS (SELECT 1 FROM agents WHERE status = 'active')
                       THEN now() END
        """
    )
    op.execute("ALTER TABLE agents ADD COLUMN license_priority_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE agents DROP COLUMN license_priority_at")
    op.execute("DROP TABLE license_state")
