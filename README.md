# Rock Paper Scissors Telegram Bot

A minimal asynchronous Telegram bot built with Python 3.14, aiogram 3.34, PostgreSQL 18, and asyncpg.
It implements a pure game engine, PostgreSQL persistence with migrations and inbox/outbox,
group game creation, lobbies, and the complete game flow: active rounds, hidden choices,
confirmed surrender, deadlines, round transitions, results, game cancellation, and expiration
of inactive games. It also supports quick duels (`/duel`), rematches for completed games,
independent concurrent sessions, and cleanup of transient game data after the final game
card has been delivered.

## Technology Stack

| Component | Version |
|---|---|
| Python | 3.14.x |
| aiogram | 3.34.0 |
| PostgreSQL | 18.7 (Docker) |
| asyncpg | 0.32.0 |
| Pydantic Settings | 2.16.x |
| uv | `uv.lock` lockfile |
| pytest / pytest-asyncio | 9.2.x / 1.5.x |
| Ruff / mypy | 0.17.x / 2.5.x |

## Project Structure

```text
src/rps_bot/
  main.py                 # application startup, polling, worker, and graceful shutdown
  config.py               # Pydantic Settings
  logging_config.py       # JSON logs with extra fields and secret redaction
  observability.py        # in-process metrics and structured logging helpers
  domain/                 # pure game rules, entities, and state transitions
  application/
    game_service.py       # game use cases and transactional transitions
    update_context.py     # current update_id context for idempotency
  infrastructure/
    database.py           # asyncpg pool, startup ping, and shutdown
    migrations.py         # versioned SQL migrations and schema_migrations
    game_repository.py    # aggregate, transactions, cleanup, and database metrics
    repository_models.py  # persistence record and error models
    task_repository.py    # inbox/outbox operations
  telegram/
    router.py             # Router/Dispatcher setup
    errors.py             # update errors, structured logging, and uncertain delivery flag
    polling.py            # durable polling backed by PostgreSQL inbox
    rate_limits.py        # sliding-window rate limits for game creation and invalid requests
    keyboards.py          # inline ping button
    messages.py           # HTML message text and escaping
    game_callbacks.py     # compact callback_data for game actions
    game_views.py         # configuration, lobby, duel, round, and result cards
    game_delivery.py      # card editing, outbox, and activation after display
    game_worker.py        # deadlines, inactivity, CREATING/CONFIGURING expiry, and cleanup
    handlers/
      commands.py         # /start, /help, /ping
      game.py             # /game, /duel, /stop, lobbies, duels, rematches, voting, surrender
      callbacks.py        # ping callback_query validation
migrations/               # NNNN_description.sql: 0001_initial, 0002_invited_display_name, 0003_creating_timeout
scripts/                  # secret scanning and auxiliary release checks
docs/                     # OPERATIONS.md (operations), RELEASE_READINESS.md (readiness)
.github/workflows/ci.yml  # lint/mypy/unit/PostgreSQL integration/docker build
tests/
  unit/                   # configuration, rules, handlers, and Telegram test double
  integration/            # PostgreSQL, migrations, concurrency, failures, and lifecycle
  support/                # Telegram and persistence test doubles
```

### Architecture

An asynchronous modular monolith: Telegram adapter (`telegram/`, `handlers/`) → application
use cases (`application/`) → pure domain core (`domain/`) and PostgreSQL repositories
(`infrastructure/`). Durable polling stores incoming updates in the `inbox` before
acknowledging the offset, then passes them to the handlers. State transitions run within
transactions that lock the game row and write to the `outbox`. The background worker
restores deadlines and timers from PostgreSQL, delivers game cards, expires games in
`CREATING`/`CONFIGURING`, cleans up transient data, and publishes `metrics_snapshot`.
No Telegram network calls are made within database transactions.
See `docs/OPERATIONS.md` for details.

## Configuration

1. Create a separate test bot using `@BotFather` and do not reuse the v1 token.
2. Create a local `.env` file:

   ```bash
   cp .env.example .env
   ```

3. Set `BOT_TOKEN` and replace the local `POSTGRES_PASSWORD` if necessary.
   `DATABASE_URL` is populated automatically for Compose using `db` as the host.
   Use a URL-safe password, as it is inserted into the DSN without additional encoding.
4. Do not commit `.env`: it is excluded from Git.

Configuration parameters:

