![Rock Paper Scissors for Telegram](docs/assets/banner.png)

# Rock Paper Scissors for Telegram ✊ ✋ ✌️

🍕 **One slice left. Four friends. Who gets it?**

You and your friends play Rock Paper Scissors in a Telegram group. I'm the referee. I'll keep your moves secret, call the result, and start a fresh round if you tie.

**[🎮 Add me to a group](https://t.me/rps_dispute_bot?startgroup)** · **[💬 Open @rps_dispute_bot](https://t.me/rps_dispute_bot)** · [🛠️ Run your own bot](#run-your-own-bot)

👥 **2 to 20 players by default** · ⚔️ **1-on-1 duels** · 🇬🇧 **English** · 🇷🇺 **Russian**

## 🎮 Your first game

1. **👋 Bring a friend.** Add [@rps_dispute_bot](https://t.me/rps_dispute_bot?startgroup) to your Telegram group and send `/game`. You're already in!
2. **🎯 Pick the stakes.** Choose 🏆 **One Winner** for the last slice or 💀 **One Loser** for dish duty.
3. **⏱️ Set the pace.** Give everyone **30 seconds**, **1 minute**, or **no time limit** per round. Create the game to open the lobby.
4. **🙌 Gather the crew.** Friends tap **Join**. Once there are at least two of you, tap **Start Game**. Only the host can start, so you can wait for that one friend who's *almost there*.
5. **🤫 Make your move.** Tap ✊ **Rock**, ✋ **Paper**, or ✌️ **Scissors**. Your first pick is final. As soon as everyone's ready, it's time for the reveal! 🎉

**⚔️ Just you two?** Reply to a friend's message in the group with `/duel`. Pick a mode and a timer. The moment your friend taps **Accept**, you're playing. They can also **Decline**, and you can tap **Withdraw Challenge** while you wait.

## 💬 What I do in your chat

![The Telegram bot surrounded by messages from a group chat](docs/assets/tg_message.png)

### 🤫 Keep a secret until everyone's ready

Each game has **one message**. I update it from the lobby all the way to the final result. Here's how a round might look while you're waiting for Sam.

> 🎮 **Game #A12F · Round 1**  
> 🏆 One Winner · ⏱️ 30 seconds  
>
> **3 of 4 ready**  
> ✅ You · ✅ Mia · ✅ Leo · ⏳ Sam

You get a private confirmation of your pick. Everyone else can see who's ready. Sam taps a button, and the same message reveals the moves.

> 🎉 **Round 1 · The reveal**  
> ✊ You · ✌️ Mia · ✌️ Leo · ✌️ Sam  
>
> 🏆 **You win!** Rock beats scissors. Enjoy that slice. 🍕

### 🍕 Same moves, different stakes

**One rock beats three pairs of scissors.** Even five pairs. You can outnumber a rock, but you still can't cut it. 😉

| Mode | Who plays on? | What happens in that round? |
| --- | --- | --- |
| 🏆 **One Winner** | Only the winning side plays on. The last player left wins. | You're the only rock. The pizza is yours! 🍕 |
| 💀 **One Loser** | The winners are safe. Only the losing side plays on. The last player left loses. | You're off dish duty! Mia, Leo, and Sam play another round. 🧽 |

✊ **Rock** crushes ✌️ Scissors · ✌️ **Scissors** cut ✋ Paper · ✋ **Paper** covers ✊ Rock

🤝 **All picked the same move?** Tie! **All three moves showed up?** Also a tie! Everyone still in gets a fresh round and a full timer. The previous round's picks and result stay on the card while you choose again.

### 🔄 One more game?

- 🎲 **Two debates at once?** Start another game, even in the same topic. You can play in both. Each card has its own players, picks, and timer.
- 👀 **Out this round?** Stick around for the reveal. You can still watch the game unfold.
- 🔁 **Want another go?** The original host can tap **Rematch** on a finished game. The mode and timer carry over to a fresh card. Friends join again, or the same rival gets a new duel invite. Your old result stays put.
- 🛑 **Plans changed?** Only the host can stop a game, even after they're out. Reply to its card with `/stop` or send `/stop #A12F` using its game code.

<details>
<summary>⏳ What if someone leaves, runs out of time, or goes for more pizza?</summary>

- 👋 **Before the start**, guests can tap **Leave** without a penalty. The lobby stays open until the host starts or cancels. Once play begins, the lineup is set.
- 🏳️ **During play**, confirm **Surrender** privately to bow out. Surrendering or missing a timed round counts as a forfeit. The others keep playing if they can.
- ⏰ **If everyone times out**, the game ends with the forfeits recorded and no winner or loser.
- 👤 **If forfeits leave just one player in a group game**, that player wins in 🏆 **One Winner**. In 💀 **One Loser**, nobody gets dish duty just for sticking around. Forfeits are listed separately.
- 💤 **Playing without a timer?** An active game expires after **24 hours of inactivity** by default. Nobody gets a forfeit just because the game expired.

</details>

## 🗺️ Commands

| Send | What happens |
| --- | --- |
| 🎮 `/game` | Open game setup in a group or supergroup. |
| ⚔️ `/duel` | Challenge the person whose message you're replying to in the group. |
| 🛑 `/stop` | Cancel a game or pending invitation you created. If you have several in the topic, I'll ask which one. |
| 👋 `/start` | Open the welcome menu. In our first private chat, pick your language. |
| 📖 `/rules` | Check the rules and both game modes. |
| 💡 `/help` | Get a hand with the controls. |
| 🌍 `/language` | Change your own language in private. Group admins can change the group's language in the chat. |
| 🏓 `/ping` | Check that I'm here. |

**🇬🇧 English or 🇷🇺 Russian?** I remember your choice. When you add me to a new group, I use your saved language, then your Telegram language if supported, then English. Group cards follow the group's setting. Personal replies follow yours. Switching languages mid-game keeps every pick and timer intact.

---

## Run your own bot

The [public bot](https://t.me/rps_dispute_bot) is ready to play. To host your own instance, clone this repository, open its root directory, and choose **Docker Compose** or **local Python**.

### 1. Get a token and prepare the environment

Send `/newbot` to [@BotFather](https://t.me/BotFather) and follow [Telegram's token setup guide](https://core.telegram.org/bots/tutorial#obtain-your-bot-token). Use a separate bot for testing and a fresh token for v2. Keep the token private.

For a new checkout, copy the example configuration once.

```bash
cp .env.example .env
```

Set `BOT_TOKEN` in `.env`. Keep this file out of Git. The database settings depend on how you run the bot.

### 2A. Docker Compose

Set a strong, URL-safe `POSTGRES_PASSWORD` in `.env`. Compose builds `DATABASE_URL` using the host `db` and inserts the password without additional encoding.

```bash
docker compose build app
docker compose up -d db
docker compose run --rm app rps-bot-migrate
docker compose up -d app
docker compose logs -f app
```

**Run migrations before starting the app.** The app waits for the database health check and starts the receiver selected by `TELEGRAM_UPDATE_MODE` (`polling` by default; set `webhook` plus the `WEBHOOK_*` variables for server deployment). It does not apply migrations on startup. For webhook mode, add the Compose port override:

```bash
docker compose -f compose.yaml -f compose.webhook.yaml config --quiet
docker compose -f compose.yaml -f compose.webhook.yaml up -d app
```

The override publishes the webhook port on loopback by default (`WEBHOOK_PUBLISH_HOST`/`WEBHOOK_PUBLISH_PORT`); keep polling mode on the base `compose.yaml` so no unused port is reserved.

Compose keeps PostgreSQL on its internal network and stores data in the `postgres_data` volume. Use `docker compose down` to stop the stack. **Adding `-v` deletes the database volume.**

### 2B. Local Python

Use Python **3.14**, **uv**, and a PostgreSQL **18** instance reachable from your machine. Set `DATABASE_URL` in `.env` to its connection string. The Compose database has no published host port.

```bash
uv sync --locked
uv run pybabel compile -d src/rps_bot/locales -D messages
uv run rps-bot-migrate
uv run rps-bot
```

### Telegram update mode: Long Polling or Webhook

`TELEGRAM_UPDATE_MODE` selects exactly one event receiver at startup:

- `polling` (default, recommended for local development): the bot calls `getUpdates` and stores updates in the PostgreSQL `inbox` before advancing the offset.
- `webhook` (server deployment): the bot starts a local HTTP receiver, registers its public URL with Telegram (`setWebhook`, without dropping pending updates), verifies the secret header, stores each update in `inbox` before returning HTTP 200, and processes the same inbox with the same handlers and game engine.

Webhook mode requires non-empty `WEBHOOK_PUBLIC_URL` (public base URL, HTTPS outside localhost) and `WEBHOOK_SECRET_TOKEN` (Telegram `secret_token`, sent back in `X-Telegram-Bot-Api-Secret-Token`), and uses `WEBHOOK_PATH` (default `/telegram/webhook`), `WEBHOOK_HOST` (`0.0.0.0`), and `WEBHOOK_PORT` (`8080`). `.env.example` leaves the required webhook values blank so copied deployments fail validation until they are configured. The `compose.webhook.yaml` override publishes the webhook port on loopback by default; put a TLS-terminating reverse proxy in front for public HTTPS.

Switching modes uses environment changes and a restart; never run polling and webhook simultaneously, and pending `inbox`/`outbox` rows are preserved. On startup polling checks `getWebhookInfo`: if the current webhook exactly matches this environment’s configured `WEBHOOK_PUBLIC_URL` + `WEBHOOK_PATH`, polling removes it with `deleteWebhook(drop_pending_updates=False)` and proceeds; if a different webhook is active, startup fails clearly and does not delete it. Webhook startup likewise refuses to replace a different active webhook unless `WEBHOOK_REPLACE_EXISTING=true` is explicitly approved and configured. Webhook mode does not call `deleteWebhook` on shutdown. Polling no longer derives the Telegram offset from persisted inbox rows, so pending Telegram updates below a webhook-persisted `update_id` are fetched and processed rather than skipped; duplicates remain guarded by `update_id`.

For local webhook verification without a public HTTPS address, post signed test requests directly to the local webhook endpoint (see `docs/OPERATIONS.md`). Telegram will not deliver to a non-public URL, so this local check verifies authentication, persistence, and processing but not public HTTPS delivery.

### 3. Play a test round

1. Open your bot in Telegram. Send `/start`, choose a language, and try `/ping`.
2. Add it to a test group where it can send messages. Send `/game`. If the command doesn't reach the bot, try `/game@your_bot_username` with its actual username.
3. Ask a friend to join. Start a game in **One Winner** mode. Both pick ✊ Rock to trigger a tie, then play ✋ Paper against ✊ Rock. Check that the same card reveals the tie, starts round two, and awards the win to Paper.

For upgrades, backups, restores, rollbacks, and troubleshooting, see [Operations](docs/OPERATIONS.md). For the release checklist, see [Release readiness](docs/RELEASE_READINESS.md).

## Developer guide

**Python 3.14** · **aiogram 3.34.0** · **PostgreSQL 18.7** · **asyncpg 0.32.0** · **Babel 2.19** · **Pydantic Settings 2.16**

The bot runs as one asynchronous Python application. PostgreSQL stores game state, deadlines, language preferences, and pending work. The game rules run independently of Telegram and the database.

<details>
<summary><strong>Configuration and defaults</strong></summary>

| Variable | Description | Default |
|---|---|---|
| `BOT_TOKEN` | Token for your own bot | Required |
| `DATABASE_URL` | PostgreSQL connection string for local runs and migrations | Automatic in Compose, required locally |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `TELEGRAM_UPDATE_MODE` | Event receiver: `polling` or `webhook` | `polling` |
| `POLLING_TIMEOUT_SECONDS` | aiogram long polling timeout | `20` |
| `POLLING_LIMIT` | Maximum updates requested per Long Polling batch (`1–100`) | `100` |
| `WEBHOOK_PUBLIC_URL` | Public base URL for `setWebhook` (HTTPS outside localhost) | Required in webhook mode |
| `WEBHOOK_PATH` | Local HTTP path for incoming webhook requests | `/telegram/webhook` |
| `WEBHOOK_HOST` | Local interface for the webhook HTTP server | `0.0.0.0` |
| `WEBHOOK_PORT` | Local TCP port for the webhook HTTP server | `8080` |
| `WEBHOOK_SECRET_TOKEN` | Telegram webhook secret token (also verified on incoming requests) | Required in webhook mode |
| `WEBHOOK_REPLACE_EXISTING` | Allow replacing a different active webhook only after explicit approval | `false` |
| `WEBHOOK_PUBLISH_HOST` | Compose webhook override host interface for the published port | `127.0.0.1` |
| `WEBHOOK_PUBLISH_PORT` | Compose webhook override host port | `8080` |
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

The host selects the round duration for each game. The worker runs in a single thread. This implementation uses neither `DEFAULT_ROUND_TIMEOUT_SECONDS` nor `WORKER_CONCURRENCY`.

</details>

<details>
<summary><strong>Code map and game delivery</strong></summary>

| Path | Responsibility |
| --- | --- |
| [domain/](src/rps_bot/domain/) | Game rules, player eligibility, round outcomes, and state transitions |
| [application/](src/rps_bot/application/) | Game actions, language preferences, and update processing |
| [telegram/](src/rps_bot/telegram/) | Polling/webhook receivers, handlers, keyboards, game cards, and the background worker |
| [infrastructure/](src/rps_bot/infrastructure/) | PostgreSQL connections, transactions, migrations, and repositories |
| [locales/](src/rps_bot/locales/) | English and Russian gettext catalogs |
| [migrations/](migrations/) | Versioned SQL files |
| [tests/](tests/) | Unit tests, PostgreSQL integration tests, and Telegram test doubles |

**From a tap to a reveal**

1. The active receiver—Long Polling or the authenticated Webhook HTTP endpoint—saves incoming updates in the PostgreSQL `inbox` before acknowledging them. A unique `update_id` filters duplicates; both modes share the same durable inbox processor and handlers.
2. The application locks the game row, validates the action, and commits the game change, inbox completion, and pending card update together.
3. The worker delivers the `outbox` update outside the transaction. A timed round starts only after Telegram confirms the card is on display. The worker recovers deadlines from PostgreSQL after a restart.
4. Once the final card is delivered, the worker removes temporary votes, round records, and round participation data. It keeps the result, players, and reasons for forfeits.

**Retries and monitoring**

- Processing retries stop at `INBOX_MAX_ATTEMPTS`. The worker removes processed and failed payloads according to `INBOX_RETENTION_SECONDS`.
- Polling and delivery respect Telegram's `retry_after` on HTTP 429. If the first card's delivery is uncertain, the bot avoids sending a duplicate. An unconfirmed game expires after `CREATING_CARD_TIMEOUT_SECONDS` with no result or forfeits.
- Creation limits cover games, duels, and rematches per user per chat. Invalid requests have a separate limit. Ordinary moves do not count against it.
- JSON logs include event, game, round, and update identifiers where applicable. Secrets are redacted. Look for `metrics_snapshot` to inspect queue delays, overdue rounds, delivery delays, HTTP 429 responses, and database errors.

The app container runs as an unprivileged user. Local Compose uses one database account. For public deployments, use separate migration and runtime roles, limit runtime permissions, enable database TLS, and rotate secrets.

</details>

<details>
<summary><strong>Database migrations</strong></summary>

Run `uv run rps-bot-migrate` locally or `docker compose run --rm app rps-bot-migrate` in Compose. The migration command itself needs only `DATABASE_URL`. You can also set `LOG_LEVEL`.

Add a new `NNNN_description.sql` file for each schema change. The runner records versions and SHA-256 checksums in `schema_migrations` and detects modified or missing migrations on subsequent runs. Leave applied files intact.

</details>

<details>
<summary><strong>Translations and new languages</strong></summary>

Use English gettext IDs with `t(...)`, `tn(...)`, or `N_(...)` for deferred text. Keep command names, callback data, error codes, HTML tags, and placeholders unchanged.

```bash
uv run pybabel extract -F babel.cfg -o src/rps_bot/locales/messages.pot \
  --project="RPS Bot" --version="0.1.0" \
  --copyright-holder="RPS Bot contributors" --msgid-bugs-address="" src/rps_bot
uv run pybabel update -i src/rps_bot/locales/messages.pot -d src/rps_bot/locales -D messages
# Translate the new entries in both en and ru .po files
uv run pybabel compile -d src/rps_bot/locales -D messages
uv run python scripts/check_i18n.py
```

To add a language, register it in `SUPPORTED_LANGUAGES` in [language_codes.py](src/rps_bot/language_codes.py) and `LANGUAGE_METADATA` in [i18n.py](src/rps_bot/i18n.py). Initialize its catalog with `pybabel init` from `messages.pot`, translate the new `LC_MESSAGES/messages.po`, compile it, and extend the localization tests.

</details>

<details>
<summary><strong>Tests, linting, and CI</strong></summary>

Install the locked dependencies with `uv sync --locked` before running the checks.

```bash
uv run pybabel compile -d src/rps_bot/locales -D messages
uv run python scripts/check_i18n.py
uv run python scripts/check_secrets.py
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -m "not integration" -q
```

Integration tests need a **separate PostgreSQL test instance**. Replace the sample connection string with your test credentials.

**Linux and macOS**

```bash
TEST_DATABASE_URL=postgresql://rps:change-me-locally@localhost:5432/postgres uv run pytest -m integration -q
```

**PowerShell**

```powershell
$env:TEST_DATABASE_URL = "postgresql://rps:change-me-locally@localhost:5432/postgres"
uv run pytest -m integration -q
```

[GitHub Actions](.github/workflows/ci.yml) runs the checks, PostgreSQL integration tests, and the app image build. Automated Telegram tests use a Bot API test double. Use the test round above to check live delivery and button behavior.

</details>

---

**[🎮 Add me to your group](https://t.me/rps_dispute_bot?startgroup)** · I'll referee. You bring the pizza. 🍕
