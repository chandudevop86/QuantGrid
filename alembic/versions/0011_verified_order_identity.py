"""Persist immutable recovery identity without enabling execution."""
from alembic import op

revision = "0011_verified_order_identity"
down_revision = "0010_option_submission_intent"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL required")
    op.execute("""CREATE TABLE option_live_order_fingerprints (
        reservation_id BIGINT PRIMARY KEY REFERENCES option_live_submission_intents(reservation_id),
        correlation_id VARCHAR(30) NOT NULL UNIQUE,
        security_id TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK(quantity > 0),
        limit_price NUMERIC(14,2) NOT NULL CHECK(limit_price > 0)
    )""")


def downgrade():
    raise RuntimeError("Recovery evidence cannot be dropped automatically")
