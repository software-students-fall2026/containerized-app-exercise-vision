"""Unit tests for the Simon Says Flask application."""

# pylint: disable=redefined-outer-name

import io
from unittest.mock import patch

import pytest
import requests

from app import app, games
from game_logic import GESTURES


@pytest.fixture
def client():
    """Create an isolated Flask test client."""
    app.config["TESTING"] = True
    games.clear()

    with app.test_client() as test_client:
        yield test_client

    games.clear()


@pytest.fixture
def game_id(client):
    """Create a new game for testing."""
    response = client.post("/api/game/start")
    return response.get_json()["game_id"]


@pytest.fixture
def active_game(client, game_id):
    """Create a game with an active round."""
    client.post(
        "/api/round/start",
        json={"game_id": game_id},
    )

    return game_id


def set_instruction(game_id, gesture, simon_says=True):
    """Set a predictable instruction for testing."""
    current_round = games[game_id]["game"].cr
    current_round.gesture = gesture
    current_round.simon_says = simon_says


def submit_image(client, game_id):
    """Submit a mock webcam image."""
    return client.post(
        "/api/recognize",
        data={
            "game_id": game_id,
            "image": (io.BytesIO(b"mock image"), "capture.jpg"),
        },
        content_type="multipart/form-data",
    )


def mock_prediction(mock_post, gesture):
    """Configure a simulated ML response."""
    mock_post.return_value.json.return_value = {"gesture": gesture}


def test_homepage(client):
    """Check that the homepage loads successfully."""
    response = client.get("/")

    assert response.status_code == 200
    assert b"Simon Says Camera Challenge" in response.data


def test_start_game(client):
    """Check that a new game is initialized."""
    response = client.post("/api/game/start")
    data = response.get_json()

    assert response.status_code == 200
    assert data["game_id"] in games
    assert data["max_rounds"] == 5
    assert data["best_score"] == 0


def test_unique_game_ids(client):
    """Check that each game has a unique identifier."""
    first = client.post("/api/game/start").get_json()
    second = client.post("/api/game/start").get_json()

    assert first["game_id"] != second["game_id"]


def test_start_round(client, game_id):
    """Check that the first round starts correctly."""
    response = client.post(
        "/api/round/start",
        json={"game_id": game_id},
    )

    data = response.get_json()

    assert response.status_code == 200
    assert data["round"] == 1
    assert data["score"] == 0
    assert data["game_over"] is False


def test_start_round_invalid_game(client):
    """Reject an invalid game identifier."""
    response = client.post(
        "/api/round/start",
        json={"game_id": "invalid"},
    )

    assert response.status_code == 404


def test_duplicate_round(client, active_game):
    """Prevent starting another active round."""
    response = client.post(
        "/api/round/start",
        json={"game_id": active_game},
    )

    assert response.status_code == 409


def test_get_instruction(client, active_game):
    """Check that a valid instruction is returned."""
    response = client.get(f"/api/instruction?game_id={active_game}")

    data = response.get_json()

    assert response.status_code == 200
    assert data["gesture"] in GESTURES
    assert isinstance(data["simon_says"], bool)


def test_instruction_invalid_game(client):
    """Reject an instruction request for an invalid game."""
    response = client.get("/api/instruction?game_id=invalid")

    assert response.status_code == 404


def test_instruction_without_round(client, game_id):
    """Require an active round before issuing instructions."""
    response = client.get(f"/api/instruction?game_id={game_id}")

    assert response.status_code == 400


def test_duplicate_instruction(client, active_game):
    """Prevent replacing an unscored instruction."""
    client.get(f"/api/instruction?game_id={active_game}")

    response = client.get(f"/api/instruction?game_id={active_game}")

    assert response.status_code == 409


@patch("app.requests.post")
def test_correct_gesture(mock_post, client, active_game):
    """Award a point for a correct Simon Says gesture."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "fist")

    response = submit_image(client, active_game)
    data = response.get_json()

    assert response.status_code == 200
    assert data["correct"] is True
    assert data["score"] == 1
    assert data["round_over"] is False


@patch("app.requests.post")
def test_incorrect_gesture(mock_post, client, active_game):
    """End a round when the player performs the wrong gesture."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "peace_sign")

    response = submit_image(client, active_game)
    data = response.get_json()

    assert data["correct"] is False
    assert data["round_over"] is True


