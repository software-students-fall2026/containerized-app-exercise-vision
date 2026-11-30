"""Unit tests for the web application's MongoDB storage."""

# pylint: disable=redefined-outer-name

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import mongomock
import pytest
from pymongo.errors import PyMongoError

import database


@pytest.fixture
def db():
    """Use an in-memory MongoDB for each test."""
    database.set_client(mongomock.MongoClient())
    yield database.get_db()
    database.set_client(None)


@pytest.fixture
def broken_db():
    """Use a client whose every collection call fails."""
    collection = MagicMock()
    for name in (
        "insert_one",
        "update_one",
        "find_one",
        "find",
        "count_documents",
        "create_index",
    ):
        getattr(collection, name).side_effect = PyMongoError("down")
    client = MagicMock()
    client.get_database.return_value.__getitem__.return_value = collection
    client.admin.command.side_effect = PyMongoError("down")
    database.set_client(client)
    yield client
    database.set_client(None)


def attempt(gesture="fist", correct=True, detected="fist", score=1):
    """Build attempt data for a test."""
    return {
        "gesture": gesture,
        "simon_says": True,
        "detected_gesture": detected,
        "correct": correct,
        "score": score,
    }


def play_game(game_id, scores, player=None, finish=True):
    """Store a game made of rounds with the given scores."""
    database.create_game(game_id, len(scores), player)
    number = 1
    best = 0
    for score in scores:
        database.record_round(game_id, number, score)
        best = max(best, score)
        number += 1
    if finish:
        database.finish_game(game_id, best)


def test_get_client_creates_client_once():
    """The client is created lazily and then reused."""
    database.set_client(None)
    with patch("database.MongoClient") as mongo_client:
        first = database.get_client()
        second = database.get_client()
    database.set_client(None)

    assert first is second
    mongo_client.assert_called_once_with(
        database.MONGO_URI,
        serverSelectionTimeoutMS=database.MONGO_TIMEOUT_MS,
    )


def test_close_client():
    """Closing the client forgets it."""
    client = MagicMock()
    database.set_client(client)

    database.close_client()
    database.close_client()

    client.close.assert_called_once()


def test_get_db_uses_configured_name(db):
    """The database name comes from configuration."""
    assert db.name == database.MONGO_DBNAME


def test_ping(db):
    """A reachable database answers a ping."""
    assert db is not None
    client = MagicMock()
    database.set_client(client)

    assert database.ping() is True
    client.admin.command.assert_called_once_with("ping")


def test_ping_failure(broken_db):
    """An unreachable database fails a ping."""
    assert broken_db is not None
    assert database.ping() is False


def test_ensure_indexes(db):
    """Indexes are created for the dashboard queries."""
    assert database.ensure_indexes() is True
    assert "game_id_1" in db[database.GAMES].index_information()


def test_ensure_indexes_failure(broken_db):
    """Index creation reports a database failure."""
    assert broken_db is not None
    assert database.ensure_indexes() is False


@pytest.mark.parametrize(
    "player, expected",
    [
        ("Sam", "Sam"),
        ("  Sam  ", "Sam"),
        ("", database.DEFAULT_PLAYER),
        ("   ", database.DEFAULT_PLAYER),
        (None, database.DEFAULT_PLAYER),
        (42, database.DEFAULT_PLAYER),
        ("x" * 50, "x" * database.MAX_PLAYER_LENGTH),
    ],
)
def test_clean_player(player, expected):
    """Player names are trimmed, capped, and defaulted."""
    assert database.clean_player(player) == expected


@pytest.mark.parametrize(
    "limit, expected",
    [
        (5, 5),
        ("7", 7),
        (0, 10),
        (-3, 10),
        (None, 10),
        ("many", 10),
        (5000, database.MAX_LIMIT),
    ],
)
def test_clean_limit(limit, expected):
    """Limits are parsed and kept within bounds."""
    assert database.clean_limit(limit) == expected


