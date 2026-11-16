# Health Tracker

A personal app that logs food by barcode, photo or text, pulls Fitbit Air data
through the Google Health API, and writes one weekly review with an AI agent.

- `backend/` FastAPI + Postgres. Holds all data and logic.
- `android/` Kotlin app (not started).
- `deploy/` Docker Compose, Caddy.
- `docs/mvp-spec.md` the spec. `CLAUDE.md` the rules for working in this repo.

## First-time setup

You need Docker (Docker Desktop on Windows) and Python 3.12 or newer.

1. Create your config. `.env` is git-ignored; never commit it.

   ```
   cp .env.example .env
   ```

   Fill in every `<...>` placeholder. Use the same password in
   `POSTGRES_PASSWORD`, `DATABASE_URL` and `TEST_DATABASE_URL`.

2. Start the database. On first start this also creates the `health_test`
   database used by the tests.

   ```
   docker compose -f deploy/docker-compose.yml --env-file .env up -d db
   ```

3. Install the backend and create the tables.

   ```
   cd backend
   python -m venv .venv
   .venv\Scripts\activate          # Windows.  macOS/Linux: source .venv/bin/activate
   pip install -e ".[dev]"
   alembic upgrade head
   ```

4. Run the API. Interactive docs are at http://127.0.0.1:8000/docs

   ```
   uvicorn app.main:app --reload
   ```

## Everyday commands

Run these from `backend/` with the virtual environment active.

| Task | Command |
| --- | --- |
| Run the tests | `pytest` |
| Lint and format | `ruff check . && ruff format .` |
| Apply migrations | `alembic upgrade head` |
| Create a migration after changing a model | `alembic revision --autogenerate -m "what changed"` |

The tests need the database from step 2 to be running. They read
`TEST_DATABASE_URL` from your environment or from `.env`, and they drop
everything in that database on every run, so its name must contain `test`.

## Running everything in Docker

```
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```

This starts the database and the API on http://127.0.0.1:8000 and applies
migrations on start. On the server, add `--profile prod` to also start Caddy,
which serves HTTPS for the `DOMAIN` in `.env`.

## Photo and text recognition

Needs `ANTHROPIC_API_KEY` in `.env`. Each call costs a fraction of a cent and is
recorded in the `llm_call` table.

```
curl -H "Authorization: Bearer <APP_TOKEN>" -F "text=2 eggs and toast" http://127.0.0.1:8000/meals/recognize
curl -H "Authorization: Bearer <APP_TOKEN>" -F "photo=@meal.jpg" http://127.0.0.1:8000/meals/recognize
```

The answer is a draft: item names, estimated grams and the matched food. Nothing
is saved until you send the corrected items to `POST /meals`.

## Choosing the recognition model

Before building the app, weigh about 30 real meals and compare the models
against them. Instructions are in `backend/eval/README.md`. In short:

```
cd backend
python -m scripts.score_recognition eval/truth.csv
```

## Calling the API

Every endpoint except `/health` needs the token from `.env`:

```
curl -H "Authorization: Bearer <APP_TOKEN>" http://127.0.0.1:8000/auth/check
```
