"""Flask web application for the Simon Says game."""

import os
import uuid

import requests
from flask import Flask, render_template, request, jsonify

import database
from game_logic import Game

app = Flask(__name__)

# machine learning client URL
ML_CLIENT_URL = os.getenv("ML_CLIENT_URL", "http://localhost:5001")

# temporary game storage
games = {}

MAX_RETRIES = 2
MAX_ROUNDS = 5


def store_attempt(game_id, round_number, attempt, round_over, game):
    """Save an instruction result and any round or game it finished."""
    database.record_attempt(game_id, round_number, attempt)

    if round_over:
        database.record_round(game_id, attempt["score"], game.rounds_left == 0)


@app.route("/")
def home():
    """Display the Simon Says homepage."""
    return render_template("index.html")


@app.route("/api/game/start", methods=["POST"])
def start_game():
    """Create a new game session."""
    data = request.get_json(silent=True) or {}
    game_id = str(uuid.uuid4())
    player = database.clean_player(data.get("player"))

    games[game_id] = {
        "game": Game(max_rounds=MAX_ROUNDS),
        "retries": 0,
        "player": player,
    }

    database.create_game(game_id, MAX_ROUNDS, player)

    return jsonify(
        {
            "game_id": game_id,
            "max_rounds": MAX_ROUNDS,
            "best_score": 0,
            "high_score": database.get_high_score(),
            "player": player,
        }
    )


@app.route("/api/game/reset", methods=["POST"])
def reset_game():
    """Reset the current game and continue it under a new game id."""
    data = request.get_json(silent=True) or {}
    old_game_id = data.get("game_id")

    entry = games.pop(old_game_id, None)

    if entry is None:
        return jsonify({"error": "Game not found"}), 404

    game = entry["game"]

    message = game.reset()
    entry["retries"] = 0

    player = entry.get("player")

    new_game_id = str(uuid.uuid4())
    games[new_game_id] = entry
    database.create_game(new_game_id, game.max_rounds, player)

    return jsonify(
        {
            "reset": True,
            "previous_game_id": old_game_id,
            "game_id": new_game_id,
            "max_rounds": game.max_rounds,
            "best_score": game.best_score,
            "high_score": database.get_high_score(),
            "player": player,
            "message": message,
        }
    )


@app.route("/api/round/start", methods=["POST"])
def start_round():
    """Start the next round."""
    data = request.get_json(silent=True) or {}
    entry = games.get(data.get("game_id"))

    if entry is None:
        return jsonify({"error": "Game not found"}), 404

    game = entry["game"]

    if game.cr is not None:
        return jsonify({"error": "Round already active"}), 409

    if game.rounds_left <= 0:
        return jsonify(
            {
                "game_over": True,
                "best_score": game.best_score,
            }
        )

    game.start_round()
    entry["retries"] = 0

    return jsonify(
        {
            "round": game.max_rounds - game.rounds_left,
            "max_rounds": game.max_rounds,
            "score": 0,
            "best_score": game.best_score,
            "game_over": False,
        }
    )


@app.route("/api/instruction", methods=["GET"])
def get_instruction():
    """Generate the next Simon Says command."""
    game_id = request.args.get("game_id")
    entry = games.get(game_id)

    if entry is None:
        return jsonify({"error": "Game not found"}), 404

    game = entry["game"]

    if game.cr is None:
        return jsonify({"error": "No active round"}), 400

    if game.cr.gesture is not None:
        return jsonify({"error": "Instruction already active"}), 409

    game.take_instruction()
    entry["retries"] = 0

    return jsonify(
        {
            "gesture": game.cr.gesture,
            "simon_says": game.cr.simon_says,
            "score": game.cr.score,
        }
    )


@app.route("/api/recognize", methods=["POST"])
def recognize():  # pylint: disable=too-many-return-statements
    """Send a webcam image to the ML client and evaluate the result."""
    game_id = request.form.get("game_id")
    entry = games.get(game_id)

    if entry is None:
        return jsonify({"error": "Game not found"}), 404

    game = entry["game"]

    if game.cr is None or game.cr.gesture is None:
        return jsonify({"error": "No active instruction"}), 400

    if "image" not in request.files:
        return jsonify({"error": "No image provided"}), 400

    image = request.files["image"]
    round_number = game.max_rounds - game.rounds_left
    attempt = {
        "gesture": game.cr.gesture,
        "simon_says": game.cr.simon_says,
        "detected_gesture": None,
        "correct": None,
        "score": game.cr.score,
    }

    try:
        response = requests.post(
            f"{ML_CLIENT_URL}/recognize",
            files={
                "image": (
                    "capture.jpg",
                    image.read(),
                    "image/jpeg",
                )
            },
            timeout=10,
        )

        response.raise_for_status()
        detected_gesture = response.json()["gesture"]

        if not isinstance(detected_gesture, str):
            raise ValueError("Invalid gesture response")

    except (requests.RequestException, ValueError, KeyError, TypeError):
        return jsonify({"error": "Machine learning client unavailable"}), 502

    # retry if the gesture could not be recognized
    if detected_gesture == "unknown":
        if entry["retries"] < MAX_RETRIES:
            entry["retries"] += 1

            return jsonify(
                {
                    "retry": True,
                    "gesture": "unknown",
                    "attempt": entry["retries"],
                    "message": "Gesture unclear. Please try again.",
                }
            )

        # skip an inconclusive instruction without awarding points
        game.cr.gesture = None
        entry["retries"] = 0

        attempt["detected_gesture"] = detected_gesture
        store_attempt(game_id, round_number, attempt, False, game)

        return jsonify(
            {
                "retry": False,
                "inconclusive": True,
                "round_over": False,
                "game_over": False,
                "score": game.cr.score,
                "message": "Gesture could not be recognized. Instruction skipped.",
            }
        )

    # evaluate the recognized gesture using game logic
    previous_score = game.cr.score

    message = game.score_gesture(detected_gesture)

    correct = game.cr is not None
    round_over = not correct

    score = game.cr.score if correct else previous_score

    entry["retries"] = 0

    attempt["detected_gesture"] = detected_gesture
    attempt["correct"] = correct
    attempt["score"] = score
    store_attempt(game_id, round_number, attempt, round_over, game)

    return jsonify(
        {
            "retry": False,
            "inconclusive": False,
            "detected_gesture": detected_gesture,
            "correct": correct,
            "score": score,
            "best_score": game.best_score,
            "round_over": round_over,
            "game_over": round_over and game.rounds_left == 0,
            "message": message,
        }
    )


@app.route("/api/game/state", methods=["GET"])
def game_state():
    """Return the current game state."""
    game_id = request.args.get("game_id")
    entry = games.get(game_id)

    if entry is None:
        return jsonify({"error": "Game not found"}), 404

    game = entry["game"]

    return jsonify(
        {
            "round": game.max_rounds - game.rounds_left,
            "max_rounds": game.max_rounds,
            "rounds_left": game.rounds_left,
            "score": game.cr.score if game.cr else 0,
            "best_score": game.best_score,
            "round_active": game.cr is not None,
            "game_over": game.rounds_left == 0 and game.cr is None,
        }
    )


@app.route("/dashboard")
def dashboard():
    """Display the game history and analytics dashboard."""
    return render_template("dashboard.html")


@app.route("/api/history", methods=["GET"])
def game_history():
    """Return recent games stored in MongoDB."""
    return jsonify({"games": database.get_game_history(limit=20)})


@app.route("/api/statistics", methods=["GET"])
def statistics():
    """Return overall game and recognition statistics."""
    return jsonify(database.get_statistics())


if __name__ == "__main__":
    app.run(debug=True)
