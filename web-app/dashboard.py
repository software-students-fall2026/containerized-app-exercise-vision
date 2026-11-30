"""JSON endpoints that serve stored game data to the dashboard."""

from flask import Blueprint, jsonify, request

import database

dashboard = Blueprint("dashboard", __name__, url_prefix="/api/dashboard")


def get_limit(default):
    """Read the limit query parameter."""
    return database.clean_limit(request.args.get("limit"), default)


@dashboard.route("", methods=["GET"])
def overview():
    """Return everything the dashboard needs in one response."""
    return jsonify(
        {
            "summary": database.get_summary(),
            "leaderboard": database.get_leaderboard(get_limit(10)),
            "history": database.get_game_history(get_limit(10)),
            "gestures": database.get_gesture_stats(),
            "recognitions": database.get_recent_recognitions(get_limit(10)),
        }
    )


@dashboard.route("/summary", methods=["GET"])
def summary():
    """Return overall totals."""
    return jsonify(database.get_summary())


@dashboard.route("/leaderboard", methods=["GET"])
def leaderboard():
    """Return finished games ranked by best score."""
    return jsonify({"leaderboard": database.get_leaderboard(get_limit(10))})


@dashboard.route("/history", methods=["GET"])
def history():
    """Return the most recent games."""
    return jsonify({"history": database.get_game_history(get_limit(10))})


@dashboard.route("/games/<game_id>", methods=["GET"])
def game_detail(game_id):
    """Return one stored game with its rounds."""
    game = database.get_game(game_id)

    if game is None:
        return jsonify({"error": "Game not found"}), 404

    return jsonify(game)


@dashboard.route("/gestures", methods=["GET"])
def gestures():
    """Return attempt counts and accuracy for each gesture."""
    return jsonify({"gestures": database.get_gesture_stats()})


@dashboard.route("/attempts", methods=["GET"])
def attempts():
    """Return the most recent instruction attempts."""
    return jsonify({"attempts": database.get_recent_attempts(get_limit(20))})


@dashboard.route("/recognitions", methods=["GET"])
def recognitions():
    """Return the latest results stored by the machine learning client."""
    return jsonify({"recognitions": database.get_recent_recognitions(get_limit(20))})


@dashboard.route("/health", methods=["GET"])
def health():
    """Report whether the database can be reached."""
    if database.ping():
        return jsonify({"database": "ok"})

    return jsonify({"database": "unavailable"}), 503
