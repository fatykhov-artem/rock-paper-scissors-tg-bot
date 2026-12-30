# SQL migrations

Versioned SQL migrations for PostgreSQL without an ORM.

Rules:

- File name: `NNNN_lowercase_description.sql`, for example `0001_create_games.sql`.
- Versions are four digits and must be unique.
- The migration runner creates and maintains `schema_migrations`, including a SHA-256 checksum.
- Each migration and its `schema_migrations` insert run in one transaction.
- Never edit or remove an already applied migration; the runner rejects checksum or missing-file drift.
- Add a new version instead of changing history.
- Game tables are intentionally absent at the bootstrap stage.

Apply migrations from the repository root:

```bash
uv run rps-bot-migrate
```

In Docker Compose the application runs this command before starting long polling.
