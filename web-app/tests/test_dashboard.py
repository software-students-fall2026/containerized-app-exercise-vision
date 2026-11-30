"""Tests for the dashboard JSON endpoints."""

# pylint: disable=redefined-outer-name

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import database
from app import app


@pytest.fixture
def api():
    """Return a Flask test client."""
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.fixture
def stored(mongo):
    """Store three games, some attempts, and recognitions."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    games = [("g1", "Ann", [2, 1]), ("g2", "Bo", [6]), ("g3", "Cy", [4, 3])]
    day = 0
    for game_id, player, scores in games:
        database.create_game(game_id, len(scores), player)
        number = 1
        for score in scores:
            database.record_round(game_id, number, score)
            number += 1
        database.finish_game(game_id, max(scores))
        mongo[database.GAMES].update_one(
            {"game_id": game_id},
            {"$set": {"started_at": start + timedelta(days=day)}},
        )
        day += 1

    results = [("fist", True), ("fist", False), ("shaka", True)]
    for gesture, correct in results:
        database.record_attempt(
            "g1",
            1,
            {
                "gesture": gesture,
                "simon_says": True,
                "detected_gesture": gesture,
                "correct": correct,
                "score": 1,
            },
        )

    for number in range(3):
        mongo[database.RECOGNITIONS].insert_one(
            {
                "gesture": f"gesture{number}",
                "created_at": start + timedelta(minutes=number),
            }
        )
    return mongo


def test_summary(api, stored):
    """The summary endpoint returns overall totals."""
    assert stored is not None
    response = api.get("/api/dashboard/summary")
    data = response.get_json()

    assert response.status_code == 200
    assert data["games_played"] == 3
    assert data["games_finished"] == 3
    assert data["rounds_played"] == 5
    assert data["high_score"] == 6
    assert data["attempts"] == 3
    assert data["correct_attempts"] == 2
    assert data["recognitions"] == 3


def test_summary_empty(api):
    """The summary endpoint works on an empty database."""
    data = api.get("/api/dashboard/summary").get_json()

    assert data["games_played"] == 0
    assert data["high_score"] == 0


def test_leaderboard(api, stored):
    """The leaderboard endpoint ranks games by best score."""
    assert stored is not None
    data = api.get("/api/dashboard/leaderboard").get_json()

    players = []
    for entry in data["leaderboard"]:
        players.append(entry["player"])
    assert players == ["Bo", "Cy", "Ann"]
    assert data["leaderboard"][0]["rank"] == 1
    assert data["leaderboard"][0]["best_score"] == 6


def test_leaderboard_limit(api, stored):
    """The leaderboard endpoint honors the limit parameter."""
    assert stored is not None
    data = api.get("/api/dashboard/leaderboard?limit=1").get_json()

    assert len(data["leaderboard"]) == 1


def test_invalid_limit_uses_default(api, stored):
    """A limit that is not a number falls back to the default."""
    assert stored is not None
    data = api.get("/api/dashboard/leaderboard?limit=abc").get_json()

    assert len(data["leaderboard"]) == 3


def test_history(api, stored):
    """The history endpoint lists the newest games first."""
    assert stored is not None
    data = api.get("/api/dashboard/history?limit=2").get_json()

    ids = []
    for game in data["history"]:
        ids.append(game["game_id"])
    assert ids == ["g3", "g2"]
    assert "_id" not in data["history"][0]


def test_game_detail(api, stored):
    """The game endpoint returns one game with its rounds."""
    assert stored is not None
    response = api.get("/api/dashboard/games/g3")
    data = response.get_json()

    scores = []
    for entry in data["rounds"]:
        scores.append(entry["score"])
    assert response.status_code == 200
    assert data["player"] == "Cy"
    assert scores == [4, 3]


def test_game_detail_missing(api):
    """An unknown game id returns 404."""
    response = api.get("/api/dashboard/games/missing")

    assert response.status_code == 404
    assert response.get_json() == {"error": "Game not found"}


def test_gestures(api, stored):
    """The gestures endpoint returns accuracy for each gesture."""
    assert stored is not None
    data = api.get("/api/dashboard/gestures").get_json()

    assert data["gestures"] == [
        {"gesture": "fist", "attempts": 2, "correct": 1, "accuracy": 0.5},
        {"gesture": "shaka", "attempts": 1, "correct": 1, "accuracy": 1.0},
    ]


def test_attempts(api, stored):
    """The attempts endpoint returns recent attempts."""
    assert stored is not None
    data = api.get("/api/dashboard/attempts?limit=2").get_json()

    assert len(data["attempts"]) == 2
    assert data["attempts"][0]["game_id"] == "g1"


def test_recognitions(api, stored):
    """The recognitions endpoint returns machine learning results."""
    assert stored is not None
    data = api.get("/api/dashboard/recognitions?limit=2").get_json()

    gestures = []
    for entry in data["recognitions"]:
        gestures.append(entry["gesture"])
    assert gestures == ["gesture2", "gesture1"]


def test_overview(api, stored):
    """The overview endpoint combines every dashboard section."""
    assert stored is not None
    response = api.get("/api/dashboard")
    data = response.get_json()

    assert response.status_code == 200
    assert sorted(data) == [
        "gestures",
        "history",
        "leaderboard",
        "recognitions",
        "summary",
    ]
    assert data["summary"]["games_played"] == 3
    assert len(data["leaderboard"]) == 3
    assert len(data["history"]) == 3
    assert len(data["recognitions"]) == 3


def test_overview_limit(api, stored):
    """The overview endpoint applies the limit to each list."""
    assert stored is not None
    data = api.get("/api/dashboard?limit=1").get_json()

    assert len(data["leaderboard"]) == 1
    assert len(data["history"]) == 1
    assert len(data["recognitions"]) == 1


def test_health_ok(api):
    """The health endpoint reports a reachable database."""
    with patch("dashboard.database.ping", return_value=True):
        response = api.get("/api/dashboard/health")

    assert response.status_code == 200
    assert response.get_json() == {"database": "ok"}


def test_health_unavailable(api):
    """The health endpoint reports an unreachable database."""
    with patch("dashboard.database.ping", return_value=False):
        response = api.get("/api/dashboard/health")

    assert response.status_code == 503
    assert response.get_json() == {"database": "unavailable"}
