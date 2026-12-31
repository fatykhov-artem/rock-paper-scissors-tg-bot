CREATE TABLE language_preferences (
    scope TEXT NOT NULL CHECK (scope IN ('user', 'chat')),
    subject_id BIGINT NOT NULL,
    language TEXT NOT NULL CHECK (language IN ('en', 'ru')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (scope, subject_id)
);
