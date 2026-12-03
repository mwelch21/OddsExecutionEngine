from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import func

metadata = MetaData()

events_table = Table(
    "events",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("external_id", String(length=255), nullable=False, unique=True),
    Column("starts_at", DateTime(timezone=True), nullable=True),
    Column("sport", String(length=64), nullable=True),
    Column("league", String(length=64), nullable=True),
    # Observed from feed presence at ingest (#38): upcoming, live, or ended.
    Column("status", String(length=16), nullable=False, server_default="upcoming"),
    # When the provider data behind `status` was current. A status write older
    # than this is skipped, so late-landing pulls cannot undo a newer one.
    Column("status_observed_at", DateTime(timezone=True), nullable=True),
    Column("provider", String(length=32), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("status IN ('upcoming', 'live', 'ended')", name="ck_events_status"),
)

event_participants_table = Table(
    "event_participants",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_id", String(length=36), ForeignKey("events.id"), nullable=False),
    Column("participant_name", String(length=128), nullable=False),
    Column("role", String(length=32), nullable=False),
    Column("side", String(length=16), nullable=True),
    Column("sort_order", Integer, nullable=False, server_default="0"),
)

markets_table = Table(
    "markets",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_id", String(length=36), ForeignKey("events.id"), nullable=False),
    Column("market_type", String(length=32), nullable=False),
    Column("selection", String(length=64), nullable=False),
    Column("line", Float, nullable=True),
    Column("line_key", String(length=64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint(
        "event_id",
        "market_type",
        "selection",
        "line_key",
        name="uq_markets_identity",
    ),
)

market_quotes_latest_table = Table(
    "market_quotes_latest",
    metadata,
    Column("market_id", String(length=36), ForeignKey("markets.id"), primary_key=True),
    Column("sportsbook", String(length=64), primary_key=True),
    Column("price", Integer, nullable=False),
    Column("ingested_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The book's own line-movement time. NULL means the provider does not expose one,
    # which reads as unknown age — never as freshly moved.
    Column("quoted_at", DateTime(timezone=True), nullable=True),
    # Pulled pre-game or while the event was live (#38). Not a clock: both times
    # above keep their meaning across kickoff.
    Column("phase", String(length=16), nullable=False, server_default="pre_game"),
    # The observation time of the provider answer that wrote this row, equal to
    # what that answer wrote to `events.status_observed_at` (#139). A live row
    # whose stamp is older than its event's is one the newest answer dropped.
    Column("observed_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("phase IN ('pre_game', 'live')", name="ck_market_quotes_latest_phase"),
)

market_quotes_history_table = Table(
    "market_quotes_history",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("market_id", String(length=36), ForeignKey("markets.id"), nullable=False),
    Column("sportsbook", String(length=64), nullable=False),
    Column("price", Integer, nullable=False),
    Column("ingested_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("quoted_at", DateTime(timezone=True), nullable=True),
    Column("phase", String(length=16), nullable=False, server_default="pre_game"),
    Column("observed_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("phase IN ('pre_game', 'live')", name="ck_market_quotes_history_phase"),
)

order_intents_table = Table(
    "order_intents",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_external_id", String(length=255), nullable=False),
    Column("market_type", String(length=32), nullable=False),
    Column("selection", String(length=64), nullable=False),
    Column("line", Float, nullable=True),
    Column("target_price", Integer, nullable=False),
    Column("submitted_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

execution_recommendations_table = Table(
    "execution_recommendations",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("order_intent_id", String(length=36), ForeignKey("order_intents.id"), nullable=False),
    Column("fillable", Boolean, nullable=False),
    Column("matched_quote_count", Integer, nullable=False),
    Column("best_quote", JSON, nullable=True),
    Column("nearest_miss", JSON, nullable=True),
    Column("ranked_quotes", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

watch_intents_table = Table(
    "watch_intents",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_external_id", String(length=255), nullable=False),
    Column("market_type", String(length=32), nullable=False),
    Column("selection", String(length=64), nullable=False),
    Column("line", Float, nullable=True),
    Column("target_price", Integer, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=True),
    Column("status", String(length=16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # No server default: `WatchWindowPolicy` is the only place a default lives (ADR-017).
    Column("watch_window", String(length=16), nullable=False),
    Column("expired_reason", String(length=32), nullable=True),
    CheckConstraint(
        "watch_window IN ('pre_game', 'live', 'full_game')",
        name="ck_watch_intents_watch_window",
    ),
    CheckConstraint(
        "expired_reason IN ('ttl', 'event_started', 'event_ended', 'event_cancelled')",
        name="ck_watch_intents_expired_reason",
    ),
    # An expired watch always says why; no other watch carries a reason.
    CheckConstraint(
        "(status = 'expired' AND expired_reason IS NOT NULL)"
        " OR (status <> 'expired' AND expired_reason IS NULL)",
        name="ck_watch_intents_expired_reason_status",
    ),
)

opportunities_table = Table(
    "opportunities",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column(
        "watch_intent_id",
        String(length=36),
        ForeignKey("watch_intents.id"),
        nullable=False,
    ),
    Column("event_external_id", String(length=255), nullable=False),
    Column("market_id", String(length=36), ForeignKey("markets.id"), nullable=False),
    Column("best_sportsbook", String(length=64), nullable=False),
    Column("best_price", Integer, nullable=False),
    Column("matching_quotes", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("phase", String(length=16), nullable=False, server_default="pre_game"),
    CheckConstraint("phase IN ('pre_game', 'live')", name="ck_opportunities_phase"),
    # A watch names exactly one market and is terminal once it fires, so it can
    # produce at most one opportunity, ever.
    UniqueConstraint("watch_intent_id", name="uq_opportunities_watch_intent"),
)

workflow_events_table = Table(
    "workflow_events",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_type", String(length=128), nullable=False),
    Column("aggregate_id", String(length=36), nullable=False),
    Column("workflow_id", String(length=36), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# The public outbox (ADR-014, ADR-015). Each row is one CloudEvents envelope, written
# in the same transaction as the domain change it describes. `dispatched_at` is set by
# the notifier once fan-out into deliveries is complete; Python never sets it.
public_events_table = Table(
    "public_events",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("type", String(length=128), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("dispatched_at", DateTime(timezone=True), nullable=True),
)

# Where public events are delivered (ADR-015). `config` holds channel secrets such as
# the Web Push `auth` key and is never returned by the API. Rows are soft-disabled,
# never deleted.
destinations_table = Table(
    "destinations",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("channel", String(length=32), nullable=False),
    Column("label", String(length=128), nullable=False),
    Column("address", Text, nullable=False),
    Column("config", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_delivered_at", DateTime(timezone=True), nullable=True),
    Column("disabled_at", DateTime(timezone=True), nullable=True),
    Column("disabled_reason", String(length=32), nullable=True),
    UniqueConstraint("channel", "address", name="uq_destinations_channel_address"),
)

# One public event going to one destination (ADR-015). Only the Go notifier writes
# here; the API reads it for status. Alembic still owns the schema (ADR-013).
deliveries_table = Table(
    "deliveries",
    metadata,
    Column("id", String(length=36), primary_key=True),
    Column("event_id", String(length=36), ForeignKey("public_events.id"), nullable=False),
    Column(
        "destination_id", String(length=36), ForeignKey("destinations.id"), nullable=False
    ),
    Column("status", String(length=16), nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("locked_until", DateTime(timezone=True), nullable=True),
    Column("claim_token", String(length=36), nullable=True),
    Column("delivered_at", DateTime(timezone=True), nullable=True),
    Column("last_error", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # When the delivery reached delivered, failed, expired or gone; null while pending.
    Column("ended_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("event_id", "destination_id", name="uq_deliveries_event_destination"),
)

# Auto-Refresh (ADR-016). A single row, pinned by `id = 1`, holding the operator's
# switch exactly as last set, plus the worker's most recent refresh outcome. The row
# may be absent (a fresh or truncated database): readers treat that as the defaults.
auto_refresh_settings_table = Table(
    "auto_refresh_settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("enabled", Boolean, nullable=False, server_default="false"),
    Column("interval_minutes", Integer, nullable=False, server_default="5"),
    # The cooldown of a sport with a candidate watch on a live event (#128).
    Column("live_interval_minutes", Integer, nullable=False, server_default="5"),
    Column("quota_floor", Integer, nullable=True),
    # The sport focus (#132): catalog sport keys, sorted and de-duplicated; empty
    # means no focus. `text[]` on Postgres, JSON on SQLite (local smoke only); the
    # migration sets the empty default per dialect.
    Column("sport_focus", postgresql.ARRAY(Text).with_variant(JSON, "sqlite"), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("id = 1", name="ck_auto_refresh_settings_single_row"),
    CheckConstraint(
        "interval_minutes BETWEEN 1 AND 60", name="ck_auto_refresh_settings_interval"
    ),
    CheckConstraint(
        "live_interval_minutes BETWEEN 1 AND 60",
        name="ck_auto_refresh_settings_live_interval",
    ),
)

# The allowed-books filter (#136): sportsbook names quotes must come from to be
# shown, ranked or evaluated. Empty means all books. One global row for now; it
# gains a user key when the setting moves per user after auth (#14). `text[]` on
# Postgres, JSON on SQLite (local smoke only).
book_filter_settings_table = Table(
    "book_filter_settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("sportsbooks", postgresql.ARRAY(Text).with_variant(JSON, "sqlite"), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("id = 1", name="ck_book_filter_settings_single_row"),
)

# When each provider sport key was last pulled sport-wide, manual or automatic. The
# Auto-Refresh cooldown is derived from it; a per-event refresh does not touch it.
# One row per upstream call (ADR-016). Ordered by id: rows are written under a lock,
# so insertion order is observation order.
quota_observations_table = Table(
    "quota_observations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("remaining", Integer, nullable=True),
    Column("used", Integer, nullable=True),
    Column("source", String(length=16), nullable=False),
    Column("out_of_credits", Boolean, nullable=False, server_default="false"),
    Column("observed_at", DateTime(timezone=True), nullable=False, index=True),
    # What the call was and what it spent (#104); null on rows from before they were kept.
    Column("call_kind", String(length=16), nullable=True),
    Column("sport_key", String(length=64), nullable=True),
    Column("event_id", String(length=255), nullable=True),
    Column("credits_spent", Integer, nullable=True),
    # How the call ended (#121); null on rows from before it was kept, read as Unknown.
    Column("call_outcome", String(length=16), nullable=True),
    CheckConstraint("source IN ('headers', 'local')", name="ck_quota_observations_source"),
    CheckConstraint(
        "call_kind IS NULL OR call_kind IN ('sport', 'event', 'balance_check')",
        name="ck_quota_observations_call_kind",
    ),
    CheckConstraint(
        "call_outcome IS NULL OR call_outcome IN ('answered', 'out_of_credits',"
        " 'network_error', 'server_error', 'auth_failure', 'rate_limited',"
        " 'invalid_response', 'client_error')",
        name="ck_quota_observations_call_outcome",
    ),
)

sport_refreshes_table = Table(
    "sport_refreshes",
    metadata,
    Column("sport_key", String(length=64), primary_key=True),
    Column("last_refreshed_at", DateTime(timezone=True), nullable=False),
)

# The refresh log (#96): one append-only row per refresh, manual or Auto-Refresh,
# whatever its outcome. Written only by quote ingestion. Ordered by id within a
# start time, so paging is stable.
refresh_records_table = Table(
    "refresh_records",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scope", String(length=16), nullable=False),
    Column("sport_key", String(length=64), nullable=False),
    Column("event_id", String(length=255), nullable=True),
    Column("trigger", String(length=16), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, index=True),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    Column("outcome", String(length=16), nullable=False),
    Column("error_code", String(length=32), nullable=True),
    Column("error", Text, nullable=True),
    Column("events_refreshed", Integer, nullable=False, server_default="0"),
    # The upstream call this refresh used; coalesced refreshes share one (#104).
    Column(
        "quota_observation_id",
        Integer,
        ForeignKey("quota_observations.id", ondelete="SET NULL"),
        nullable=True,
    ),
    CheckConstraint("scope IN ('sport', 'event')", name="ck_refresh_records_scope"),
    CheckConstraint("trigger IN ('manual', 'auto')", name="ck_refresh_records_trigger"),
    CheckConstraint(
        "outcome IN ('succeeded', 'failed', 'refused')", name="ck_refresh_records_outcome"
    ),
    CheckConstraint(
        "(scope = 'sport') = (event_id IS NULL)", name="ck_refresh_records_event_scope"
    ),
    CheckConstraint(
        "error_code IS NULL OR error_code IN ('UPSTREAM_HTTP', 'UPSTREAM_TIMEOUT', "
        "'OUT_OF_USAGE_CREDITS', 'INVALID_RESPONSE', 'INTERNAL')",
        name="ck_refresh_records_error_code",
    ),
)