| Variable | Description | Default |
|---|---|---|
| `BOT_TOKEN` | Token for a separate test bot | Required |
| `DATABASE_URL` | PostgreSQL DSN for local execution and migrations | Required |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `POLLING_TIMEOUT_SECONDS` | aiogram long polling timeout | `20` |
| `DB_POOL_MIN_SIZE` | Minimum asyncpg pool size | `1` |
| `DB_POOL_MAX_SIZE` | Maximum asyncpg pool size | `10` |
| `MAX_GAME_PLAYERS` | Maximum number of players in a new group game | `20` |
| `UNLIMITED_GAME_IDLE_TIMEOUT_SECONDS` | Inactivity timeout for a game with no time limit | `86400` |
| `GAME_WORKER_INTERVAL_SECONDS` | Background worker deadline check interval | `1.0` |
| `CREATING_CARD_TIMEOUT_SECONDS` | Grace period for uncertain card creation before EXPIRED/SYSTEM_FAILURE | `60` |
| `GAME_CREATE_RATE_LIMIT_COUNT` | Game creation rate limit per chat and user | `5` |
| `GAME_CREATE_RATE_LIMIT_WINDOW_SECONDS` | Game creation rate limit window | `60` |
| `INVALID_REQUEST_RATE_LIMIT_COUNT` | Invalid request rate limit per chat and user | `10` |
| `INVALID_REQUEST_RATE_LIMIT_WINDOW_SECONDS` | Invalid request rate limit window | `60` |
| `POLLING_ERROR_BACKOFF_SECONDS` | Polling/inbox backoff after a Telegram or database error | `5.0` |
| `INBOX_RETRY_DELAY_SECONDS` | Base retry delay for a failed inbox update | `5.0` |
| `INBOX_MAX_ATTEMPTS` | Maximum inbox update processing attempts before marking it as failed | `5` |
| `INBOX_RETENTION_SECONDS` | Retention period for processed/failed inbox payloads | `86400` |
| `OUTBOX_MAX_BACKOFF_SECONDS` | Maximum outbox delivery backoff | `60` |
| `POSTGRES_DB` | Database name in Compose | `rps` |
| `POSTGRES_USER` | Database user in Compose | `rps` |
| `POSTGRES_PASSWORD` | Database password in Compose | Required for Compose |

The following deviations from `PROJECT_V2.md` §11 were documented at release time:
`DEFAULT_ROUND_TIMEOUT_SECONDS` is not used (the round duration must be selected manually
during configuration), and `WORKER_CONCURRENCY` is not used (the background worker is
single-threaded, with correctness ensured by transactional locks).
Both deviations intentionally preserve the tested game mechanics at release time.
See `docs/OPERATIONS.md` and `docs/RELEASE_READINESS.md` for details.

## Running with Docker Compose

```bash
cp .env.example .env
# Set BOT_TOKEN and POSTGRES_PASSWORD (URL-safe)
docker compose build app
docker compose up -d db
docker compose run --rm app rps-bot-migrate   # run migrations separately from bot startup
docker compose up -d app
docker compose logs -f app
```

The `app` container waits for the PostgreSQL health check to pass and starts long polling.
Migrations are applied separately before startup (the `app` command in `compose.yaml`
does not run `rps-bot-migrate` automatically). Data is stored in the `postgres_data` named
volume. The PostgreSQL port is not published.
See `docs/OPERATIONS.md` for complete instructions on deployment, upgrades, rollbacks,
backup and restore, and troubleshooting.

To stop the application without deleting data:

```bash
docker compose down
```

The `docker compose down -v` command deletes the database volume. Use it only when you intend to delete the data.

### Migrations

```bash
uv run rps-bot-migrate      # locally, from the repository root
docker compose run --rm app rps-bot-migrate
```

Migration files follow the `NNNN_description.sql` naming convention. Applied migration
versions and SHA-256 checksums of their contents are stored in `schema_migrations`.
Changes to or deletion of an applied migration file are detected on the next run.
`0001_initial.sql` creates the game, player, round, vote, inbox, and outbox tables with
integrity constraints. `0002_invited_display_name.sql` adds persistence of the invited duel
player's display name, and `0003_creating_timeout.sql` adds a snapshot of the timeout for
uncertain card creation.
The migration command requires only `DATABASE_URL` (and optionally `LOG_LEVEL`);
`BOT_TOKEN` is not required.

## Running Locally

```bash
uv sync --locked
uv run rps-bot
```

Local execution requires an accessible PostgreSQL instance configured via `DATABASE_URL`
in `.env` and applied migrations (`uv run rps-bot-migrate`). The connection pool is checked
with a `SELECT 1` query at startup and closed on shutdown. The Telegram HTTP session is
also explicitly closed. `SIGINT`/`SIGTERM` signals are handled in `main.py`: polling stops,
the in-flight handler is allowed to complete within a time limit, the worker is then
cancelled, and PostgreSQL and HTTP resources are closed.

## Bot Commands

- `/start`: displays a welcome message, a description, and an inline test button.
- `/help`: displays help information.
- `/ping`: checks bot availability and displays an inline button.
- `/game`: creates an independent game in a group or supergroup, with game mode and round
  duration selection, a lobby with a player limit, and the “Join”, “Leave”, “Start Game”,
  and “Cancel Game” buttons. All changes are displayed by editing the original game card.
  After the game starts, a round becomes active only once its card has been confirmed as
  displayed. Votes remain hidden until the round ends, surrender is confirmed in a private
  chat, and a tie triggers a new round. Round deadlines for timed games and 24-hour
  inactivity are handled by the background worker using PostgreSQL data. The initiator
  can stop an active game using a card button or `/stop`. The bot also displays the choices
  and result of the previous round and retries card delivery through the outbox after
  transient Telegram errors.
