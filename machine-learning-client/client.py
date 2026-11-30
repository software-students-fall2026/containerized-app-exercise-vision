"""API for the Simon Says machine learning client."""

import time

import cv2
import numpy as np
from flask import Flask, request, jsonify

import database
from gesture_detector import recognize_gesture

app = Flask(__name__)


@app.route("/recognize", methods=["POST"])
def recognize():
    """Receive an image, recognize its gesture, and store the result."""
    if "image" not in request.files:
        return jsonify({"error": "No image provided"}), 400

    image_file = request.files["image"]
    image_data = np.frombuffer(image_file.read(), dtype=np.uint8)

    if image_data.size == 0:
        return jsonify({"error": "Invalid image"}), 400

    # pylint: disable-next=no-member
    image = cv2.imdecode(image_data, cv2.IMREAD_COLOR)

    if image is None:
        return jsonify({"error": "Invalid image"}), 400

    started = time.perf_counter()
    gesture = recognize_gesture(image)
    processing_ms = (time.perf_counter() - started) * 1000

    record = database.build_record(gesture, image, image_data.size, processing_ms)
    database.save_recognition(record)

    return jsonify({"gesture": gesture})


@app.route("/health", methods=["GET"])
def health():
    """Report whether the client can reach the database."""
    if database.ping():
        return jsonify({"status": "ok", "database": "ok"})

    return jsonify({"status": "ok", "database": "unavailable"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)
