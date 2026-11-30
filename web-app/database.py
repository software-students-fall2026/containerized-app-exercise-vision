"""MongoDB storage for the Simon Says web application."""

import logging
import os
from datetime import datetime, timezone

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DBNAME = os.getenv("MONGO_DBNAME", "simon_says")
MONGO_TIMEOUT_MS = int(os.getenv("MONGO_TIMEOUT_MS", "2000"))

GAMES = "games"
ROUNDS = "rounds"
ATTEMPTS = "attempts"
RECOGNITIONS = "recognitions"

DEFAULT_PLAYER = "Anonymous"
MAX_PLAYER_LENGTH = 30
MAX_LIMIT = 100

_state = {"client": None}


def now():
    """Return the current UTC time."""
    return datetime.now(timezone.utc)


def get_client():
    """Return the shared MongoDB client, creating it on first use."""
    if _state["client"] is None:
        _state["client"] = MongoClient(
            MONGO_URI,
            serverSelectionTimeoutMS=MONGO_TIMEOUT_MS,
        )
    return _state["client"]


def set_client(client):
    """Replace the shared MongoDB client, mainly for tests."""
    _state["client"] = client


def close_client():
    """Close and forget the shared MongoDB client."""
    client = _state["client"]
    _state["client"] = None
    if client is not None:
        client.close()


def get_db():
    """Return the application database."""
    return get_client().get_database(MONGO_DBNAME)


def ping():
    """Return True if the database answers a ping."""
    try:
        get_client().admin.command("ping")
    except PyMongoError as error:
        logger.warning("Database ping failed: %s", error)
        return False
    return True


def ensure_indexes():
    """Create the indexes used by the dashboard queries."""
    try:
        db = get_db()
        db[GAMES].create_index([("game_id", ASCENDING)], unique=True)
        db[GAMES].create_index([("best_score", DESCENDING)])
        db[GAMES].create_index([("started_at", DESCENDING)])
        db[ROUNDS].create_index([("game_id", ASCENDING), ("round", ASCENDING)])
        db[ATTEMPTS].create_index([("game_id", ASCENDING)])
        db[ATTEMPTS].create_index([("created_at", DESCENDING)])
        db[RECOGNITIONS].create_index([("created_at", DESCENDING)])
    except PyMongoError as error:
        logger.warning("Could not create indexes: %s", error)
        return False
    return True


def clean_player(player):
    """Return a safe display name for a player."""
    if not isinstance(player, str):
        return DEFAULT_PLAYER
    player = player.strip()
    if not player:
        return DEFAULT_PLAYER
    return player[:MAX_PLAYER_LENGTH]


