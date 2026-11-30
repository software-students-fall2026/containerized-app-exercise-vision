"""Tests for storing game results from the Flask routes in MongoDB."""

# pylint: disable=redefined-outer-name

import io
from unittest.mock import MagicMock, patch

import pytest
from pymongo.errors import PyMongoError

import database
from app import MAX_RETRIES, MAX_ROUNDS, app, games


@pytest.fixture
def client():
    """Return a Flask test client with no games in memory."""
    games.clear()
    app.config.update(TESTING=True)
    yield app.test_client()
    games.clear()


def start_game(client, player=None):
    """Start a game and return its id."""
    body = {}
    if player is not None:
        body["player"] = player
    return client.post("/api/game/start", json=body).get_json()["game_id"]


def start_round(client, game_id):
    """Start the next round of a game."""
    client.post("/api/round/start", json={"game_id": game_id})


def submit(client, game_id):
    """Post a mock webcam capture for a game."""
    capture = io.BytesIO(b"mock image")
    form = {"game_id": game_id, "image": (capture, "capture.jpg")}
    return client.post("/api/recognize", data=form, content_type="multipart/form-data")


def play_instruction(client, game_id, gesture, detected, simon_says=True):
    """Set an instruction, submit an image, and return the response data."""
    current_round = games[game_id]["game"].cr
    current_round.gesture = gesture
    current_round.simon_says = simon_says

    with patch("app.requests.post") as mock_post:
        mock_post.return_value.json.return_value = {"gesture": detected}
        response = submit(client, game_id)

    return response.get_json()


def play_round(client, game_id, correct_count):
    """Play a round with some correct instructions and then a miss."""
    start_round(client, game_id)
    for _ in range(correct_count):
        play_instruction(client, game_id, "fist", "fist")
    play_instruction(client, game_id, "fist", "shaka")


def test_start_game_is_stored(client, mongo):
    """Starting a game stores it for the dashboard."""
    game_id = start_game(client)

    stored = mongo[database.GAMES].find_one({"game_id": game_id})

    assert stored["max_rounds"] == MAX_ROUNDS
    assert stored["player"] == database.DEFAULT_PLAYER
    assert stored["finished"] is False


def test_start_game_with_player(client, mongo):
    """A player name sent with a new game is stored and returned."""
    response = client.post("/api/game/start", json={"player": "  Sam "})
    data = response.get_json()

    stored = mongo[database.GAMES].find_one({"game_id": data["game_id"]})

    assert data["player"] == "Sam"
    assert stored["player"] == "Sam"


def test_start_game_without_body(client):
    """Starting a game still works without a JSON body."""
    response = client.post("/api/game/start")
    data = response.get_json()

    assert response.status_code == 200
    assert data["player"] == database.DEFAULT_PLAYER
    assert data["high_score"] == 0


def test_start_game_returns_high_score(client):
    """A new game reports the best score of earlier games."""
    first = start_game(client)
    play_round(client, first, 3)

    data = client.post("/api/game/start").get_json()

    assert data["high_score"] == 3
    assert data["best_score"] == 0


def test_correct_attempt_is_stored(client, mongo):
    """A correct gesture is stored without ending the round."""
    game_id = start_game(client)
    start_round(client, game_id)

    play_instruction(client, game_id, "fist", "fist")

    attempt = mongo[database.ATTEMPTS].find_one({"game_id": game_id})
    assert attempt["round"] == 1
    assert attempt["gesture"] == "fist"
    assert attempt["simon_says"] is True
    assert attempt["detected_gesture"] == "fist"
    assert attempt["correct"] is True
    assert attempt["score"] == 1
    assert mongo[database.ROUNDS].count_documents({}) == 0


def test_not_simon_attempt_is_stored(client, mongo):
    """An instruction without Simon says is stored as such."""
    game_id = start_game(client)
    start_round(client, game_id)

    play_instruction(client, game_id, "fist", "open_palm", simon_says=False)

    attempt = mongo[database.ATTEMPTS].find_one({"game_id": game_id})
    assert attempt["simon_says"] is False
    assert attempt["correct"] is True