- `/duel`: reply to another user's message to create a quick two-player duel, with game
  mode and duration selection and an invitation card containing the “Accept”, “Decline”,
  and “Withdraw Challenge” buttons. The duel starts automatically when the recipient
  accepts. Challenges to oneself, bots, and users who cannot be identified are rejected.
- The “Rematch” button on a completed (`FINISHED`) game card is available only to the
  original initiator. It creates a new independent session with a new ID and card:
  a group game opens a `LOBBY` with the current player limit and a copy of the game mode
  and timer settings, while a duel sends a new invitation to the same opponent.
  Players from the previous game are not carried over automatically.
- After successful delivery of the final game card, the worker deletes transient votes,
  rounds, and round participation records for the completed game, while preserving the
  terminal result, players, and reasons for forfeits. Pending delivery prevents cleanup.
- `/stop`: stops an unfinished game (including a pending duel invitation) in a group.
  Use it in reply to the game card, specify the `#XXXX` game code, or omit the target if
  the initiator has exactly one active game in the topic. If multiple games are active,
  the bot privately asks the initiator to specify the target and cancels nothing.
- Pressing a button edits the message and sends an individual response via `callback.answer`.

Commands are available in private chats, groups, and supergroups, including the
`/help@bot_username` format. There is no global message echo. User names are escaped
before being sent with `parse_mode=HTML`.

If privacy mode is enabled for the bot in `@BotFather` and ordinary group commands do
not reach the bot, use commands that mention the bot (`/help@bot_username`) or change
the privacy mode setting for the test bot.

## Reliability, Security, and Observability

- Incoming Telegram updates are stored in PostgreSQL (`inbox`) before the offset is
  acknowledged by the next `getUpdates` call. Updates are processed from a durable queue,
  and `update_id` is deduplicated using a unique key. Game transitions and game creation
  mark the inbox update in the same transaction as the state change and outbox write.
- Transient processing errors are retried with a configurable delay and attempt limit
  (`INBOX_MAX_ATTEMPTS`), after which the event is marked as `failed` without entering
  an infinite retry loop. Payloads of successful and failed updates are cleaned up by
  the worker according to `INBOX_RETENTION_SECONDS`.
- Telegram `429` responses are handled using `retry_after` during polling and card
  delivery. Network and server errors during card creation are treated as uncertain
  outcomes and are not retried blindly: a game in `CREATING` without a confirmed card
  expires after `CREATING_CARD_TIMEOUT_SECONDS`, transitioning to `EXPIRED` with
  `finish_reason=system_failure`, without a game result or forfeits, and with an individual
  notification to the initiator. Transient errors displaying a game or round card do not
  start the timer and are retried through the outbox.
- Rate limits are applied using the `(chat_id, user_id)` key for game creation (`/game`,
  `/duel`, “Rematch”) and invalid requests (forged, outdated, or malformed callbacks and
  incorrect command usage). Permission checks and ordinary game actions do not consume
  the invalid request rate limit.
- JSON logs contain structured fields (`event_type`, `game_id`, `round_id`, `update_id`,
  `status`, `duration`, `error_code`). Secrets are redacted from messages, tracebacks, and
  extra fields. Metrics for sessions by status, inbox/outbox, overdue rounds, processing
  and delivery delays, 429 responses, and database errors are aggregated in-process and
  published by the worker as a `metrics_snapshot` event.
- The application runs as an unprivileged user inside the container. PostgreSQL in Compose
  does not expose its port externally. For public deployments, a separate least-privilege
  database role for runtime operations (with a separate role for migrations), TLS for
  database connections, and secret rotation are recommended. Local Compose uses a single
  database user for development convenience.

## Checks

```bash
uv run pytest -m "not integration" -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python scripts/check_secrets.py
```

Integration tests require a separate PostgreSQL instance and the `TEST_DATABASE_URL`
environment variable:

```bash
# Linux/macOS
TEST_DATABASE_URL=postgresql://rps:change-me-locally@localhost:5432/postgres uv run pytest -m integration -q

# PowerShell
$env:TEST_DATABASE_URL = "postgresql://rps:change-me-locally@localhost:5432/postgres"
uv run pytest -m integration -q
```

For local testing, a separate PostgreSQL instance with its port bound to the loopback
interface can be started temporarily. Automated Telegram tests use a Bot API test double
and do not verify actual integration with Telegram. Manual testing requires a valid
`BOT_TOKEN` for a separate test bot and running it in a test group.

CI (`.github/workflows/ci.yml`) runs `uv sync --locked`, secret scanning, Ruff linting,
format checks, mypy, unit tests, PostgreSQL integration tests, and `docker compose build app`.
Local verification of CI components and the final acceptance criteria (AC) and readiness
matrix are documented in `docs/RELEASE_READINESS.md`.
