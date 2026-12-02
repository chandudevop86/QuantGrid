"""Persist one irreversible submission claim per reservation."""
from alembic import op

revision = "0010_option_submission_intent"
down_revision = "0009_option_live_reservations"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL required")
    op.execute("""CREATE TABLE option_live_submission_intents (
    reservation_id BIGINT PRIMARY KEY REFERENCES option_live_pg_reservations(id),
    submission_id UUID NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
)""")


def downgrade():
    raise RuntimeError("Submission evidence cannot be dropped automatically")