def test_serialize():
    """Documents lose their id and get ISO formatted dates."""
    aware = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    naive = datetime(2026, 11, 29, 12, 0)

    result = database.serialize({"_id": 1, "a": aware, "b": naive, "c": 3})

    assert result == {
        "a": "2026-11-29T12:00:00+00:00",
        "b": "2026-11-29T12:00:00+00:00",
        "c": 3,
    }
    assert database.serialize(None) is None


def test_create_game(db):
    """A new game is stored with empty totals."""
    assert database.create_game("g1", 5, "Sam") is True

    game = db[database.GAMES].find_one({"game_id": "g1"})
    assert game["player"] == "Sam"
    assert game["max_rounds"] == 5
    assert game["rounds_played"] == 0
    assert game["total_score"] == 0
    assert game["best_score"] == 0
    assert game["finished"] is False
    assert game["finished_at"] is None
    assert game["started_at"] is not None


def test_create_game_default_player(db):
    """A game without a player name uses the default name."""
    database.create_game("g1", 5)

    game = db[database.GAMES].find_one({"game_id": "g1"})
    assert game["player"] == database.DEFAULT_PLAYER


def test_record_attempt(db):
    """An attempt is stored with its instruction and result."""
    data = attempt(gesture="fist", correct=False, detected="shaka", score=2)

    assert database.record_attempt("g1", 1, data) is True

    stored = db[database.ATTEMPTS].find_one({"game_id": "g1"})
    assert stored["round"] == 1
    assert stored["gesture"] == "fist"
    assert stored["simon_says"] is True
    assert stored["detected_gesture"] == "shaka"
    assert stored["correct"] is False
    assert stored["score"] == 2
    assert stored["created_at"] is not None


def test_record_round_updates_game(db):
    """Finished rounds add to the totals of their game."""
    database.create_game("g1", 3)

    assert database.record_round("g1", 1, 4) is True
    assert database.record_round("g1", 2, 2) is True

    game = db[database.GAMES].find_one({"game_id": "g1"})
    assert game["rounds_played"] == 2
    assert game["total_score"] == 6
    assert game["best_score"] == 4
    assert db[database.ROUNDS].count_documents({"game_id": "g1"}) == 2


def test_finish_game(db):
    """Finishing a game marks it and keeps the best score."""
    database.create_game("g1", 1)
    database.record_round("g1", 1, 3)

    assert database.finish_game("g1", 3) is True

    game = db[database.GAMES].find_one({"game_id": "g1"})
    assert game["finished"] is True
    assert game["finished_at"] is not None
    assert game["best_score"] == 3


def test_get_game(db):
    """A stored game is returned with its rounds in order."""
    assert db is not None
    play_game("g1", [1, 5, 2])

    game = database.get_game("g1")

    assert game["game_id"] == "g1"
    assert "_id" not in game
    scores = []
    for entry in game["rounds"]:
        scores.append(entry["score"])
    assert scores == [1, 5, 2]


def test_get_game_missing(db):
    """An unknown game id returns None."""
    assert db is not None
    assert database.get_game("missing") is None


def test_get_high_score(db):
    """The high score is the best round across all games."""
    assert db is not None
    assert database.get_high_score() == 0

    play_game("g1", [1, 2])
    play_game("g2", [7, 0])
    play_game("g3", [3])

    assert database.get_high_score() == 7


