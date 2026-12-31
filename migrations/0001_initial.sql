CREATE TABLE games (
    id TEXT PRIMARY KEY CHECK (btrim(id) <> ''),
    public_code TEXT NOT NULL UNIQUE CHECK (btrim(public_code) <> ''),
    chat_id BIGINT NOT NULL,
    thread_id BIGINT,
    message_id BIGINT,
    initiator_id BIGINT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('group', 'duel')),
    mode TEXT CHECK (mode IN ('win', 'lose')),
    round_timeout_seconds INTEGER CHECK (round_timeout_seconds IN (30, 60)),
    round_timeout_selected BOOLEAN NOT NULL DEFAULT FALSE,
    max_players INTEGER NOT NULL CHECK (max_players >= 2),
    inactivity_timeout_seconds INTEGER NOT NULL CHECK (inactivity_timeout_seconds > 0),
    configuring_timeout_seconds INTEGER NOT NULL CHECK (configuring_timeout_seconds > 0),
    status TEXT NOT NULL CHECK (
        status IN (
            'creating',
            'configuring',
            'lobby',
            'duel_pending',
            'in_progress',
            'finished',
            'cancelled',
            'expired'
        )
    ),
    current_round_id TEXT,
    version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
    rounds_count INTEGER NOT NULL DEFAULT 0 CHECK (rounds_count >= 0),
    result_user_id BIGINT,
    result_kind TEXT CHECK (result_kind IN ('normal', 'technical')),
    finish_reason TEXT CHECK (
        finish_reason IN (
            'normal',
            'technical',
            'no_eligible_players',
            'no_primary_result',
            'cancelled_by_initiator',
            'inactivity',
            'system_failure'
        )
    ),
    created_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_activity_at TIMESTAMPTZ,
    rematch_of TEXT REFERENCES games (id),
    invited_user_id BIGINT,
    CHECK (type <> 'duel' OR max_players = 2),
    CHECK (type <> 'duel' OR invited_user_id IS NOT NULL),
    CHECK (type <> 'group' OR invited_user_id IS NULL),
    CHECK ((result_kind IS NULL) = (result_user_id IS NULL)),
    CHECK (
        (status IN ('finished', 'cancelled', 'expired')) = (finished_at IS NOT NULL)
    )
);

CREATE UNIQUE INDEX games_chat_message_unique
    ON games (chat_id, message_id)
    WHERE message_id IS NOT NULL;
CREATE INDEX games_status_idx ON games (status);
CREATE INDEX games_chat_thread_idx ON games (chat_id, thread_id);

CREATE TABLE game_players (
    game_id TEXT NOT NULL REFERENCES games (id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    join_position INTEGER NOT NULL CHECK (join_position >= 0),
    status TEXT NOT NULL CHECK (
        status IN ('joined', 'active', 'eliminated', 'forfeit', 'winner', 'loser', 'no_result')
    ),
    joined_at TIMESTAMPTZ NOT NULL,
    eliminated_round INTEGER CHECK (eliminated_round IS NULL OR eliminated_round >= 1),
    forfeit_reason TEXT CHECK (forfeit_reason IN ('surrender', 'timeout')),
    result_at TIMESTAMPTZ,
    PRIMARY KEY (game_id, user_id),
    CHECK ((status = 'forfeit') = (forfeit_reason IS NOT NULL))
);

CREATE INDEX game_players_user_idx ON game_players (user_id, game_id);

CREATE TABLE rounds (
    id TEXT PRIMARY KEY CHECK (btrim(id) <> ''),
    game_id TEXT NOT NULL REFERENCES games (id) ON DELETE CASCADE,
    number INTEGER NOT NULL CHECK (number >= 1),
    status TEXT NOT NULL CHECK (status IN ('preparing', 'active', 'resolved', 'cancelled')),
    started_at TIMESTAMPTZ,
    deadline_at TIMESTAMPTZ,
    resolved_at TIMESTAMPTZ,
    outcome TEXT CHECK (outcome IN ('draw', 'decided', 'technical', 'no_result')),
    winning_sign TEXT CHECK (winning_sign IN ('rock', 'paper', 'scissors')),
    UNIQUE (game_id, number),
    UNIQUE (game_id, id)
);

CREATE UNIQUE INDEX rounds_one_open_per_game
    ON rounds (game_id)
    WHERE status IN ('preparing', 'active');

ALTER TABLE games
    ADD CONSTRAINT games_current_round_fk
    FOREIGN KEY (id, current_round_id) REFERENCES rounds (game_id, id)
    ON DELETE SET NULL (current_round_id);

CREATE TABLE round_players (
    round_id TEXT NOT NULL,
    user_id BIGINT NOT NULL,
    game_id TEXT NOT NULL,
    round_status TEXT NOT NULL CHECK (
        round_status IN ('active', 'eliminated', 'forfeit', 'winner', 'loser', 'no_result')
    ),
    PRIMARY KEY (round_id, user_id),
    FOREIGN KEY (game_id, user_id) REFERENCES game_players (game_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (game_id, round_id) REFERENCES rounds (game_id, id) ON DELETE CASCADE
);

CREATE INDEX round_players_game_user_idx ON round_players (game_id, user_id);

CREATE TABLE votes (
    round_id TEXT NOT NULL,
    user_id BIGINT NOT NULL,
    sign TEXT NOT NULL CHECK (sign IN ('rock', 'paper', 'scissors')),
    created_at TIMESTAMPTZ NOT NULL,
    vote_order INTEGER NOT NULL CHECK (vote_order >= 0),
    PRIMARY KEY (round_id, user_id),
    FOREIGN KEY (round_id, user_id) REFERENCES round_players (round_id, user_id) ON DELETE CASCADE
);

CREATE FUNCTION reject_vote_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'votes are immutable';
END;
$$;

CREATE TRIGGER votes_immutable
    BEFORE UPDATE ON votes
    FOR EACH ROW
    EXECUTE FUNCTION reject_vote_update();

CREATE TABLE inbox (
    update_id BIGINT PRIMARY KEY,
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    processed_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processed', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0)
);

CREATE INDEX inbox_pending_idx ON inbox (status, received_at, update_id);

CREATE TABLE outbox (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    game_id TEXT NOT NULL REFERENCES games (id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (btrim(kind) <> ''),
    expected_version BIGINT NOT NULL CHECK (expected_version >= 1),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'processing', 'sent', 'failed')
    ),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX outbox_due_idx ON outbox (status, next_attempt_at, id);
CREATE INDEX outbox_game_idx ON outbox (game_id, id);