def clean_limit(limit, default=10):
    """Return a query limit between 1 and MAX_LIMIT."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return default
    if limit < 1:
        return default
    return min(limit, MAX_LIMIT)


def serialize(document):
    """Convert a MongoDB document into JSON-friendly data."""
    if document is None:
        return None
    result = {}
    for key, value in document.items():
        if key == "_id":
            continue
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            value = value.isoformat()
        result[key] = value
    return result


def serialize_all(documents):
    """Convert a sequence of MongoDB documents into JSON-friendly data."""
    result = []
    for document in documents:
        result.append(serialize(document))
    return result


def create_game(game_id, max_rounds, player=None):
    """Store a newly started game."""
    document = {
        "game_id": game_id,
        "player": clean_player(player),
        "max_rounds": max_rounds,
        "rounds_played": 0,
        "total_score": 0,
        "best_score": 0,
        "finished": False,
        "started_at": now(),
        "finished_at": None,
    }
    try:
        get_db()[GAMES].insert_one(document)
    except PyMongoError as error:
        logger.warning("Could not store game %s: %s", game_id, error)
        return False
    return True


def record_attempt(game_id, round_number, attempt):
    """Store the outcome of one instruction.

    The attempt holds the instructed gesture, whether Simon said it,
    the gesture the machine learning client detected, whether the
    player was correct, and the round score after the attempt.
    """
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
        get_db()[ATTEMPTS].insert_one(document)
    except PyMongoError as error:
        logger.warning("Could not store attempt for %s: %s", game_id, error)
        return False
    return True


def record_round(game_id, round_number, score):
    """Store a finished round and update the totals of its game."""
    document = {
        "game_id": game_id,
        "round": round_number,
        "score": score,
        "ended_at": now(),
    }
    try:
        db = get_db()
        db[ROUNDS].insert_one(document)
        db[GAMES].update_one(
            {"game_id": game_id},
            {
                "$inc": {"rounds_played": 1, "total_score": score},
                "$max": {"best_score": score},
            },
        )
    except PyMongoError as error:
        logger.warning("Could not store round for %s: %s", game_id, error)
        return False
    return True


def finish_game(game_id, best_score):
    """Mark a game as finished."""
    try:
        get_db()[GAMES].update_one(
            {"game_id": game_id},
            {
                "$set": {"finished": True, "finished_at": now()},
                "$max": {"best_score": best_score},
            },
        )
    except PyMongoError as error:
        logger.warning("Could not finish game %s: %s", game_id, error)
        return False
    return True


def get_game(game_id):
    """Return one stored game with its rounds, or None."""
    try:
        db = get_db()
        game = db[GAMES].find_one({"game_id": game_id})
        if game is None:
            return None
        rounds = db[ROUNDS].find({"game_id": game_id}).sort("round", ASCENDING)
        result = serialize(game)
        result["rounds"] = serialize_all(rounds)
    except PyMongoError as error:
        logger.warning("Could not load game %s: %s", game_id, error)
        return None
    return result


def get_high_score():
    """Return the best round score across every stored game."""
    try:
        cursor = get_db()[GAMES].find().sort("best_score", DESCENDING).limit(1)
        for game in cursor:
            return game.get("best_score", 0)
    except PyMongoError as error:
        logger.warning("Could not load high score: %s", error)
    return 0


def get_game_history(limit=10):
    """Return the most recent games, newest first."""
    try:
        cursor = (
            get_db()[GAMES]
            .find()
            .sort("started_at", DESCENDING)
            .limit(clean_limit(limit))
        )
        return serialize_all(cursor)
    except PyMongoError as error:
        logger.warning("Could not load game history: %s", error)
        return []


def get_leaderboard(limit=10):
    """Return finished games ranked by best round score."""
    try:
        cursor = (
            get_db()[GAMES]
            .find({"finished": True})
            .sort([("best_score", DESCENDING), ("total_score", DESCENDING)])
            .limit(clean_limit(limit))
        )
        games = serialize_all(cursor)
    except PyMongoError as error:
        logger.warning("Could not load leaderboard: %s", error)
        return []
    rank = 1
    for game in games:
        game["rank"] = rank
        rank += 1
    return games


def get_recent_attempts(limit=20):
    """Return the most recent instruction attempts, newest first."""
    try:
        cursor = (
            get_db()[ATTEMPTS]
            .find()
            .sort("created_at", DESCENDING)
            .limit(clean_limit(limit, 20))
        )
        return serialize_all(cursor)
    except PyMongoError as error:
        logger.warning("Could not load attempts: %s", error)
        return []


def get_recent_recognitions(limit=20):
    """Return the latest results stored by the machine learning client."""
    try:
        cursor = (
            get_db()[RECOGNITIONS]
            .find()
            .sort("created_at", DESCENDING)
            .limit(clean_limit(limit, 20))
        )
        return serialize_all(cursor)
    except PyMongoError as error:
        logger.warning("Could not load recognitions: %s", error)
        return []


def get_gesture_stats():
    """Return attempt counts and accuracy for each instructed gesture."""
    try:
        attempts = list(get_db()[ATTEMPTS].find({"correct": {"$ne": None}}))
    except PyMongoError as error:
        logger.warning("Could not load gesture stats: %s", error)
        return []
    totals = {}
    for attempt in attempts:
        gesture = attempt.get("gesture")
        if gesture not in totals:
            totals[gesture] = {"gesture": gesture, "attempts": 0, "correct": 0}
        totals[gesture]["attempts"] += 1
        if attempt.get("correct"):
            totals[gesture]["correct"] += 1
    stats = []
    for gesture in sorted(totals):
        entry = totals[gesture]
        entry["accuracy"] = round(entry["correct"] / entry["attempts"], 3)
        stats.append(entry)
    return stats


def get_summary():
    """Return overall totals for the dashboard."""
    summary = {
        "games_played": 0,
        "games_finished": 0,
        "rounds_played": 0,
        "attempts": 0,
        "correct_attempts": 0,
        "accuracy": 0,
        "high_score": 0,
        "average_score": 0,
        "recognitions": 0,
    }
    try:
        db = get_db()
        summary["games_played"] = db[GAMES].count_documents({})
        summary["games_finished"] = db[GAMES].count_documents({"finished": True})
        summary["attempts"] = db[ATTEMPTS].count_documents({"correct": {"$ne": None}})
        summary["correct_attempts"] = db[ATTEMPTS].count_documents({"correct": True})
        summary["recognitions"] = db[RECOGNITIONS].count_documents({})
        rounds = list(db[ROUNDS].find())
    except PyMongoError as error:
        logger.warning("Could not load summary: %s", error)
        return summary
    total = 0
    for entry in rounds:
        score = entry.get("score", 0)
        total += score
        summary["high_score"] = max(summary["high_score"], score)
    summary["rounds_played"] = len(rounds)
    if rounds:
        summary["average_score"] = round(total / len(rounds), 2)
    if summary["attempts"]:
        summary["accuracy"] = round(
            summary["correct_attempts"] / summary["attempts"], 3
        )
    return summary