def test_get_game_history_newest_first(db):
    """History lists the newest games first and honors the limit."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for number in range(4):
        play_game(f"g{number}", [number])
        db[database.GAMES].update_one(
            {"game_id": f"g{number}"},
            {"$set": {"started_at": start + timedelta(days=number)}},
        )

    history = database.get_game_history(limit=3)

    ids = []
    for game in history:
        ids.append(game["game_id"])
    assert ids == ["g3", "g2", "g1"]
    assert isinstance(history[0]["started_at"], str)


def test_get_leaderboard(db):
    """The leaderboard ranks finished games by best score."""
    assert db is not None
    play_game("low", [1], "Ann")
    play_game("high", [9], "Bo")
    play_game("tie-small", [5], "Cy")
    play_game("tie-big", [5, 4], "Di")
    play_game("unfinished", [20], "Ed", finish=False)

    board = database.get_leaderboard()

    ids = []
    ranks = []
    for entry in board:
        ids.append(entry["game_id"])
        ranks.append(entry["rank"])
    assert ids == ["high", "tie-big", "tie-small", "low"]
    assert ranks == [1, 2, 3, 4]
    assert board[0]["player"] == "Bo"


def test_get_leaderboard_limit(db):
    """The leaderboard honors its limit."""
    assert db is not None
    for number in range(5):
        play_game(f"g{number}", [number])

    assert len(database.get_leaderboard(limit=2)) == 2


def test_get_recent_attempts(db):
    """Recent attempts are returned newest first."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for number in range(3):
        database.record_attempt("g1", 1, attempt(score=number))
        db[database.ATTEMPTS].update_one(
            {"score": number},
            {"$set": {"created_at": start + timedelta(minutes=number)}},
        )

    attempts = database.get_recent_attempts(limit=2)

    scores = []
    for entry in attempts:
        scores.append(entry["score"])
    assert scores == [2, 1]


def test_get_recent_recognitions(db):
    """Results stored by the machine learning client are readable."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for number in range(3):
        db[database.RECOGNITIONS].insert_one(
            {
                "gesture": f"gesture{number}",
                "created_at": start + timedelta(minutes=number),
            }
        )

    recognitions = database.get_recent_recognitions(limit=2)

    gestures = []
    for entry in recognitions:
        gestures.append(entry["gesture"])
    assert gestures == ["gesture2", "gesture1"]


def test_get_gesture_stats(db):
    """Gesture stats count attempts and accuracy per gesture."""
    assert db is not None
    database.record_attempt("g1", 1, attempt("fist", True))
    database.record_attempt("g1", 1, attempt("fist", True))
    database.record_attempt("g1", 1, attempt("fist", False))
    database.record_attempt("g1", 1, attempt("shaka", False))
    database.record_attempt("g1", 1, attempt("shaka", None, "unknown"))

    stats = database.get_gesture_stats()

    assert stats == [
        {"gesture": "fist", "attempts": 3, "correct": 2, "accuracy": 0.667},
        {"gesture": "shaka", "attempts": 1, "correct": 0, "accuracy": 0.0},
    ]


def test_get_summary_empty(db):
    """An empty database gives a summary of zeros."""
    assert db is not None
    summary = database.get_summary()

    for value in summary.values():
        assert value == 0


def test_get_summary(db):
    """The summary totals games, rounds, attempts, and recognitions."""
    play_game("g1", [4, 2])
    play_game("g2", [6], finish=False)
    database.record_attempt("g1", 1, attempt(correct=True))
    database.record_attempt("g1", 1, attempt(correct=True))
    database.record_attempt("g1", 1, attempt(correct=False))
    database.record_attempt("g1", 1, attempt(correct=None))
    db[database.RECOGNITIONS].insert_one({"gesture": "fist"})

    summary = database.get_summary()

    assert summary == {
        "games_played": 2,
        "games_finished": 1,
        "rounds_played": 3,
        "attempts": 3,
        "correct_attempts": 2,
        "accuracy": 0.667,
        "high_score": 6,
        "average_score": 4.0,
        "recognitions": 1,
    }


def test_writes_survive_database_failure(broken_db):
    """Write helpers report failure instead of raising."""
    assert broken_db is not None
    assert database.create_game("g1", 5) is False
    assert database.record_attempt("g1", 1, attempt()) is False
    assert database.record_round("g1", 1, 3) is False
    assert database.finish_game("g1", 3) is False


def test_reads_survive_database_failure(broken_db):
    """Read helpers return empty results instead of raising."""
    assert broken_db is not None
    assert database.get_game("g1") is None
    assert database.get_high_score() == 0
    assert not database.get_game_history()
    assert not database.get_leaderboard()
    assert not database.get_recent_attempts()
    assert not database.get_recent_recognitions()
    assert not database.get_gesture_stats()
    assert database.get_summary()["games_played"] == 0
