from __future__ import annotations

from rps_bot.i18n import t

SEPARATOR = "⋯⋯⋯⋯⋯⋯⋯⋯⋯⋯"

# Commands and navigation


def PRIVATE_GAME_INSTRUCTION() -> str:
    return t("🎮 Add me to a group and send /game there")


def PRIVATE_DUEL_INSTRUCTION() -> str:
    return t("⚔️ In a group, reply with /duel to your opponent's message.")


def PRIVATE_STOP_INSTRUCTION() -> str:
    return t("⛔ In a group, reply with /stop to your game card.")


def PING_TEXT() -> str:
    return t("🏓 Bot is online")


def PING_DONE_TEXT() -> str:
    return t("✅ Button works")


def UNKNOWN_COMMAND_TEXT() -> str:
    return t("I don't know that command. See /help for the command list.")


def HELP_GROUP_FALLBACK_TEXT() -> str:
    return t("📖 Open a private chat with me and send /help")


# Configuration


def LOBBY_ALREADY_OPEN() -> str:
    return t("👥 Sign-up is already open")


def CORRUPT_CONFIG() -> str:
    return t("Open settings and check the mode and round time")


def CONFIG_FINISHED_GROUP() -> str:
    return t("Setup is already complete. Open the game card.")


def CONFIG_FINISHED_DUEL() -> str:
    return t("Duel setup is already complete")


def CONFIG_TIME_EXPIRED_GROUP() -> str:
    return t("⌛ Setup time is over. Start again with /game")


def CONFIG_TIME_EXPIRED_DUEL() -> str:
    return t("⌛ Setup time is over. Start again with /duel")


def GAME_ALREADY_CANCELLED() -> str:
    return t("The game has already been cancelled")


def CANNOT_CANCEL_NOW() -> str:
    return t("The game cannot be cancelled right now")


# Lobby


def JOINED() -> str:
    return t("🎮 You're in!")


def ALREADY_IN() -> str:
    return t("You're already in the game")


def LOBBY_FULL() -> str:
    return t("All spots are taken. Try again later.")


def LEFT_LOBBY() -> str:
    return t("You left the player list")


def NOT_IN_GAME() -> str:
    return t("You're not on the player list")


def GAME_ALREADY_STARTED() -> str:
    return t("The game has already started")


def NEED_TWO_PLAYERS() -> str:
    return t("👥 Invite at least one more player")


def FINISH_SETUP_FIRST() -> str:
    return t("First press “Create game” in settings.")


def CANNOT_START_NOW() -> str:
    return t("The game cannot be started right now")


def GAME_STARTED_CANT_JOIN() -> str:
    return t("The game has already started. Join the next one!")


def JOIN_ONLY_OPEN_LOBBY() -> str:
    return t("You can join only while sign-up is open.")


def LEAVE_ONLY_BEFORE_START() -> str:
    return t("You can leave without forfeiting only before the game starts.")


# Rounds and surrender


def VOTE_ACCEPTED(sign: str) -> str:
    return t("🎯 Your choice is accepted · {sign}", sign=sign)


def VOTE_ALREADY() -> str:
    return t("Your choice is already accepted")


def VOTE_LOCKED() -> str:
    return t("🔒 You've already made your choice. It cannot be changed.")


def ROUND_NOT_STARTED() -> str:
    return t("⏳ The round hasn't started yet")


def ROUND_ALREADY_FINISHED() -> str:
    return t("This round has already ended")


def NOT_IN_ROUND() -> str:
    return t("You're not playing in this round")


def CANNOT_SURRENDER_NOW() -> str:
    return t("You cannot surrender right now")


def SURRENDER_CONFIRM_IN_DM() -> str:
    return t("🏳️ Confirm your surrender in a private chat with me.")


def SURRENDER_CONFIRMED() -> str:
    return t("🏳️ You surrendered. A technical loss has been recorded.")


def SURRENDER_CANCELLED() -> str:
    return t("🎮 You're staying in the game!")


def SURRENDER_ALREADY_CONFIRMED() -> str:
    return t("Surrender is already confirmed")


def SURRENDER_ALREADY() -> str:
    return t("You've already surrendered in this round")


def STOP_ONLY_ACTIVE() -> str:
    return t("Only a started game can be stopped.")


def CANNOT_STOP_NOW() -> str:
    return t("The game cannot be stopped right now")


def GAME_ALREADY_FINISHED() -> str:
    return t("The game has already ended")


# Final and rematch


def REMATCH_CREATED() -> str:
    return t("🔄 Rematch created!")


def REMATCH_ONLY_FINISHED() -> str:
    return t("A rematch can be started after the game ends.")


def REMATCH_CANNOT_NOW() -> str:
    return t("Rematch is unavailable right now")


# Duel


def INVITE_ALREADY_SENT() -> str:
    return t("The challenge has already been sent")


def INVITE_ACCEPTED() -> str:
    return t("⚔️ Challenge accepted! Starting the duel.")


def INVITE_ALREADY_ACCEPTED() -> str:
    return t("The challenge has already been accepted")


