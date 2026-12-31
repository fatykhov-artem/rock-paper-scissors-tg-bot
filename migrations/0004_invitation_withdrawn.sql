ALTER TABLE games
    DROP CONSTRAINT games_finish_reason_check;

ALTER TABLE games
    ADD CONSTRAINT games_finish_reason_check CHECK (
        finish_reason IN (
            'normal',
            'technical',
            'no_eligible_players',
            'no_primary_result',
            'cancelled_by_initiator',
            'invitation_withdrawn',
            'stopped_by_initiator',
            'inactivity',
            'system_failure'
        )
    );
