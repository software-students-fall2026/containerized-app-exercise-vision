"""MongoDB storage for the Simon Says web application."""

import logging
import os
from datetime import datetime, timezone

from pymongo import DESCENDING, MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DBNAME = os.getenv("MONGO_DBNAME", "simon_says")

DEFAULT_PLAYER = "Anonymous"

_state = {"client": None}


def get_db():
    """Return the application database, connecting on first use."""
    if _state["client"] is None:
        _state["client"] = MongoClient(MONGO_URI, serverSelectionTimeoutMS=2000)
    return _state["client"].get_database(MONGO_DBNAME)


def set_client(client):
    """Replace the shared MongoDB client, mainly for tests."""
    _state["client"] = client


def now():
    """Return the current UTC time."""
    return datetime.now(timezone.utc)


def clean_player(player):
    """Return a safe display name for a player."""
    if not isinstance(player, str) or not player.strip():
        return DEFAULT_PLAYER
    return player.strip()[:30]


def create_game(game_id, max_rounds, player=None):
    """Store a newly started game."""
    document = {
        "game_id": game_id,
        "player": clean_player(player),
        "max_rounds": max_rounds,
        "rounds_played": 0,
        "best_score": 0,
        "finished": False,
        "started_at": now(),
    }
    try:
        get_db().games.insert_one(document)
    except PyMongoError as error:
        logger.warning("Could not store game %s: %s", game_id, error)
        return False
    return True


def record_attempt(game_id, round_number, attempt):
    """Store the gesture asked for, the gesture detected, and the result."""
    document = {
        "game_id": game_id,
        "round": round_number,
        "gesture": attempt.get("gesture"),
        "simon_says": bool(attempt.get("simon_says")),
        "detected_gesture": attempt.get("detected_gesture"),
        "correct": attempt.get("correct"),
        "score": attempt.get("score", 0),
        "created_at": now(),
    }
    try:
        get_db().attempts.insert_one(document)
    except PyMongoError as error:
        logger.warning("Could not store attempt for %s: %s", game_id, error)
        return False
    return True


def record_round(game_id, score, finished=False):
    """Add a finished round's score to its game."""
    update = {"$inc": {"rounds_played": 1}, "$max": {"best_score": score}}
    if finished:
        update["$set"] = {"finished": True, "finished_at": now()}
    try:
        get_db().games.update_one({"game_id": game_id}, update)
    except PyMongoError as error:
        logger.warning("Could not store round for %s: %s", game_id, error)
        return False
    return True


def get_high_score():
    """Return the best round score across every stored game."""
    try:
        game = get_db().games.find_one(sort=[("best_score", DESCENDING)])
    except PyMongoError as error:
        logger.warning("Could not load high score: %s", error)
        return 0
    return game["best_score"] if game else 0


def get_game_history(limit=10):
    """Return the most recent games, newest first."""
    try:
        cursor = get_db().games.find().sort("started_at", DESCENDING).limit(limit)
        games = list(cursor)
    except PyMongoError as error:
        logger.warning("Could not load game history: %s", error)
        return []
    for game in games:
        game.pop("_id", None)
    return games


def get_statistics():
    """Return overall game and gesture recognition statistics."""
    statistics = {
        "games_played": 0,
        "games_completed": 0,
        "high_score": 0,
        "total_attempts": 0,
        "correct_attempts": 0,
        "incorrect_attempts": 0,
        "inconclusive_attempts": 0,
        "accuracy": 0,
        "gestures_analyzed": 0,
    }

    try:
        db = get_db()

        statistics["games_played"] = db.games.count_documents({})
        statistics["games_completed"] = db.games.count_documents({"finished": True})

        statistics["high_score"] = get_high_score()

        statistics["total_attempts"] = db.attempts.count_documents({})

        statistics["correct_attempts"] = db.attempts.count_documents({"correct": True})

        statistics["incorrect_attempts"] = db.attempts.count_documents(
            {"correct": False}
        )

        statistics["inconclusive_attempts"] = db.attempts.count_documents(
            {"correct": None}
        )

        statistics["gestures_analyzed"] = db.recognitions.count_documents({})

        evaluated_attempts = (
            statistics["correct_attempts"] + statistics["incorrect_attempts"]
        )

        if evaluated_attempts > 0:
            statistics["accuracy"] = round(
                statistics["correct_attempts"] / evaluated_attempts * 100,
                1,
            )

    except PyMongoError as error:
        logger.warning("Could not load statistics: %s", error)

    return statistics