def INVITE_ALREADY_DECLINED() -> str:
    return t("The challenge has already been declined")


def INVITE_ALREADY_WITHDRAWN() -> str:
    return t("The challenge has already been withdrawn")


def DUEL_ALREADY_STARTED() -> str:
    return t("The duel has already started")


def INVITE_NOT_ACTIVE() -> str:
    return t("This invitation is no longer active")


def CANNOT_HANDLE_INVITE() -> str:
    return t("The challenge cannot be answered right now")


def DUEL_CONFIG_FINISHED() -> str:
    return t("Duel setup is already complete")


def DUEL_NEED_REPLY() -> str:
    return t("⚔️ Reply with /duel to your opponent's message.")


def DUEL_AUTHOR_UNKNOWN() -> str:
    return t("I can't see who sent that message. Reply /duel to the player's own message")


def DUEL_CANT_BOT() -> str:
    return t("A bot cannot be challenged. Choose another opponent.")


def DUEL_CANT_SELF() -> str:
    return t("You can't play yourself. Reply /duel to a friend's message.")


# /stop and rate limits


def STOP_GAME_NOT_FOUND() -> str:
    return t("Game not found. Check the code and chat topic.")


def STOP_REPLY_OR_CODE() -> str:
    return t("Reply /stop to the game card or specify the code, e.g. /stop #A1B2")


def STOP_NO_ACTIVE() -> str:
    return t("You have no active games in this chat.")


def STOP_MULTIPLE(codes: str, example_code: str) -> str:
    return t(
        "You have several games · {codes}. Reply /stop to the right card or send "
        "/stop #{example_code}",
        codes=codes,
        example_code=example_code,
    )


def STOP_STOPPED(code: str) -> str:
    return t("⛔ Game #{code} stopped", code=code)


def RATE_LIMIT_CREATE_TEXT() -> str:
    return t("Too many new games. Try again a bit later.")


def RATE_LIMIT_INVALID_TEXT() -> str:
    return t("Too many requests. Wait a bit.")


# Permissions and action validity


def PERM_CONFIG() -> str:
    return t("Only the game creator can change settings.")


def PERM_START() -> str:
    return t("Only the game creator can start the game.")


def PERM_CANCEL() -> str:
    return t("Only the game creator can cancel the game.")


def PERM_STOP() -> str:
    return t("Only the game creator can stop the game.")


def LEAVE_INITIATOR() -> str:
    return t("You created the game. To close sign-up, press “Cancel game”.")


def SURRENDER_ONLY_PARTICIPANT() -> str:
    return t("Only a participant of the current round can surrender.")


def INVITE_ONLY_INVITED() -> str:
    return t("Only the challenged player can answer the duel.")


def REMATCH_ONLY_INITIATOR() -> str:
    return t("Only the creator of the previous game can start a rematch.")


def PERM_DEFAULT() -> str:
    return t("You can't use this action.")


def STALE_BUTTON() -> str:
    return t("⌛ This button is outdated. Open the current game card.")


def FOREIGN_STALE_BUTTON() -> str:
    return t("This button is unavailable to you or outdated.")


def INVALID_BUTTON() -> str:
    return t("This button doesn't work. Open the game card.")


def MESSAGE_UNAVAILABLE() -> str:
    return t("The message is no longer available.")


def ACTION_STALE() -> str:
    return t("⌛ This action is outdated. Open the current game card.")


def ACTION_PROCESSED() -> str:
    return t("Done, the action has already been completed.")


def GAME_NOT_FOUND_CALLBACK() -> str:
    return t("Game not found.")


def ACTION_UNAVAILABLE() -> str:
    return t("This action is unavailable right now.")


# Personal details


def DETAILS_DM_UNAVAILABLE() -> str:
    return t("Open a private chat with me, send /start, and press the list button again")


def DETAILS_SNAPSHOT_UNAVAILABLE() -> str:
    return t("These results are no longer available. Open the current game card")


# Creation failure


def CREATION_FAILED_TITLE() -> str:
    return t("Game not created")


def CREATION_FAILED_GROUP_REASON() -> str:
    return t("Could not confirm the card was sent. Start a new game with /game.")


def CREATION_FAILED_DUEL_REASON() -> str:
    return t("Could not confirm the card was sent. Reply /duel to your opponent's message.")


# Language selection and group administration


def LANGUAGE_SELECTION_TEXT() -> str:
    return (
        "🌍 <b>Welcome to Rock Paper Scissors!</b>\n\n<i>Choose your language to get started.</i>"
    )


def LANGUAGE_MENU_PRIVATE() -> str:
    return t("🌍 <b>Language</b>\n\n<i>Choose your language.</i>")


def LANGUAGE_MENU_GROUP() -> str:
    return t(
        "🌍 <b>Group language</b>\n\n"
        "<i>Choose the language for public game cards and notifications.</i>"
    )


def LANGUAGE_UPDATED() -> str:
    return t("Language updated.")


def LANGUAGE_ADMIN_ONLY() -> str:
    return t("Only group administrators can change the group language.")


def LANGUAGE_UNSUPPORTED() -> str:
    return t("Unsupported language.")