@patch("app.requests.post")
def test_correct_trick_command(mock_post, client, active_game):
    """Award a point for avoiding a trick command."""
    set_instruction(active_game, "fist", False)
    mock_prediction(mock_post, "peace_sign")

    response = submit_image(client, active_game)

    assert response.get_json()["correct"] is True
    assert response.get_json()["score"] == 1


@patch("app.requests.post")
def test_incorrect_trick_command(mock_post, client, active_game):
    """End a round if the player follows a trick command."""
    set_instruction(active_game, "fist", False)
    mock_prediction(mock_post, "fist")

    response = submit_image(client, active_game)

    assert response.get_json()["correct"] is False
    assert response.get_json()["round_over"] is True


@patch("app.requests.post")
def test_unknown_gesture(mock_post, client, active_game):
    """Request another capture when recognition is unclear."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "unknown")

    response = submit_image(client, active_game)
    data = response.get_json()

    assert data["retry"] is True
    assert data["attempt"] == 1


@patch("app.requests.post")
def test_max_retries(mock_post, client, active_game):
    """Skip an instruction after the retry limit."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "unknown")

    submit_image(client, active_game)
    submit_image(client, active_game)

    response = submit_image(client, active_game)
    data = response.get_json()

    assert data["retry"] is False
    assert data["inconclusive"] is True
    assert data["score"] == 0
    assert data["round_over"] is False


@patch("app.requests.post")
def test_no_hand_trick_command(mock_post, client, active_game):
    """Accept no hand for a trick command."""
    set_instruction(active_game, "fist", False)
    mock_prediction(mock_post, "no_hand")

    response = submit_image(client, active_game)

    assert response.get_json()["correct"] is True


@patch("app.requests.post")
def test_no_hand_simon_command(mock_post, client, active_game):
    """Reject no hand for a Simon Says command."""
    set_instruction(active_game, "fist", True)
    mock_prediction(mock_post, "no_hand")

    response = submit_image(client, active_game)

    assert response.get_json()["correct"] is False


@patch("app.requests.post")
def test_ml_unavailable(mock_post, client, active_game):
    """Handle an unavailable ML client."""
    set_instruction(active_game, "fist")

    mock_post.side_effect = requests.ConnectionError()

    response = submit_image(client, active_game)

    assert response.status_code == 502


@patch("app.requests.post")
def test_invalid_ml_response(mock_post, client, active_game):
    """Handle an invalid gesture response."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, None)

    response = submit_image(client, active_game)

    assert response.status_code == 502


def test_missing_image(client, active_game):
    """Reject recognition requests without an image."""
    set_instruction(active_game, "fist")

    response = client.post(
        "/api/recognize",
        data={"game_id": active_game},
    )

    assert response.status_code == 400


def test_recognition_invalid_game(client):
    """Reject recognition for an invalid game."""
    response = submit_image(client, "invalid")

    assert response.status_code == 404


def test_recognition_without_instruction(client, active_game):
    """Require an active instruction before recognition."""
    response = submit_image(client, active_game)

    assert response.status_code == 400


def test_game_state(client, active_game):
    """Return the current game information."""
    response = client.get(f"/api/game/state?game_id={active_game}")

    data = response.get_json()

    assert response.status_code == 200
    assert data["round"] == 1
    assert data["rounds_left"] == 4
    assert data["round_active"] is True


def test_invalid_game_state(client):
    """Reject state requests for an invalid game."""
    response = client.get("/api/game/state?game_id=invalid")

    assert response.status_code == 404


@patch("app.requests.post")
def test_game_completion(mock_post, client, game_id):
    """Check that the game ends after five rounds."""
    mock_prediction(mock_post, "peace_sign")

    for _ in range(5):
        client.post(
            "/api/round/start",
            json={"game_id": game_id},
        )

        set_instruction(game_id, "fist")
        response = submit_image(client, game_id)

    assert response.get_json()["game_over"] is True

    response = client.post(
        "/api/round/start",
        json={"game_id": game_id},
    )

    assert response.get_json()["game_over"] is True


@patch("app.requests.post")
def test_reset(mock_post, client, mongo):
    """Restart a game from the first round under a new game id."""
    old_game_id = client.post("/api/game/start", json={"player": "Sam"}).get_json()[
        "game_id"
    ]

    client.post("/api/round/start", json={"game_id": old_game_id})
    set_instruction(old_game_id, "fist")
    mock_prediction(mock_post, "fist")
    submit_image(client, old_game_id)

    set_instruction(old_game_id, "fist")
    mock_prediction(mock_post, "peace_sign")
    submit_image(client, old_game_id)

    client.post("/api/round/start", json={"game_id": old_game_id})

    response = client.post("/api/game/reset", json={"game_id": old_game_id})
    data = response.get_json()
    new_game_id = data["game_id"]

    assert response.status_code == 200
    assert data["reset"] is True
    assert data["previous_game_id"] == old_game_id
    assert new_game_id != old_game_id
    assert old_game_id not in games
    assert new_game_id in games
    assert data["player"] == "Sam"
    assert data["best_score"] == 0
    assert data["max_rounds"] == 5

    state = client.get(f"/api/game/state?game_id={new_game_id}").get_json()

    assert state["rounds_left"] == 5
    assert state["round_active"] is False

    response = client.post("/api/round/start", json={"game_id": new_game_id})

    assert response.get_json()["round"] == 1

    assert mongo.games.find_one({"game_id": new_game_id})["player"] == "Sam"
    assert mongo.games.find_one({"game_id": old_game_id})["best_score"] == 1

    response = client.post("/api/game/reset", json={"game_id": old_game_id})

    assert response.status_code == 404


def test_start_game_is_stored(client, mongo):
    """Store a new game with its player name."""
    data = client.post("/api/game/start", json={"player": "Sam"}).get_json()

    stored = mongo.games.find_one({"game_id": data["game_id"]})

    assert data["player"] == "Sam"
    assert data["high_score"] == 0
    assert stored["player"] == "Sam"


@patch("app.requests.post")
def test_attempt_is_stored(mock_post, client, active_game, mongo):
    """Store the detected gesture and result of an instruction."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "fist")

    submit_image(client, active_game)

    attempt = mongo.attempts.find_one({"game_id": active_game})

    assert attempt["gesture"] == "fist"
    assert attempt["detected_gesture"] == "fist"
    assert attempt["correct"] is True
    assert attempt["round"] == 1


