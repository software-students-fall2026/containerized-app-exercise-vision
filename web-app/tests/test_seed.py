"""Tests for the starter data script."""

# pylint: disable=redefined-outer-name

import random
from unittest.mock import patch

import mongomock
import pytest

import database
import seed


@pytest.fixture
def store():
    """Use an in-memory MongoDB for each test."""
    database.set_client(mongomock.MongoClient())
    yield database.get_db()
    database.set_client(None)


def test_wrong_gesture_is_different():
    """The wrong gesture never equals the instructed gesture."""
    rng = random.Random(1)

    for gesture in seed.GESTURES:
        for _ in range(20):
            assert seed.wrong_gesture(rng, gesture) != gesture


def test_build_attempt_follows_game_rules():
    """Seeded attempts are consistent with the Simon Says rules."""
    rng = random.Random(2)

    for _ in range(100):
        correct = rng.random() < 0.5
        attempt = seed.build_attempt(rng, 3, correct)
        matched = attempt["detected_gesture"] == attempt["gesture"]

        assert attempt["gesture"] in seed.GESTURES
        assert attempt["score"] == 3
        if attempt["simon_says"]:
            assert matched == correct
        else:
            assert matched != correct


def test_seed_round(store):
    """A seeded round stores its attempts, recognitions, and score."""
    database.create_game("g1", 1)

    score = seed.seed_round(random.Random(3), "g1", 1, 5)

    attempts = list(store[database.ATTEMPTS].find({"game_id": "g1"}))
    stored_round = store[database.ROUNDS].find_one({"game_id": "g1"})
    wrong = 0
    for attempt in attempts:
        if not attempt["correct"]:
            wrong += 1
    assert 0 <= score <= 5
    assert len(attempts) == score + 1
    assert wrong == 1
    assert stored_round["score"] == score
    assert store[database.RECOGNITIONS].count_documents({}) == score + 1


def test_seed_game(store):
    """A seeded game is finished and dated in the past."""
    game_id = seed.seed_game(random.Random(4), days_ago=2, max_rounds=3)

    game = store[database.GAMES].find_one({"game_id": game_id})
    rounds = list(store[database.ROUNDS].find({"game_id": game_id}))
    best = 0
    total = 0
    for entry in rounds:
        best = max(best, entry["score"])
        total += entry["score"]
    assert game["finished"] is True
    assert game["player"] in seed.PLAYERS
    assert game["rounds_played"] == 3
    assert game["best_score"] == best
    assert game["total_score"] == total
    assert game["finished_at"] > game["started_at"]
    assert len(rounds) == 3


def test_seed_adds_games(store):
    """Seeding stores the requested number of games."""
    game_ids = seed.seed(games=4, random_seed=5)

    assert len(game_ids) == 4
    assert len(set(game_ids)) == 4
    assert store[database.GAMES].count_documents({"finished": True}) == 4
    assert len(database.get_leaderboard()) == 4
    assert database.get_summary()["games_played"] == 4


def test_seed_is_repeatable(store):
    """The same random seed produces the same scores."""
    seed.seed(games=3, random_seed=6)
    first = []
    for entry in store[database.ROUNDS].find():
        first.append(entry["score"])
    seed.reset()

    seed.seed(games=3, random_seed=6)
    second = []
    for entry in store[database.ROUNDS].find():
        second.append(entry["score"])

    assert first == second


def test_reset(store):
    """Reset deletes every stored document."""
    seed.seed(games=2, random_seed=7)

    deleted = seed.reset()

    assert deleted > 0
    for name in seed.COLLECTIONS:
        assert store[name].count_documents({}) == 0


def test_parse_args_defaults():
    """The command line has sensible defaults."""
    args = seed.parse_args([])

    assert args.games == 12
    assert args.seed is None
    assert args.reset is False


def test_parse_args_options():
    """The command line options are read."""
    args = seed.parse_args(["--games", "3", "--seed", "9", "--reset"])

    assert args.games == 3
    assert args.seed == 9
    assert args.reset is True


def test_main(store, capsys):
    """The script seeds the database and reports what it added."""
    with patch("seed.database.ping", return_value=True):
        code = seed.main(["--games", "2", "--seed", "8"])

    assert code == 0
    assert store[database.GAMES].count_documents({}) == 2
    assert "Added 2 games" in capsys.readouterr().out


def test_main_reset(store, capsys):
    """The reset option clears old data before seeding."""
    seed.seed(games=3, random_seed=1)

    with patch("seed.database.ping", return_value=True):
        code = seed.main(["--games", "1", "--reset"])

    output = capsys.readouterr().out
    assert code == 0
    assert "Deleted" in output
    assert store[database.GAMES].count_documents({}) == 1


def test_main_without_database(store, capsys):
    """The script stops when MongoDB cannot be reached."""
    with patch("seed.database.ping", return_value=False):
        code = seed.main([])

    assert code == 1
    assert store[database.GAMES].count_documents({}) == 0
    assert "Could not reach MongoDB" in capsys.readouterr().out
