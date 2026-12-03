from datetime import UTC, datetime

from backend.app.domain.models import (
    EventLifecycle,
    EventStatus,
    FillableQuotes,
    FillableSkipReason,
    LinePhase,
    Quote,
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _has_started(starts_at: datetime | None, now: datetime) -> bool:
    # No known start time has not started, matching every other read of it.
    return starts_at is not None and _aware(starts_at) <= _aware(now)


def _in_newest_answer(quote: Quote, observed_at: datetime | None) -> bool:
    """True when the newest observed answer wrote this row.

    Each latest row carries the stamp of the answer that wrote it, the same
    value that answer wrote to the event. One stamp is compared with itself,
    so the ingest clock never enters (#139). A row with an older stamp, or
    none, came from an answer the newest one did not repeat. An event with no
    observation has nothing to compare against, so its rows are kept.
    """
    if observed_at is None:
        return True
    if quote.observed_at is None:
        return False
    return _aware(quote.observed_at) >= _aware(observed_at)


class EventStatusEngine:
    """Event status from what the provider offered, and what that lets a watch fill.

    The signal is feed presence, which costs nothing (#38). A started event the
    provider still offers is live; a started event it no longer offers has ended.
    The start time alone never makes an event live or ended.
    """

    def observe_offered(self, starts_at: datetime | None, now: datetime) -> EventStatus:
        """The provider offered the event in this pull."""
        return EventStatus.LIVE if _has_started(starts_at, now) else EventStatus.UPCOMING

    def observe_absent_from_sport_pull(
        self, starts_at: datetime | None, now: datetime
    ) -> EventStatus | None:
        """A stored event the sport-wide pull did not offer. None leaves it as stored.

        Absence before kickoff proves nothing, so only a started event ends.
        """
        return EventStatus.ENDED if _has_started(starts_at, now) else None

    def observe_event_refresh(
        self, *, offered: bool, starts_at: datetime | None, now: datetime
    ) -> EventStatus:
        """A per-event refresh: a 404 or empty answer reads as ended."""
        return self.observe_offered(starts_at, now) if offered else EventStatus.ENDED

    def line_phase(self, status: EventStatus) -> LinePhase:
        """The phase of a line pulled while the event had this status."""
        return LinePhase.LIVE if status is EventStatus.LIVE else LinePhase.PRE_GAME

    def skip_reason(
        self, lifecycle: EventLifecycle | None, now: datetime
    ) -> FillableSkipReason | None:
        """Why nothing on this event can fill, or None when its quotes may.

        Needs no quotes, so a caller can rule an event out before reading any.
        """
        if lifecycle is None:
            return None
        if lifecycle.status is EventStatus.ENDED:
            return FillableSkipReason.EVENT_ENDED
        if lifecycle.status is EventStatus.UPCOMING and _has_started(lifecycle.starts_at, now):
            return FillableSkipReason.EVENT_STATUS_UNOBSERVED
        return None

    def fillable_quotes(
        self, lifecycle: EventLifecycle | None, quotes: list[Quote], now: datetime
    ) -> FillableQuotes:
        """The quotes a watch or a recommendation on this event may fill on.

        Ended: none. Live: live lines from the newest observed answer only. A
        pre-game row a book left behind at kickoff is a price nobody can take
        any more, and so is a live row the newest answer did not repeat: the
        book stopped offering it (#139). Upcoming but past its start: none,
        because nothing has observed it since kickoff. Upcoming, or an event
        never stored: every line that is not live.
        """
        skipped = self.skip_reason(lifecycle, now)
        if skipped is not None:
            return FillableQuotes(quotes=[], skipped_reason=skipped)
        if lifecycle is not None and lifecycle.status is EventStatus.LIVE:
            return FillableQuotes(
                quotes=[
                    quote
                    for quote in quotes
                    if quote.phase is LinePhase.LIVE
                    and _in_newest_answer(quote, lifecycle.observed_at)
                ]
            )
        # Upcoming: pre-game lines only. A live row left from before a postponement
        # is not a price for the rescheduled game.
        return FillableQuotes(
            quotes=[quote for quote in quotes if quote.phase is not LinePhase.LIVE]
        )
