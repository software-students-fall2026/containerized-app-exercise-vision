# Database and Docker Compose Guide

The web app and the machine learning client share one MongoDB database. The machine learning client stores every gesture it recognizes and the web app stores games, rounds, and attempts and reads all of it back for the dashboard.

## Run everything with Docker Compose

From the repository root

```bash
docker compose up --build
```

Then open http://localhost:5000 to play. Compose starts three containers.

| Service | Container | Port | Purpose |
| --- | --- | --- | --- |
| `mongodb` | `simon-mongodb` | 27017 | MongoDB with data kept in the `mongo-data` volume |
| `ml-client` | `simon-ml-client` | 5001 | Recognizes gestures and stores each result |
| `web-app` | `simon-web-app` | 5000 | Game interface, game storage, and dashboard data |

Stop the containers with `docker compose down`. Add `-v` to also delete the stored data.

## Environment variables

Every variable has a working default, so a `.env` file is optional. To change a value, copy `env.example` to `.env` next to `docker-compose.yml` and edit it.

```bash
cp env.example .env
```

| Variable | Default | Used by | Meaning |
| --- | --- | --- | --- |
| `MONGO_DBNAME` | `simon_says` | web app and ML client | Database name |
| `WEB_APP_PORT` | `5000` | Compose | Port for the web app on your computer |
| `ML_CLIENT_PORT` | `5001` | Compose | Port for the ML client on your computer |
| `MONGO_PORT` | `27017` | Compose | Port for MongoDB on your computer |

On macOS the AirPlay Receiver can hold port 5000, so set `WEB_APP_PORT=5050` in `.env` if the web app fails to start.

When you run a subsystem without Compose, these variables apply.

| Variable | Default | Used by | Meaning |
| --- | --- | --- | --- |
| `MONGO_URI` | `mongodb://localhost:27017` | web app and ML client | MongoDB connection string |
| `MONGO_DBNAME` | `simon_says` | web app and ML client | Database name |
| `MONGO_TIMEOUT_MS` | `2000` | web app and ML client | How long to wait for MongoDB |
| `ML_CLIENT_URL` | `http://localhost:5001` | web app | Address of the ML client |

## Run MongoDB alone

```bash
docker run --name mongodb -d -p 27017:27017 mongo:7
```

Both subsystems connect to `mongodb://localhost:27017` by default, so no other setup is needed. The game keeps working when MongoDB is down and results from that time are not stored.

## Starter data

The dashboard is empty until someone plays. To fill it with sample games, run the seed script from the `web-app` directory.

```bash
cd web-app
pipenv install --dev
pipenv run python seed.py --games 12
```

With Compose running, seed the database inside the web app container.

```bash
docker compose exec web-app python seed.py --games 12
```

Add `--reset` to delete the stored data first and `--seed 1` to get the same games every time.

## Collections

### `games`

One document for each game, written by the web app.

| Field | Type | Meaning |
| --- | --- | --- |
| `game_id` | string | Unique id of the game |
| `player` | string | Player name, `Anonymous` when none was sent |
| `max_rounds` | number | Rounds in the game |
| `rounds_played` | number | Rounds finished so far |
| `total_score` | number | Sum of the round scores |
| `best_score` | number | Highest round score |
| `finished` | boolean | True once every round is played |
| `started_at` | date | When the game started |
| `finished_at` | date | When the game finished |

### `rounds`

One document for each finished round, written by the web app.

| Field | Type | Meaning |
| --- | --- | --- |
| `game_id` | string | Game the round belongs to |
| `round` | number | Round number, starting at 1 |
| `score` | number | Correct instructions before the miss |
| `ended_at` | date | When the round ended |

### `attempts`

One document for each instruction the player answered, written by the web app.

| Field | Type | Meaning |
| --- | --- | --- |
| `game_id` | string | Game the attempt belongs to |
| `round` | number | Round number |
| `gesture` | string | Gesture in the instruction |
| `simon_says` | boolean | Whether Simon said it |
| `detected_gesture` | string | Gesture the ML client reported |
| `correct` | boolean or null | Result, null when the gesture stayed unknown |
| `score` | number | Round score after the attempt |
| `created_at` | date | When the attempt was scored |

### `recognitions`

One document for each image the machine learning client analyzed.

| Field | Type | Meaning |
| --- | --- | --- |
| `gesture` | string | Recognized gesture, `no_hand`, or `unknown` |
| `hand_detected` | boolean | Whether a hand was found |
| `recognized` | boolean | Whether the hand matched a known gesture |
| `width` | number | Image width in pixels |
| `height` | number | Image height in pixels |
| `size_bytes` | number | Size of the uploaded image |
| `processing_ms` | number | Time spent on recognition |
| `created_at` | date | When the image was analyzed |

## Dashboard endpoints

The web app serves the stored data as JSON under `/api/dashboard`. List endpoints accept a `limit` query parameter between 1 and 100.

| Endpoint | Returns |
| --- | --- |
| `GET /api/dashboard` | Summary, leaderboard, history, gesture stats, and recognitions together |
| `GET /api/dashboard/summary` | Totals such as games played, accuracy, and high score |
| `GET /api/dashboard/leaderboard` | Finished games ranked by best score |
| `GET /api/dashboard/history` | Most recent games, newest first |
| `GET /api/dashboard/games/<game_id>` | One game with its rounds |
| `GET /api/dashboard/gestures` | Attempts and accuracy for each gesture |
| `GET /api/dashboard/attempts` | Most recent attempts |
| `GET /api/dashboard/recognitions` | Latest results from the ML client |
| `GET /api/dashboard/health` | Whether MongoDB can be reached |

Example

```bash
curl http://localhost:5000/api/dashboard/leaderboard?limit=3
```

```json
{
  "leaderboard": [
    {
      "rank": 1,
      "game_id": "0f8c2a51-6f0e-4a55-9a0e-3d2f6f1f7c11",
      "player": "Ada",
      "best_score": 7,
      "total_score": 19,
      "rounds_played": 5,
      "max_rounds": 5,
      "finished": true,
      "started_at": "2026-11-29T18:02:11+00:00",
      "finished_at": "2026-11-29T18:05:11+00:00"
    }
  ]
}
```

`POST /api/game/start` also accepts an optional JSON body such as `{"player": "Ada"}` and returns `high_score`, the best round score across every stored game.

## Tests

Both subsystems test their storage code against an in-memory MongoDB from `mongomock`, so the tests need no running database.

```bash
cd web-app && pipenv run python -m pytest tests/ --cov=.
cd machine-learning-client && pipenv run python -m pytest tests/ --cov=.
```
