"""Tests for storing gesture recognition results in MongoDB."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from pymongo.errors import PyMongoError

import database
from client import app


def broken_client():
    """Return a client whose every database call fails."""
    collection = MagicMock()
    collection.insert_one.side_effect = PyMongoError("down")
    collection.find.side_effect = PyMongoError("down")
    client = MagicMock()
    client.get_database.return_value.__getitem__.return_value = collection
    client.admin.command.side_effect = PyMongoError("down")
    return client


def encoded_image(width=640, height=480):
    """Return a blank JPEG image as bytes."""
    image = np.zeros((height, width, 3), dtype=np.uint8)
    # pylint: disable-next=no-member
    success, encoded = cv2.imencode(".jpg", image)
    assert success
    return encoded.tobytes()


def post_image(gesture, width=640, height=480):
    """Send an image to the API with a fixed recognition result."""
    data = {"image": (BytesIO(encoded_image(width, height)), "test.jpg")}
    with patch("client.recognize_gesture", return_value=gesture):
        with app.test_client() as client:
            return client.post("/recognize", data=data)


def test_get_client_creates_client_once():
    """The client is created lazily and then reused."""
    database.set_client(None)
    with patch("database.MongoClient") as mongo_client:
        first = database.get_client()
        second = database.get_client()

    assert first is second
    mongo_client.assert_called_once_with(
        database.MONGO_URI,
        serverSelectionTimeoutMS=database.MONGO_TIMEOUT_MS,
    )


def test_ping():
    """A reachable database answers a ping."""
    client = MagicMock()
    database.set_client(client)

    assert database.ping() is True
    client.admin.command.assert_called_once_with("ping")


def test_ping_failure():
    """An unreachable database fails a ping."""
    database.set_client(broken_client())

    assert database.ping() is False


@pytest.mark.parametrize(
    "gesture, hand_detected, recognized",
    [
        ("fist", True, True),
        ("open_palm", True, True),
        ("unknown", True, False),
        ("no_hand", False, False),
    ],
)
def test_build_record_flags(gesture, hand_detected, recognized):
    """The record says whether a hand and a gesture were found."""
    image = np.zeros((480, 640, 3), dtype=np.uint8)

    record = database.build_record(gesture, image, 1234, 15.26)

    assert record["gesture"] == gesture
    assert record["hand_detected"] is hand_detected
    assert record["recognized"] is recognized


def test_build_record_metadata():
    """The record holds the image size and processing time."""
    image = np.zeros((480, 640, 3), dtype=np.uint8)

    record = database.build_record("fist", image, np.int64(1234), 15.26)

    assert record["width"] == 640
    assert record["height"] == 480
    assert record["size_bytes"] == 1234
    assert isinstance(record["size_bytes"], int)
    assert record["processing_ms"] == 15.3
    assert record["created_at"].tzinfo is not None


def test_build_record_without_image():
    """A missing image is stored with zero dimensions."""
    record = database.build_record("no_hand", None, 0, 0)

    assert record["width"] == 0
    assert record["height"] == 0


def test_save_recognition(mongo):
    """A record is stored and its id returned."""
    image = np.zeros((10, 20, 3), dtype=np.uint8)
    record = database.build_record("fist", image, 99, 5)

    record_id = database.save_recognition(record)

    stored = mongo.find_one({"gesture": "fist"})
    assert isinstance(record_id, str)
    assert str(stored["_id"]) == record_id
    assert stored["width"] == 20
    assert stored["height"] == 10


def test_save_recognition_failure():
    """A database failure returns None instead of raising."""
    database.set_client(broken_client())

    assert database.save_recognition({"gesture": "fist"}) is None


def test_get_recent(mongo):
    """Recent records come back newest first without ids."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for number in range(4):
        mongo.insert_one(
            {
                "gesture": f"gesture{number}",
                "created_at": start + timedelta(minutes=number),
            }
        )

    records = database.get_recent(limit=2)

    gestures = []
    for record in records:
        gestures.append(record["gesture"])
        assert "_id" not in record
    assert gestures == ["gesture3", "gesture2"]


def test_get_recent_limit_bounds(mongo):
    """The limit is kept between one and the maximum."""
    for number in range(3):
        mongo.insert_one({"gesture": "fist", "created_at": number})

    assert len(database.get_recent(limit=0)) == 1
    assert len(database.get_recent(limit=5000)) == 3


def test_get_recent_failure():
    """A database failure returns an empty list."""
    database.set_client(broken_client())

    assert not database.get_recent()


def test_count_by_gesture(mongo):
    """Records are counted per gesture."""
    for gesture in ("fist", "fist", "shaka", "no_hand"):
        mongo.insert_one({"gesture": gesture})

    assert database.count_by_gesture() == {"fist": 2, "shaka": 1, "no_hand": 1}


def test_count_by_gesture_failure():
    """A database failure returns no counts."""
    database.set_client(broken_client())

    assert not database.count_by_gesture()


def test_recognize_stores_result(mongo):
    """A recognized gesture is saved with its image metadata."""
    response = post_image("fist", width=320, height=240)

    stored = mongo.find_one()
    assert response.status_code == 200
    assert response.get_json() == {"gesture": "fist"}
    assert mongo.count_documents({}) == 1
    assert stored["gesture"] == "fist"
    assert stored["hand_detected"] is True
    assert stored["recognized"] is True
    assert stored["width"] == 320
    assert stored["height"] == 240
    assert stored["size_bytes"] > 0
    assert stored["processing_ms"] >= 0


def test_recognize_stores_no_hand(mongo):
    """An image without a hand is still saved."""
    response = post_image("no_hand")

    stored = mongo.find_one()
    assert response.get_json() == {"gesture": "no_hand"}
    assert stored["hand_detected"] is False
    assert stored["recognized"] is False


def test_invalid_image_stores_nothing(mongo):
    """A rejected image is not saved."""
    data = {"image": (BytesIO(b"invalid image"), "test.jpg")}

    with app.test_client() as client:
        response = client.post("/recognize", data=data)

    assert response.status_code == 400
    assert mongo.count_documents({}) == 0


def test_recognize_works_when_database_is_down():
    """Recognition still answers when MongoDB cannot be reached."""
    database.set_client(broken_client())

    response = post_image("peace_sign")

    assert response.status_code == 200
    assert response.get_json() == {"gesture": "peace_sign"}


def test_health_ok():
    """The health endpoint reports a reachable database."""
    with patch("client.database.ping", return_value=True):
        with app.test_client() as client:
            response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "database": "ok"}


def test_health_database_down():
    """The health endpoint reports an unreachable database."""
    with patch("client.database.ping", return_value=False):
        with app.test_client() as client:
            response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "database": "unavailable"}
