"""Fill the database with starter games so the dashboard has data.

Run with: pipenv run python seed.py
Add --reset to delete the stored data first.
"""

import argparse
import random
import uuid
from datetime import timedelta

import database
from game_logic import GESTURES

PLAYERS = ["Ada", "Grace", "Linus", "Margaret", "Alan", "Katherine"]

COLLECTIONS = [
    database.GAMES,
    database.ROUNDS,
    database.ATTEMPTS,
    database.RECOGNITIONS,
]


def reset():
    """Delete every stored game, round, attempt, and recognition."""
    db = database.get_db()
    deleted = 0
    for name in COLLECTIONS:
        deleted += db[name].delete_many({}).deleted_count
    return deleted


def wrong_gesture(rng, gesture):
    """Pick a gesture different from the given one."""
    choice = rng.choice(GESTURES)
    while choice == gesture:
        choice = rng.choice(GESTURES)
    return choice


def build_attempt(rng, score, correct):
    """Build one instruction result."""
    gesture = rng.choice(GESTURES)
    simon_says = rng.random() < 0.5
    matched = correct if simon_says else not correct
    if matched:
        detected = gesture
    else:
        detected = wrong_gesture(rng, gesture)
    return {
        "gesture": gesture,
        "simon_says": simon_says,
        "detected_gesture": detected,
        "correct": correct,
        "score": score,
    }


def seed_round(rng, game_id, round_number, max_score):
    """Store one round that ends with a wrong gesture."""
    score = rng.randint(0, max_score)
    attempts = []
    for number in range(score):
        attempts.append(build_attempt(rng, number + 1, True))
    attempts.append(build_attempt(rng, score, False))

    recognitions = []
    for attempt in attempts:
        database.record_attempt(game_id, round_number, attempt)
        recognitions.append(
            {
                "gesture": attempt["detected_gesture"],
                "hand_detected": True,
                "recognized": True,
                "width": 640,
                "height": 480,
                "processing_ms": round(rng.uniform(20, 90), 1),
                "created_at": database.now(),
            }
        )
    database.get_db()[database.RECOGNITIONS].insert_many(recognitions)
    database.record_round(game_id, round_number, score)
    return score


def seed_game(rng, days_ago, max_rounds=5, max_score=8):
    """Store one finished game that started the given number of days ago."""
    game_id = str(uuid.uuid4())
    database.create_game(game_id, max_rounds, rng.choice(PLAYERS))

    best = 0
    for round_number in range(1, max_rounds + 1):
        score = seed_round(rng, game_id, round_number, max_score)
        best = max(best, score)
    database.finish_game(game_id, best)

    started = database.now() - timedelta(days=days_ago, minutes=rng.randint(0, 600))
    database.get_db()[database.GAMES].update_one(
        {"game_id": game_id},
        {
            "$set": {
                "started_at": started,
                "finished_at": started + timedelta(minutes=3),
            }
        },
    )
    return game_id


def seed(games=12, random_seed=None):
    """Store the given number of finished games and return their ids."""
    rng = random.Random(random_seed)
    database.ensure_indexes()
    game_ids = []
    for number in range(games):
        game_ids.append(seed_game(rng, days_ago=number))
    return game_ids


def parse_args(argv=None):
    """Read the command line options."""
    parser = argparse.ArgumentParser(description="Add starter data to MongoDB.")
    parser.add_argument("--games", type=int, default=12, help="games to add")
    parser.add_argument("--seed", type=int, default=None, help="random seed")
    parser.add_argument("--reset", action="store_true", help="delete data first")
    return parser.parse_args(argv)


def main(argv=None):
    """Seed the database from the command line."""
    args = parse_args(argv)

    if not database.ping():
        print(f"Could not reach MongoDB at {database.MONGO_URI}")
        return 1

    if args.reset:
        print(f"Deleted {reset()} documents")

    game_ids = seed(args.games, args.seed)
    print(f"Added {len(game_ids)} games to {database.MONGO_DBNAME}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
