# Architecture Conventions

## Persistence

- Migrations live in `backend/db/migrations`.
- Schema changes must ship with a migration file.
- App startup must not call schema creation APIs such as `create_all()`.
- SQLAlchemy schema definitions in application code are the canonical app-side schema reference, but migrations are the operational source of schema changes.
- Demo or fixture data must be loaded explicitly, never as an implicit side effect of normal app boot.

## Product surfaces

- The UI is the primary surface for the operator. Design and scope new work with its UI flow in mind.
- API parity: every UI capability has a public API endpoint, and the UI reaches it only through that endpoint. Nothing is UI-only.
- Events that leave the system (notifications today, webhook or SDK later) are a versioned public contract, not a dump of internal `workflow_events`.
- The system notifies; it never places bets. Programmatic execution belongs in the consumer's code.
- Operator-only routes (the Admin view's) mount on `create_admin_router()` under `/api/v1/admin`, so the `require_operator` hook gates them all (ADR-018). Each feature is its own route and schema module in `backend/app/api/admin/`, included into the admin router in `main.py` before the admin router joins `/api/v1`: `include_router` copies routes once.

## Layering

- Dependency direction stays `api -> application -> domain`.
- Infrastructure stays behind ports or application-facing abstractions.
- Deterministic engines hold pricing, matching, ranking, nearest-miss, and watch logic.
- Routes stay thin and must not own business logic.

## Persistence structure

- Persistence adapters, schema metadata, migration helpers, and seed helpers live under `backend/app/infrastructure/persistence`.
- Repositories and unit-of-work implementations should use constructor injection.
- Market identity logic that affects persistence keys should live in a shared helper, not duplicate ad hoc formatting.

## Testing

- DB-backed flows must have integration coverage against migrated Postgres.
- Postgres is the required truth path for persistence correctness.
- SQLite may be used only for lightweight local smoke or convenience coverage.
- SQLite passing is never sufficient proof that Postgres persistence behavior is correct.
- Tests must prepare schema through migrations, not through runtime bootstrapping.
- Stage 3 event-layer work must start from migrated schema and explicit seed tooling, not transitional bootstrap helpers.
- Full testing strategy, layer definitions, and maintenance instructions live in `docs/testing/README.md`.

## Observability

- Service workflows should emit structured logs at start, success, and failure boundaries.
- Request correlation should flow through application logs with a request id header/context.
- Logging should stay in infrastructure and application orchestration layers, not deterministic domain models.

## Stage 3 landing zones

- Domain event types should live in `backend/app/domain/events.py` or an adjacent `domain/events/` package.
- Publisher ports should live in `backend/app/application/ports.py` or an adjacent application ports module.
- Publisher adapters should live under `backend/app/infrastructure/publishers`.
- `workflow_events` schema ownership belongs to stage 3 migrations under `backend/db/migrations`.
- Workflow events must be staged inside the unit of work, persisted in the same transaction, and published only after commit succeeds.

## Stage 4 landing zones

- Quote ingestion orchestration should live in an application service, not in routers or seed helpers.
- Provider abstractions should be application-facing ports with mock implementations under `backend/app/infrastructure`.
- Quote normalization should stay deterministic and map into canonical `Quote` values before persistence.
- Quote ingestion persistence should upsert `market_quotes_latest`, append `market_quotes_history`, and emit workflow events through the same post-commit publisher path.

## Upstream quota and refresh

- Refresh is **manual**, plus **Auto-Refresh** when the operator turns it on (ADR-016). Auto-Refresh is the only automatic path to a provider; no other scheduler, timer or background job may call one. Manual refresh always works, on or off.
- The Odds API bills **credits, not requests**: `cost = [markets] x [regions]` per call. Reason about spend in credits.
- A deliberate refresh always pulls live. Caching may collapse concurrent calls into one, but must never answer a refresh with data that predates it. See ADR-011.
- Per-event refresh is one call to the single-event endpoint. The sport comes from the stored event (or the provider's in-process knowledge), matched against the provider catalog; an event whose sport cannot be resolved fails loudly, never by scanning sport feeds. See ADR-012.
- Credit figures are reported only when upstream was actually contacted, and a missing figure is `None`, never `0`.
- Every upstream call, served or refused, hands its quota to the injected `QuotaRecorder` before the provider raises on the response. A recorder failure is logged and never fails the refresh. A response the cache answered records nothing.
- Every refresh, manual or Auto-Refresh, sport or event, leaves one `refresh_records` row (#96), written by `QuoteIngestionService` through the injected `RefreshRecorder` in its own transaction after ingestion settles. Failed and refused refreshes are recorded; a request rejected before any pull (unknown sport or event) is not a refresh and is not. A recorder failure is logged and never fails the refresh.
- `OUT_OF_USAGE_CREDITS` is matched on the body's `error_code`, not the status code, and raised as `OutOfUsageCreditsError` (503 from the refresh routes).
- While Auto-Refresh is paused for credits, its only upstream call is the free `GET /v4/sports` balance check, at most once per upcoming interval and only when a watched sport is due.
- Auto-Refresh candidates follow the evaluator, not the clock (#128). `AutoRefreshCandidateEngine` alone decides whether a watch makes its sport a candidate, from the stored event status and the watch window; a UoW query may pre-filter but never decides. Never use `starts_at` as a live signal.
- Auto-Refresh has two operator-set intervals, upcoming and live, both global and 1-60 minutes. Nothing changes an interval automatically: no game-clock, elapsed-time or per-game speed-up.
- The sport focus (#132) only narrows: with a non-empty `sport_focus`, Auto-Refresh drops candidate sports outside it and never adds one without a qualifying watch. Empty means no focus. The rule lives in `AutoRefreshCandidateEngine.focus`. Manual refresh never reads the focus. A sport key maps to stored events through the sport catalog's (sport, league) pair, the one mapping Auto-Refresh and `GET /api/v1/events?sport_key=` share; never parse a key a second way.

## Decisions log policy

- Add a decision entry when changing migration strategy, schema ownership, persistence layout, layer boundaries, event model boundaries, or other major architectural rules.
- Add to conventions when the rule is general and expected to remain true across features.
- Update both docs when a large change introduces both a one-time decision and a standing rule.

## Watch intent TTL

- `watch_intents.expires_at` is nullable; `NULL` means the watch has no TTL and never expires by time.
- Expiry is a domain rule, not a query: `WatchIntent.is_expired_at` is the single definition, used by both evaluation and reads so the two cannot disagree.
- Watches past their TTL are retired to `expired` with `expired_reason = ttl` and emit `WatchIntentExpired` **before** evaluation runs. A watch with a reachable target must never produce an opportunity after its TTL has passed.
- Expiry is applied when an event is next evaluated, so a watch whose TTL passed while nothing refreshed is still stored as `active`. Reads project the correct status via `effective_status`; they never write. `?status=expired` therefore also scans stored-active rows, otherwise such a watch would be missing from both the active and expired listings.
- Creating a watch whose TTL has already passed stores it, but skips the immediate evaluation: it can never fill.

## Watch intents are terminal once they fire

- A watch names exactly one market (`event_id` + `market_type` + `selection` + `line` *is* the market identity tuple), so it produces **at most one opportunity, ever**. `unique(watch_intent_id)` on `opportunities` states this; there is no per-book row.
- An opportunity carries every book that was fillable at detection: `best_sportsbook` / `best_price` as columns, `matching_quotes` as JSON. Same call as `execution_recommendations.ranked_quotes` — a ranked quote list captured at one moment. Analytics is not blocked, since `market_quotes_history` retains every book independently.
- Identification transitions the watch to `triggered`, which is terminal. It is excluded from later evaluation and **never re-arms**, not even when its opportunity is flagged invalid. Fillability has no memory, so automatic re-arming would let a price oscillating across the target fire repeatedly, and "which of my watches fired?" would stop being answerable. Re-watching is an explicit user action creating a new watch.
- Exactly one `OpportunityIdentified` is emitted per opportunity — it is the user-facing notification, and its count does not scale with the number of matching books. `WatchIntentTriggered` accompanies it as audit only, so every watch exit (`cancelled`, `expired`, `triggered`) is reconstructable from watch events without joining to opportunities.
- Best book is `(-price, sportsbook)`, reusing `RecommendationEngine.rank_quotes`. Determinism is the requirement, not the alphabet: without it the same market state yields different notifications on different runs.
- Staleness is keyed to the **best book only**: `get_latest_quote_times` looks up `best_sportsbook`. A non-best book moving is irrelevant to the decision. Known gap, accepted: a best book moving down while a listed second book overtakes it reads as stale rather than silently re-ranking the snapshot.
- Reads return the stored snapshot as-is plus `is_valid` / `invalid_reason`, preserving the distinction between "here is what we found" and "here is what is true now". Never re-check live quotes on read.
- `POST /api/v1/watch-intents` returns the opportunity alongside the watch when creation filled it, since the same transaction already computed it. That nested opportunity carries no `is_valid` flag: it is what was true at commit, and a freshness check there answers a question nobody asked.
- `DELETE /api/v1/watch-intents/{id}` returns **409** on a `triggered` watch. Cancelling one would erase the record that it fired, which is the property the terminal status exists to preserve.
- No application-level opportunity deduplication. Terminal watches make it unreachable, and the unique constraint is the real guard — it also covers concurrent double-evaluation, which key checking never did.

## Quote times: the book's clock and ours are different facts

- `market_quotes_*.ingested_at` is when we pulled the quote. `quoted_at` is when the sportsbook last moved the line, as reported by the provider. Never write one from the other.
- `quoted_at` is nullable and `NULL` means the provider exposes no line-movement time — unknown age, never "just moved". Providers leave `Quote.quoted_at` as `None` rather than stamping a substitute.
- The fallback to ingest time is a read-time derivation (`Quote.effective_quoted_at`), paired with `Quote.line_age_known` so a reader can always tell which clock it is looking at. Do not bake the fallback into storage.
- Opportunity staleness keys on `ingested_at`: it asks whether a later pull replaced the row, which is a question about our polling, not about the book.

## Event browse reads

- `GET /api/v1/events` is a pure read path: `EventQueryService` takes a read-only unit of work that never stages or publishes events, and reads never write projected state.
- Filtering and paging happen in SQL, not after the fact in Python. Dropping rows post-query would report a total the returned page does not add up to, and the page count is the reason this endpoint is page-based rather than cursor-based.
- `status` picks `upcoming`, `live`, or `all` (upcoming plus live, the default). Ended events are never listed. `include_started` is a deprecated alias: `true` reads as `all`, `false` as `upcoming`; an explicit `status` wins (ADR-019).
- The filter reads observed status, not the clock alone. `upcoming` also needs a start ahead (or none known); an event stored `upcoming` whose start has passed was not observed since kickoff and is on no list until a refresh settles it.
- Ordering is `starts_at ASC NULLS LAST`, tie-broken on `external_id`, so paging cannot repeat or skip a row and the order is identical on Postgres and SQLite.
- Per-event freshness reports both clocks and never derives one from the other: `last_ingested_at` is `MAX(ingested_at)` (our pull), `oldest_line_quoted_at` is `MIN(quoted_at)` over the books that report one (the worst line age a reader is actually looking at).
- Absence is reported as absence. An event with no quotes has `quote_count == 0` and null times — never age zero. Books with no line-movement time are counted in `books_with_unknown_line_age` rather than folded into the reported oldest, so that number can never be read as covering every book.
- Book counts are `COUNT(DISTINCT sportsbook)`, never row counts. `market_quotes_latest` is keyed `(market_id, sportsbook)`, so one book quoting both sides of three markets is six rows and one book. `quote_count` counts quotes; `book_count` counts books and is the denominator that makes `books_with_unknown_line_age` legible.
- Known gap, accepted: ingestion replaces only the `(market_id, sportsbook)` rows present in a pull, so a line a book has stopped offering keeps its latest row and can drag `oldest_line_quoted_at` older than any live market. Pruning retired rows is its own ticket — it changes what the recommendation and watch paths read too.

## Event status and line phase (ADR-019)

- Started events can fill. The old rule, "a started event can no longer produce an opportunity", is reversed: it held for pre-game lines only.
- `events.status` is written at ingest from feed presence and nothing else: offered and not started is `upcoming`, offered and started is `live`, started and no longer offered (absent from a sport pull, or a per-event 404) is `ended`. Never infer it from `starts_at` alone. The observed start time is written with it.
- Every status write carries its observation time (`events.status_observed_at`, when the provider response arrived) and is skipped when the stored one is newer. A skipped write's quotes reach history, never latest. Never write status without it.
- Every stored quote carries `phase`, stamped at ingest from the event status: `live` when pulled while the event was live, else `pre_game`. Phase is not a clock; `quoted_at` and `ingested_at` keep their meaning across kickoff.
- `EventStatusEngine` owns these rules, including what a watch or a recommendation may fill on: nothing on an ended event (logged as `watch_evaluation.skipped`, `reason=event_ended`), nothing on an event stored `upcoming` past its start (`reason=event_status_unobserved`), on a live event only the live lines its newest observed answer wrote, pre-game lines only on an upcoming one.
- Every quote row carries `observed_at`: the observation time of the provider answer that wrote it, the same value that answer wrote to `events.status_observed_at`. A live line is in the newest answer when its stamp is at or after the event's. A live row with an older stamp, or none, is one a book stopped offering, and it cannot fill (#139). Pre-game lines are not judged this way.
- Never judge which answer wrote a row by `ingested_at`. It is the storage clock; `status_observed_at` is the provider answer's time, and the two clocks can disagree.
- `RecommendationService` and both watch paths pass their quotes through `fillable_quotes`. Never match or evaluate on raw `list_quotes`.
- Status costs no credits. Do not add a `/scores` call for it (#127).

## Watch window (ADR-017)

- Every watch stores `window`: `pre_game`, `live` or `full_game` (`watch_intents.watch_window`). Never derive it on read: a change of default must not change what a stored watch means.
- `WatchWindowPolicy` (`backend/app/domain/watch_window.py`) is the only place the default lives: an upcoming event (or one never stored) gives `pre_game`, a live one gives `live`. The column has no server default, so every insert names its window.
- `POST /api/v1/watch-intents` takes an optional `window`. It returns **409** `{code: EVENT_ENDED}` on an ended event, and **409** `{code: WINDOW_CLOSED}` for `pre_game` on a live event. Neither stores anything.
- `WatchWindowEngine.admits` decides which lines a watch may use: `pre_game` takes pre-game lines, `live` takes live lines, `full_game` takes either. It applies on top of `EventStatusEngine.fillable_quotes`, inside `WatchEvaluationEngine`, never in a service.
- Lifecycle expiry: `pre_game` watches expire with `event_started` when the event goes live; every active watch expires with `event_ended` when it ends. Ingestion expires them in the transaction that wrote the status, and only for events whose guarded status write succeeded: a skipped stale observation expires nothing, not even a due TTL. Evaluation re-checks the same rule (`WatchWindowEngine.expiry_reason`, applied by `WatchExpirer`) as a backstop.
- The backstop also closes a `pre_game` watch once the stored start time has passed, while the event is still stored `upcoming` and unobserved since kickoff. It leaves the stored status alone (ADR-019).
- Watch creation and evaluation read the event `FOR UPDATE` (`lock_event_lifecycle`). Ingestion's status write updates that row, so the two serialize: a creator waits for an in-flight status write and reads the new status, or commits first and the expiry scan sees its watch. Never read the lifecycle unlocked on a path that writes a watch. Evaluation takes its clock after the lock.
- A watch needs a stored event: `POST /api/v1/watch-intents` answers **404** for an event that is not stored. A missing row has nothing to lock, so this is what keeps creation ordered against an event's first observation.
- The trigger is active-only and runs before the opportunity insert. A watch a concurrent DELETE or expiry retired gets no opportunity and no notification.
- A refresh whose guarded status write was rejected as stale runs no post-commit evaluation: it changed nothing a watch depends on.
- `expired` is terminal like `triggered`: `DELETE /api/v1/watch-intents/{id}` answers **409** for an expired watch (stored, or past its TTL). The cancel write changes only an active row, so it cannot race a concurrent expiry or trigger.
- A passed TTL is the reason when it applies: its time is known exactly, a status change only when a refresh sees it.
- Lifecycle expiry stages `WatchIntentExpired` (with `window` and `expired_reason`) and no public event. It never notifies.
- `event_cancelled` is a defined reason that nothing writes until a cancel signal exists (#127).
- Each opportunity stores `phase`, the phase of its best book's line. `opportunity.identified.v1` carries it as the optional `phase` (additive, so v1 stays), and the notifier titles a live one `LIVE · <matchup>`.

## The line board is ranked server-side

- `GET /api/v1/events/{id}/quotes` returns one event's markets, each carrying its books ranked best-first, plus `best_sportsbook` / `best_price` naming the head of that list. The client never re-sorts to find the best book.
- Ranking calls `RecommendationEngine.rank_quotes` — the same `(-price, sportsbook)` rule, tie-break included, that the recommendation and watch paths apply. A second sort in the client can show a different winner than the book a watch on that market would fire on, and "best" must mean one thing system-wide.
- Storage does not rank. The read unit of work returns `MarketQuotes` in query order and the application layer applies the engine, keeping the rule in one place instead of half in SQL.
- A market no book is quoting is returned present and empty, with `best_sportsbook` / `best_price` null. "Nobody is offering this" is an answer the board has to show, and it is never a best book at price zero.
- Each quote reports both clocks (`quoted_at`, `ingested_at`) and `line_age_known`, so a board can show that one book has not moved in days while the rest are current. Same rule as the browse list: the fallback to ingest time stays a read-time derivation and is never presented as line movement.
- No pagination, and no status filter. A single event's board is bounded and renders as one screen; the browse list hides ended events, but asking for one board by id is a different question.
- Each quote carries `phase` (`pre_game` or `live`). A live board can hold a pre-game row a book left behind at kickoff; `phase` is what tells it apart, and only live rows can fill.
- Known gap, accepted, inherited from the browse list: ingestion never prunes the latest row for a line a book has stopped offering, so a retired row can still be ranked and named `best_sportsbook` on the board. It cannot fill a watch or a recommendation on a live event (#139). Its `quoted_at` is what exposes it — a best book whose line has not moved in days is the tell. Pruning is its own ticket.

## Operator filters are resolved once and passed as values (#136)

- A setting that narrows what the system shows or evaluates, and that becomes per-user once auth lands (#14), is resolved by one application-layer resolver. The allowed-books filter is the first: `BookFilterService` is the only `BookFilterResolver`.
- Engines take the resolved filter as a value object (`BookFilter`) and never read storage. Services take the resolver as a required constructor argument, so a missing one fails at wiring, not silently as "all books".
- Resolve once per request or evaluation, before the caller's unit of work opens. The resolver reads through its own connection; resolving inside another unit of work holds two connections per request and can drain the pool under load.
- Empty means no narrowing (all books), so no stored row and an upgraded database behave as before.
- The filter narrows reads and evaluation only. Ingestion still stores every book, and changing the filter re-evaluates nothing.