def test_wrong_attempt_ends_and_stores_round(client, mongo):
    """A wrong gesture stores the attempt and the finished round."""
    game_id = start_game(client)
    play_round(client, game_id, 2)

    attempts = list(mongo[database.ATTEMPTS].find({"game_id": game_id}))
    stored_round = mongo[database.ROUNDS].find_one({"game_id": game_id})
    stored_game = mongo[database.GAMES].find_one({"game_id": game_id})

    assert len(attempts) == 3
    assert attempts[-1]["correct"] is False
    assert attempts[-1]["detected_gesture"] == "shaka"
    assert attempts[-1]["score"] == 2
    assert stored_round["round"] == 1
    assert stored_round["score"] == 2
    assert stored_game["rounds_played"] == 1
    assert stored_game["total_score"] == 2
    assert stored_game["best_score"] == 2
    assert stored_game["finished"] is False


def test_inconclusive_attempt_is_stored(client, mongo):
    """An instruction skipped after retries is stored without a result."""
    game_id = start_game(client)
    start_round(client, game_id)

    for _ in range(MAX_RETRIES):
        data = play_instruction(client, game_id, "fist", "unknown")
        assert data["retry"] is True
    assert mongo[database.ATTEMPTS].count_documents({}) == 0

    data = play_instruction(client, game_id, "fist", "unknown")

    attempt = mongo[database.ATTEMPTS].find_one({"game_id": game_id})
    assert data["inconclusive"] is True
    assert attempt["detected_gesture"] == "unknown"
    assert attempt["correct"] is None
    assert mongo[database.ROUNDS].count_documents({}) == 0


def test_full_game_is_finished(client, mongo):
    """Playing every round marks the game finished with its best score."""
    game_id = start_game(client, "Sam")
    scores = [1, 4, 0, 2, 3]
    assert len(scores) == MAX_ROUNDS

    for score in scores:
        play_round(client, game_id, score)

    stored_game = mongo[database.GAMES].find_one({"game_id": game_id})
    stored_scores = []
    for entry in mongo[database.ROUNDS].find({"game_id": game_id}).sort("round"):
        stored_scores.append(entry["score"])

    assert stored_scores == scores
    assert stored_game["finished"] is True
    assert stored_game["finished_at"] is not None
    assert stored_game["rounds_played"] == MAX_ROUNDS
    assert stored_game["total_score"] == 10
    assert stored_game["best_score"] == 4
    assert database.get_leaderboard()[0]["player"] == "Sam"


def test_ml_failure_stores_nothing(client, mongo):
    """A failed machine learning request stores no attempt."""
    game_id = start_game(client)
    start_round(client, game_id)
    games[game_id]["game"].cr.gesture = "fist"

    with patch("app.requests.post") as mock_post:
        mock_post.return_value.json.return_value = {}
        response = submit(client, game_id)

    assert response.status_code == 502
    assert mongo[database.ATTEMPTS].count_documents({}) == 0


def test_game_works_when_database_is_down(client):
    """The game keeps working when MongoDB cannot be reached."""
    collection = MagicMock()
    for name in ("insert_one", "update_one", "find"):
        getattr(collection, name).side_effect = PyMongoError("down")
    broken = MagicMock()
    broken.get_database.return_value.__getitem__.return_value = collection
    database.set_client(broken)

    start = client.post("/api/game/start")
    game_id = start.get_json()["game_id"]
    start_round(client, game_id)
    correct = play_instruction(client, game_id, "fist", "fist")
    wrong = play_instruction(client, game_id, "fist", "shaka")

    assert start.status_code == 200
    assert start.get_json()["high_score"] == 0
    assert correct["correct"] is True
    assert wrong["round_over"] is True
