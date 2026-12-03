"""Shared read of the latest quote per book.

Recommendation and watch evaluation ask the same question of the same tables, and
a quote answered differently by the two paths is a quote the system disagrees with
itself about — including on which clock its age comes from.
"""

from datetime import UTC, datetime

from sqlalchemy import RowMapping, select
from sqlalchemy.orm import Session

from backend.app.domain.models import (
    EventLifecycle,
    EventStatus,
    LinePhase,
    MarketType,
    Quote,
)
from backend.app.infrastructure.persistence.schema import (
    events_table,
    market_quotes_latest_table,
    markets_table,
)


def list_latest_quotes(session: Session, event_id: str) -> list[Quote]:
    rows = session.execute(
        select(
            events_table.c.external_id.label("event_id"),
            market_quotes_latest_table.c.sportsbook,
            markets_table.c.market_type,
            markets_table.c.selection,
            market_quotes_latest_table.c.price,
            markets_table.c.line,
            market_quotes_latest_table.c.quoted_at,
            market_quotes_latest_table.c.ingested_at,
            market_quotes_latest_table.c.phase,
            market_quotes_latest_table.c.observed_at,
        )
        .select_from(
            market_quotes_latest_table.join(
                markets_table,
                market_quotes_latest_table.c.market_id == markets_table.c.id,
            ).join(events_table, markets_table.c.event_id == events_table.c.id)
        )
        .where(events_table.c.external_id == event_id)
    )
    return [_row_to_quote(row) for row in rows.mappings().all()]


def read_event_lifecycle(
    session: Session, event_external_id: str, *, lock: bool = False
) -> EventLifecycle | None:
    """The stored event's lifecycle, or None when the event is not stored.

    Read beside the quotes so both paths judge a quote against the same
    observation. `lock` holds the event row until commit (FOR UPDATE); SQLite
    ignores it.
    """
    query = select(
        events_table.c.status,
        events_table.c.starts_at,
        events_table.c.status_observed_at,
    ).where(events_table.c.external_id == event_external_id)
    if lock:
        query = query.with_for_update()
    row = session.execute(query).first()
    if row is None:
        return None
    return EventLifecycle(
        status=EventStatus(row.status),
        starts_at=_as_utc(row.starts_at),
        observed_at=_as_utc(row.status_observed_at),
    )


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; every time this system stores is UTC."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _row_to_quote(row: RowMapping) -> Quote:
    return Quote(
        event_id=row["event_id"],
        sportsbook=row["sportsbook"],
        market_type=MarketType(row["market_type"]),
        selection=row["selection"],
        price=row["price"],
        line=row["line"],
        quoted_at=row["quoted_at"],
        ingested_at=row["ingested_at"],
        phase=LinePhase(row["phase"]),
        observed_at=_as_utc(row["observed_at"]),
    )
