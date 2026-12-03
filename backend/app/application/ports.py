from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol, Self

from backend.app.domain.auto_refresh import (
    AutoRefreshOutcome,
    AutoRefreshSettings,
    WatchedEvent,
)
from backend.app.domain.base import DomainModel
from backend.app.domain.book_filter import ALL_BOOKS, BookFilter
from backend.app.domain.credits import BurnRow, RemainingReading
from backend.app.domain.deliveries import DeliveryFilter, DeliveryStatus, StoredDelivery
from backend.app.domain.destinations import Destination, DisabledReason, WebPushKeys
from backend.app.domain.events import WorkflowEvent
from backend.app.domain.models import (
    EventFilter,
    EventInfo,
    EventLifecycle,
    EventObservation,
    EventSport,
    EventStatus,
    EventSummary,
    ExecutionRecommendation,
    ExpiredReason,
    MarketQuotes,
    MarketType,
    Opportunity,
    OrderIntent,
    ProviderFetchReport,
    Quote,
    QuoteRefreshPersistenceResult,
    SupportedSport,
    WatchIntent,
    WatchStatus,
    WatchWindow,
)
from backend.app.domain.public_events import OpportunityEventContext, PublicEvent
from backend.app.domain.quota import QuotaObservation, QuotaReading
from backend.app.domain.refresh_records import RefreshRecord, RefreshRecordFilter
from backend.app.domain.system_status import (
    LastSuccessfulRefresh,
    PendingDeliveries,
    ProviderAnswer,
)


class RecommendationUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def create_order_intent(self, intent: OrderIntent) -> str: ...

    def get_event_lifecycle(self, event_external_id: str) -> EventLifecycle | None: ...

    def list_quotes(self, event_id: str) -> list[Quote]: ...

    def create_execution_recommendation(
        self,
        order_intent_id: str,
        recommendation: ExecutionRecommendation,
    ) -> str: ...

    def stage_event(self, event: WorkflowEvent) -> None: ...

    @property
    def committed_events(self) -> tuple[WorkflowEvent, ...]: ...


class RecommendationUnitOfWorkFactory(Protocol):
    def __call__(self) -> RecommendationUnitOfWork: ...


class WorkflowEventPublisher(Protocol):
    def publish(self, events: tuple[WorkflowEvent, ...]) -> None: ...


class QuoteIngestionProvider(Protocol):
    def list_quotes(
        self, event_id: str, sport: str
    ) -> tuple[list[Quote], ProviderFetchReport]: ...

    def list_quotes_for_sport(
        self, sport: str
    ) -> tuple[dict[str, list[Quote]], ProviderFetchReport]: ...

    def get_event_info(self, event_id: str) -> EventInfo | None: ...

    def list_supported_sports(self) -> list[SupportedSport]: ...

    def check_quota(self) -> None:
        """A free upstream balance check; its reading goes to the quota recorder."""
        ...


class SportCatalog(Protocol):
    """The sport keys a refresh may name, each with its stored sport and league
    (`GET /api/v1/sports`). Local: reading it never calls the provider."""

    def list_supported_sports(self) -> list[SupportedSport]: ...


class QuotaRecorder(Protocol):
    """Receives the quota of every upstream call, served or refused (ADR-016).

    Returns the recorded observation's id, so the refresh that made the call can
    link to it; None when nothing was stored.
    """

    def record(self, reading: QuotaReading) -> int | None: ...


class QuotaUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def lock(self) -> None:
        """Held until commit: one recorder at a time sees the previous observation."""
        ...

    def latest_observation(self) -> QuotaObservation | None: ...

    def add_observation(self, observation: QuotaObservation) -> int: ...

    def configured_floor(self) -> int | None: ...

    def stage_public_event(self, event: PublicEvent[DomainModel]) -> None: ...


class QuotaUnitOfWorkFactory(Protocol):
    def __call__(self) -> QuotaUnitOfWork: ...


class RefreshRecorder(Protocol):
    """Appends one refresh record in its own short transaction (#96).

    Called after ingestion settles, so a failed refresh is still recorded. A raise
    here is logged by the caller and never fails the refresh.
    """

    def record(self, record: RefreshRecord) -> None: ...


class QuoteIngestionUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def persist_quotes(
        self,
        event_id: str,
        quotes: list[Quote],
        event_metadata: dict[str, object] | None = None,
        observation: EventObservation | None = None,
    ) -> QuoteRefreshPersistenceResult:
        """Store the quotes with the phase each carries, and the observation.

        The observation is skipped when the stored one is newer.
        """
        ...

    def get_event_sport(self, event_id: str) -> EventSport | None: ...

    def get_event_starts_at(self, event_id: str) -> datetime | None: ...

    def list_event_starts(
        self, sport: str, league: str | None
    ) -> dict[str, datetime | None]:
        """Start time of each stored event of one sport, by external id. Ended ones
        are included, so a newer absence still advances their observation time."""
        ...

    def set_event_status(
        self, event_ids: list[str], status: EventStatus, observed_at: datetime
    ) -> list[str]:
        """Skips each event whose stored observation is newer than `observed_at`.

        Returns the events it wrote.
        """
        ...

    def get_event_lifecycles(self, event_ids: list[str]) -> dict[str, EventLifecycle]:
        """The stored status and start of each named event that exists."""
        ...

    def list_active_watch_intents(self, event_ids: list[str]) -> list[WatchIntent]:
        """Stored-active watches on the named events."""
        ...

    def expire_watch_intents(self, reasons: dict[str, ExpiredReason]) -> list[WatchIntent]:
        """Expire each still-active watch with its reason, in this transaction."""
        ...

    def record_sport_refreshed(self, sport_key: str, refreshed_at: datetime) -> None: ...

    def stage_event(self, event: WorkflowEvent) -> None: ...

    @property
    def committed_events(self) -> tuple[WorkflowEvent, ...]: ...


class QuoteIngestionUnitOfWorkFactory(Protocol):
    def __call__(self) -> QuoteIngestionUnitOfWork: ...


class AutoRefreshUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def get_settings(self) -> AutoRefreshSettings: ...

    def save_settings(self, settings: AutoRefreshSettings) -> AutoRefreshSettings: ...

    def get_last_outcome(self) -> AutoRefreshOutcome | None:
        """The newest Auto-Refresh refresh record, in the status endpoint's shape."""
        ...

    def list_watched_events(self, now: datetime) -> list[WatchedEvent]:
        """Active, unexpired watches on events with a stored sport that has not
        ended. A pre-filter; the candidate engine decides."""
        ...

    def get_sport_refresh_times(self) -> dict[str, datetime]: ...


class AutoRefreshUnitOfWorkFactory(Protocol):
    def __call__(self) -> AutoRefreshUnitOfWork: ...


class AutoRefreshCycleLock(Protocol):
    """At most one refresh cycle at a time, however many workers run.

    The context yields False when another holder has it; the caller skips the cycle.
    """

    def hold(self) -> AbstractContextManager[bool]: ...


class WatchIntentUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def create_watch_intent(
        self,
        event_id: str,
        market_type: MarketType,
        selection: str,
        target_price: int,
        line: float | None,
        window: WatchWindow,
        expires_at: datetime | None = None,
    ) -> WatchIntent: ...

    def cancel_watch_intent(self, watch_intent_id: str) -> WatchIntent:
        """Cancel only an active watch, atomically; return the watch as it stands.

        Raises ValueError when no such watch exists.
        """
        ...

    def trigger_watch_intents(self, watch_intent_ids: list[str]) -> list[WatchIntent]:
        """Move each still-active watch to `triggered`; return only those moved."""
        ...

    def expire_watch_intents(self, reasons: dict[str, ExpiredReason]) -> list[WatchIntent]:
        """Expire each still-active watch with its reason; return the ones expired."""
        ...

    def get_watch_intent(self, watch_intent_id: str) -> WatchIntent | None: ...

    def list_watch_intents(
        self,
        event_id: str | None = None,
        status: WatchStatus | None = None,
    ) -> list[WatchIntent]: ...

    def list_active_watch_intents(
        self, event_id: str | None = None
    ) -> list[WatchIntent]: ...

    def list_quotes(self, event_id: str) -> list[Quote]: ...

    def get_market_id_lookup(
        self, event_id: str
    ) -> dict[tuple[str, str, str, float | None], str]: ...

    def create_opportunities(
        self, opportunities: list[Opportunity]
    ) -> list[Opportunity]: ...

    def list_opportunities(
        self, event_id: str | None = None
    ) -> list[Opportunity]: ...

    def get_opportunity(self, opportunity_id: str) -> Opportunity | None: ...

    def get_latest_quote_times(
        self, opportunities: list[Opportunity]
    ) -> list[tuple[Opportunity, datetime | None]]: ...

    def get_event_lifecycle(self, event_external_id: str) -> EventLifecycle | None:
        """Observed status and start time; None when the event was never stored."""
        ...

    def lock_event_lifecycle(self, event_external_id: str) -> EventLifecycle | None:
        """As `get_event_lifecycle`, holding the event row locked until commit.

        Serializes a watch write against ingestion's status write and expiry scan.
        """
        ...

    def get_opportunity_event_context(
        self, opportunity: Opportunity
    ) -> OpportunityEventContext: ...

    def stage_event(self, event: WorkflowEvent) -> None: ...

    def stage_public_event(self, event: PublicEvent[DomainModel]) -> None: ...

    @property
    def committed_events(self) -> tuple[WorkflowEvent, ...]: ...


class WatchIntentUnitOfWorkFactory(Protocol):
    def __call__(self) -> WatchIntentUnitOfWork: ...


