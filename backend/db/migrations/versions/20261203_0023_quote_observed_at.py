"""quote answer stamp (#139)

`market_quotes_latest.observed_at` and `market_quotes_history.observed_at` hold
the observation time of the provider answer that wrote the row: the same value
that answer wrote to `events.status_observed_at`. On a live event a live row is
fillable only when its stamp matches the event's newest observation, so the
check compares one stamp with itself and never mixes the ingest clock with the
provider's answer time.

Existing latest rows are backfilled from the rule they were judged by before
this revision: a row ingested at or after its event's observation was written
by that answer, so it takes that answer's stamp. Every other row stays null,
which on a live event reads as not in the newest answer. History is not
backfilled: its rows are never filled on, and null there reads as unknown.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261203_0023"
down_revision = "20261127_0022"
branch_labels = None
depends_on = None

QUOTE_TABLES = ("market_quotes_latest", "market_quotes_history")


def upgrade() -> None:
    for table in QUOTE_TABLES:
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(
                sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True)
            )
    op.execute(
        "UPDATE market_quotes_latest SET observed_at = ("
        "SELECT events.status_observed_at FROM markets"
        " JOIN events ON events.id = markets.event_id"
        " WHERE markets.id = market_quotes_latest.market_id"
        " AND market_quotes_latest.ingested_at >= events.status_observed_at)"
    )


def downgrade() -> None:
    for table in QUOTE_TABLES:
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column("observed_at")
