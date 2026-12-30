# Rock Paper Scissors Telegram Bot v2

Минимальный асинхронный Telegram-бот на Python 3.14, aiogram 3.34, PostgreSQL 18 и asyncpg.
Текущий этап содержит только технический каркас: конфигурацию, подключение к PostgreSQL,
инфраструктуру SQL-миграций и служебные Telegram-команды. Игровая логика ещё не реализована.

## Стек

| Компонент | Версия |
|---|---|
| Python | 3.14.x |
| aiogram | 3.34.0 |
| PostgreSQL | 18.7 (Docker) |
| asyncpg | 0.32.0 |
| Pydantic Settings | 2.16.x |
| uv | lock-файл `uv.lock` |
| pytest / pytest-asyncio | 9.2.x / 1.5.x |
| Ruff / mypy | 0.17.x / 2.5.x |

## Структура

```text
src/rps_bot/
  main.py                 # запуск long polling и остановка ресурсов
  config.py               # Pydantic Settings
  logging_config.py       # JSON-логи с редактированием секретов
  domain/                 # место для чистых игровых правил (пока пусто)
  application/            # место для сценариев (пока пусто)
  infrastructure/
    database.py           # пул asyncpg, ping при старте, закрытие
    migrations.py         # версионированные SQL-миграции и schema_migrations
  telegram/
    router.py             # сборка Router/Dispatcher
    errors.py             # логирование ошибок обработки updates
    keyboards.py          # inline-кнопка
    messages.py           # HTML-тексты и экранирование
    handlers/
      commands.py         # /start, /help, /ping
      callbacks.py        # проверка callback_query
migrations/               # SQL-файлы NNNN_description.sql
tests/
  unit/                   # конфигурация, обработчики, Telegram-двойник
  integration/            # PostgreSQL, миграции, жизненный цикл
```

## Настройка

1. Создайте отдельного тестового бота через `@BotFather` и не используйте токен v1.
2. Создайте локальный `.env`:

   ```bash
   cp .env.example .env
   ```

3. Заполните `BOT_TOKEN` и при необходимости замените локальный `POSTGRES_PASSWORD`.
   `DATABASE_URL` для Compose подставляется автоматически с хостом `db`.
   Используйте URL-безопасный пароль: он подставляется в DSN без дополнительного кодирования.
4. Не коммитьте `.env`: он исключён из Git.

Параметры:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `BOT_TOKEN` | Токен отдельного тестового бота | обязательно |
| `DATABASE_URL` | PostgreSQL DSN для локального запуска и миграций | обязательно |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `POLLING_TIMEOUT_SECONDS` | Таймаут long polling aiogram | `20` |
| `DB_POOL_MIN_SIZE` | Минимальный размер пула asyncpg | `1` |
| `DB_POOL_MAX_SIZE` | Максимальный размер пула asyncpg | `10` |
| `POSTGRES_DB` | Имя БД в Compose | `rps` |
| `POSTGRES_USER` | Пользователь БД в Compose | `rps` |
| `POSTGRES_PASSWORD` | Пароль БД в Compose | обязателен для Compose |

## Запуск через Docker Compose

```bash
docker compose up --build -d
docker compose logs -f app
```

Контейнер `app` ждёт healthcheck PostgreSQL, выполняет `rps-bot-migrate` и запускает
long polling. Данные хранятся в named volume `postgres_data`. Порт PostgreSQL не публикуется.

Остановка без удаления данных:

```bash
docker compose down
```

Команда `docker compose down -v` удаляет volume с базой данных; используйте её только осознанно.

### Миграции

```bash
uv run rps-bot-migrate      # локально, из корня репозитория
docker compose run --rm app rps-bot-migrate
```

Файлы миграций именуются `NNNN_description.sql`. Уже применённые версии и SHA-256
содержимого хранятся в `schema_migrations`; изменение или удаление применённого файла
обнаруживается при следующем запуске. Игровые таблицы на этом этапе отсутствуют.
Команде миграций нужен только `DATABASE_URL` (и необязательный `LOG_LEVEL`), `BOT_TOKEN`
для неё не требуется.

## Локальный запуск

```bash
uv sync --locked
uv run rps-bot
```

Для локального запуска нужен доступный PostgreSQL по `DATABASE_URL` из `.env`.
Пул проверяется запросом `SELECT 1` при старте и закрывается при остановке.
HTTP-сессия Telegram также закрывается явно. Сигналы остановки обрабатывает aiogram.

## Команды бота

- `/start` — приветствие, описание и inline-кнопка проверки.
- `/help` — справка.
- `/ping` — проверка работы и inline-кнопка.
- Нажатие кнопки редактирует сообщение и отправляет персональный ответ через `callback.answer`.

Команды доступны в личных чатах, группах и супергруппах, в том числе в формате
`/help@bot_username`. Глобального echo сообщений нет. Пользовательские имена экранируются
перед отправкой с `parse_mode=HTML`.

Если в `@BotFather` у бота включён privacy mode и обычные команды в группе не доходят до
бота, используйте команды с упоминанием бота (`/help@bot_username`) либо измените настройку
privacy mode для тестового бота.

## Проверки

```bash
uv run pytest -m "not integration" -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Интеграционные тесты требуют отдельную PostgreSQL и переменную `TEST_DATABASE_URL`:

```bash
# Linux/macOS
TEST_DATABASE_URL=postgresql://rps:change-me-locally@localhost:5432/postgres uv run pytest -m integration -q

# PowerShell
$env:TEST_DATABASE_URL = "postgresql://rps:change-me-locally@localhost:5432/postgres"
uv run pytest -m integration -q
```

Для локальной проверки можно временно поднять отдельный PostgreSQL с портом на loopback.
Автоматические тесты Telegram используют двойник Bot API и не подтверждают реальную
интеграцию с Telegram. Для ручной проверки нужен заполненный `BOT_TOKEN` отдельного
тестового бота и запуск в тестовой группе.