class EventReadUnitOfWork(Protocol):
    """Read-only access to stored events. Browsing never writes."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def count_events(self, event_filter: EventFilter, now: datetime) -> int: ...

    def list_events(
        self,
        event_filter: EventFilter,
        now: datetime,
        limit: int,
        offset: int,
        book_filter: BookFilter = ALL_BOOKS,
    ) -> list[EventSummary]:
        """Each event's quote freshness counts only books `book_filter` admits."""
        ...

    def get_event(
        self, event_id: str, book_filter: BookFilter = ALL_BOOKS
    ) -> EventSummary | None: ...

    def list_market_quotes(self, event_id: str) -> list[MarketQuotes]: ...


class EventReadUnitOfWorkFactory(Protocol):
    def __call__(self) -> EventReadUnitOfWork: ...


class DeliveryReadUnitOfWork(Protocol):
    """Read-only access to the delivery log. The notifier is the only writer."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def count_deliveries(self, delivery_filter: DeliveryFilter) -> int: ...

    def list_deliveries(
        self, delivery_filter: DeliveryFilter, limit: int, offset: int
    ) -> list[StoredDelivery]: ...


class DeliveryReadUnitOfWorkFactory(Protocol):
    def __call__(self) -> DeliveryReadUnitOfWork: ...


class SystemStatusReadUnitOfWork(Protocol):
    """Reads behind component status and operational metrics (#106). DB-only: the
    provider's state comes from stored refreshes, never a live probe."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def database_reachable(self) -> bool:
        """`SELECT 1` answered. False, never an error, when it did not."""
        ...

    def notifier_listener_count(self) -> int | None:
        """Open `notifier-listener` connections; None when that cannot be read."""
        ...

    def newest_provider_answer(self) -> ProviderAnswer | None: ...

    def last_successful_refresh(self) -> LastSuccessfulRefresh | None: ...

    def latest_quota_observation(self) -> QuotaObservation | None: ...

    def configured_quota_floor(self) -> int | None: ...

    def delivery_counts_since(self, since: datetime) -> dict[DeliveryStatus, int]: ...

    def pending_deliveries(self) -> PendingDeliveries: ...


class SystemStatusReadUnitOfWorkFactory(Protocol):
    def __call__(self) -> SystemStatusReadUnitOfWork: ...


class DestinationUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def get_web_push_destination(self, address: str) -> Destination | None: ...

    def create_web_push_destination(
        self, address: str, keys: WebPushKeys, label: str
    ) -> Destination: ...

    def refresh_web_push_destination(
        self, destination_id: str, keys: WebPushKeys, reactivate: bool
    ) -> Destination: ...

    def list_destinations(self) -> list[Destination]: ...

    def get_destination(self, destination_id: str) -> Destination | None: ...

    def update_destination(
        self, destination_id: str, label: str | None, reactivate: bool
    ) -> Destination:
        """Reactivation never applies to a `gone` row; the result shows whether it did."""
        ...

    def disable_destination(
        self, destination_id: str, reason: DisabledReason
    ) -> Destination: ...

    def latest_test_requested_at(self, destination_id: str) -> datetime | None: ...

    def add_public_event(self, event: PublicEvent[DomainModel]) -> None: ...


class DestinationUnitOfWorkFactory(Protocol):
    def __call__(self) -> DestinationUnitOfWork: ...


class AdminReadUnitOfWork(Protocol):
    """Read-only access for the Admin view. Nothing here writes or calls upstream."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def count_refreshes(self, refresh_filter: RefreshRecordFilter) -> int: ...

    def list_refreshes(
        self, refresh_filter: RefreshRecordFilter, limit: int, offset: int
    ) -> list[RefreshRecord]: ...


class AdminReadUnitOfWorkFactory(Protocol):
    def __call__(self) -> AdminReadUnitOfWork: ...


class CreditReadUnitOfWork(Protocol):
    """Read-only access to quota observations for the Credits tab (#104)."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def list_remaining(self, since: datetime) -> list[RemainingReading]:
        """Observations from `since` on that know the balance, in observation order."""
        ...

    def sum_burn(self, starts_at: datetime, ends_at: datetime) -> list[BurnRow]:
        """Calls and credits per (sport, kind) observed in [starts_at, ends_at)."""
        ...


class CreditReadUnitOfWorkFactory(Protocol):
    def __call__(self) -> CreditReadUnitOfWork: ...


class BookFilterResolver(Protocol):
    """Supplies the allowed-books filter in force (#136).

    The one place the filter comes from. Today it reads the global Admin
    setting; after auth (#14) it reads the caller's own setting. Services ask it,
    then pass the value object to the engines.
    """

    def resolve(self) -> BookFilter: ...


class BookFilterUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None: ...

    def get_book_filter(self) -> BookFilter:
        """The stored filter; all books when none is stored."""
        ...

    def save_book_filter(self, book_filter: BookFilter) -> BookFilter: ...

    def list_seen_sportsbooks(self) -> list[str]:
        """Distinct sportsbooks in stored latest quotes, sorted."""
        ...


class BookFilterUnitOfWorkFactory(Protocol):
    def __call__(self) -> BookFilterUnitOfWork: ...
