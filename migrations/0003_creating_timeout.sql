ALTER TABLE games
    ADD COLUMN creating_timeout_seconds INTEGER NOT NULL DEFAULT 60
        CHECK (creating_timeout_seconds > 0);