@patch("app.requests.post")
def test_finished_round_is_stored(mock_post, client, active_game, mongo):
    """Update the stored game when a round ends."""
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "fist")
    submit_image(client, active_game)

    client.get(f"/api/instruction?game_id={active_game}")
    set_instruction(active_game, "fist")
    mock_prediction(mock_post, "peace_sign")
    submit_image(client, active_game)

    game = mongo.games.find_one({"game_id": active_game})

    assert game["rounds_played"] == 1
    assert game["best_score"] == 1
    assert game["finished"] is False
    assert client.post("/api/game/start").get_json()["high_score"] == 1


def test_dashboard_page(client):
    """Check that the dashboard page loads."""
    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b"Game Dashboard" in response.data


def test_empty_game_history(client):
    """Check that an empty database returns no games."""
    response = client.get("/api/history")

    assert response.status_code == 200
    assert response.get_json()["games"] == []


def test_game_history(client):
    """Check that stored games appear in the history."""
    client.post("/api/game/start", json={"player": "Sam"})

    response = client.get("/api/history")
    data = response.get_json()

    assert response.status_code == 200
    assert len(data["games"]) == 1
    assert data["games"][0]["player"] == "Sam"
    assert data["games"][0]["best_score"] == 0
    assert "_id" not in data["games"][0]


def test_empty_statistics(client):
    """Check statistics when no games have been played."""
    response = client.get("/api/statistics")
    data = response.get_json()

    assert response.status_code == 200
    assert data["games_played"] == 0
    assert data["games_completed"] == 0
    assert data["high_score"] == 0
    assert data["total_attempts"] == 0
    assert data["accuracy"] == 0
    assert data["gestures_analyzed"] == 0


def test_statistics_with_games(client, mongo):
    """Check that the statistics API returns stored data."""
    client.post("/api/game/start", json={"player": "Sam"})

    mongo.attempts.insert_many(
        [
            {"correct": True},
            {"correct": True},
            {"correct": True},
            {"correct": False},
            {"correct": None},
        ]
    )

    mongo.recognitions.insert_many(
        [
            {"gesture": "fist"},
            {"gesture": "peace_sign"},
        ]
    )

    response = client.get("/api/statistics")
    data = response.get_json()

    assert response.status_code == 200
    assert data["games_played"] == 1
    assert data["correct_attempts"] == 3
    assert data["incorrect_attempts"] == 1
    assert data["inconclusive_attempts"] == 1
    assert data["total_attempts"] == 5
    assert data["accuracy"] == 75.0
    assert data["gestures_analyzed"] == 2
