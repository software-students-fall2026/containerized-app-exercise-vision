"""MongoDB storage for gesture recognition results."""

import logging
import os
from datetime import datetime, timezone

from pymongo import DESCENDING, MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DBNAME = os.getenv("MONGO_DBNAME", "simon_says")
MONGO_TIMEOUT_MS = int(os.getenv("MONGO_TIMEOUT_MS", "2000"))

RECOGNITIONS = "recognitions"

NO_HAND = "no_hand"
UNKNOWN = "unknown"
MAX_LIMIT = 100

_state = {"client": None}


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


def get_collection():
    """Return the collection that holds recognition results."""
    return get_client().get_database(MONGO_DBNAME)[RECOGNITIONS]


def ping():
    """Return True if the database answers a ping."""
    try:
        get_client().admin.command("ping")
    except PyMongoError as error:
        logger.warning("Database ping failed: %s", error)
        return False
    return True


def build_record(gesture, image, size_bytes, processing_ms):
    """Describe one analyzed image and its recognized gesture."""
    height = 0
    width = 0
    if image is not None:
        height = int(image.shape[0])
        width = int(image.shape[1])
    return {
        "gesture": gesture,
        "hand_detected": gesture != NO_HAND,
        "recognized": gesture not in (NO_HAND, UNKNOWN),
        "width": width,
        "height": height,
        "size_bytes": int(size_bytes),
        "processing_ms": round(float(processing_ms), 1),
        "created_at": datetime.now(timezone.utc),
    }


def save_recognition(record):
    """Store a recognition record and return its id, or None on failure."""
    try:
        result = get_collection().insert_one(record)
    except PyMongoError as error:
        logger.warning("Could not store recognition: %s", error)
        return None
    return str(result.inserted_id)


def get_recent(limit=20):
    """Return the most recent recognition records, newest first."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    try:
        cursor = get_collection().find().sort("created_at", DESCENDING).limit(limit)
        records = []
        for record in cursor:
            record.pop("_id", None)
            records.append(record)
    except PyMongoError as error:
        logger.warning("Could not load recognitions: %s", error)
        return []
    return records


def count_by_gesture():
    """Return how many times each gesture was recognized."""
    try:
        records = list(get_collection().find({}, {"gesture": 1}))
    except PyMongoError as error:
        logger.warning("Could not count recognitions: %s", error)
        return {}
    counts = {}
    for record in records:
        gesture = record.get("gesture")
        if gesture not in counts:
            counts[gesture] = 0
        counts[gesture] += 1
    return counts
