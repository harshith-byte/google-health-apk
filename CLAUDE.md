# Health Tracker (working name)

A personal Android app that logs food by barcode, photo or text, pulls Fitbit Air
data through the Google Health API, and delivers one weekly review written by an
AI agent. Single user. A Python backend holds all data and logic; the Android app
is a thin client.

The full spec is in `docs/mvp-spec.md`. Read it before starting a milestone. If
this file and the spec disagree, stop and ask.

## Status

- Current milestone: **M2 Android app** (M1 backend core is code-complete).
- Done: backend skeleton, bearer auth, all 11 tables with the first migration,
  Docker Compose, food lookup (`/foods/barcode/{code}`, `/foods/search`,
  `POST /foods` for custom foods), meals (`POST /meals`, `GET /meals?date=`,
  `DELETE /meals/{id}`) and favourites (`GET`, `POST`, `DELETE /favourites`).
- Done: the food recogniser (`POST /meals/recognize`, photo and/or text, with
  photo storage and `llm_call` logging).
- Done: the accuracy script (`python -m scripts.score_recognition
  eval/truth.csv`), which scores the recogniser against weighed meals. See
  `backend/eval/README.md`.
- **M1 is code-complete.** Before M2: build the Docker image once, make one
  real recognition call, and run the accuracy test on about 30 weighed meals to
  choose `RECOGNISER_MODEL`.
- Not yet verified against the live Claude API: a real recognition call. The
  URL, headers and error handling were checked against the live API with a
  dummy key (it answered 401); the request body and the quality of the answers
  were not.
- Photo clean-up runs only when the API starts. In M3, also run
  `delete_old_drafts` on the scheduler.
- Not yet verified against the live services: the Open Food Facts and USDA
  clients are tested with canned responses only. On first real use, save a
  response as a fixture and confirm the field mapping, USDA first.
- M2 step 1 written, **not yet compiled** (no Android SDK in the authoring
  sandbox): Gradle project, API client, Settings screen, Today screen. See
  `android/README.md`. First job on a machine with Android Studio: sync, fix any
  compile errors, run the unit tests.
- Backend gap found in M2: there is no goals endpoint yet (the `goal` table exists),
  so the Today screen cannot show progress against a goal. Add `GET/PUT /goals`.
- Update this section when a step or milestone is finished.

## Repo layout

```
backend/        FastAPI app, jobs, AI layer, tests
  app/
    api/        route handlers only, no business logic
    schemas/    Pydantic request and response models
    services/   food lookup, recognition, sync, insights, review
    clients/    one module per outside service (google_health, off, usda, claude)
    models/     SQLAlchemy models
    jobs/       scheduled jobs (sync, daily summary, weekly review)
  migrations/   Alembic
  scripts/      command-line tools (recognition accuracy test)
  eval/         your weighed meals and photos for that test (git-ignored)
  tests/
android/        Kotlin app (Jetpack Compose, Material 3)
docs/           mvp-spec.md and notes
deploy/         docker-compose.yml, Caddyfile, backup script
```

## Stack (decided, do not change without asking)

- Backend: Python 3.12, FastAPI, PostgreSQL 16, APScheduler running inside the API process.
- Android: Kotlin, Jetpack Compose, Material 3, CameraX, ML Kit barcode scanning, WorkManager.
- AI: Claude API. Model names come from env vars, never hard-coded:
  `RECOGNISER_MODEL` (start with `claude-haiku-5-5`) and `REVIEW_MODEL` (`claude-sonnet-5-5`).
- Deployment: Docker Compose (`api`, `db`, `caddy`) on one AWS EC2 instance in
  eu-central-1 until March 2027, then re-decide.
- Default libraries, open to change if there is a reason: SQLAlchemy 2, Alembic,
  httpx, pytest, ruff; Retrofit and kotlinx.serialization on Android.

## Architecture rules

1. The Android app talks only to the backend. It never calls Google, the food
   databases or Claude, and holds no API keys except its own bearer token.
2. All calls to an outside service go through its module in `backend/app/clients/`.
   Nothing else imports an HTTP client for that service. The Google Health API is
   new and may change; a change must touch one file.
3. Calories and macros always come from the nutrition database (`food_item`).
   The model returns item names, gram estimates, confidence and search terms.
   It never returns calories or macros, and no code path may store model-invented
   nutrition values.
4. Nothing produced by the AI is saved as a meal without the user confirming it.
   `POST /meals/recognize` returns a draft and writes nothing.
5. Analysis is done in code (SQL or Python). The model receives computed results
   and phrases them. Do not send raw time series to the model and ask it to do
   arithmetic.
6. The app, the insight engine and the agent read `daily_summary`, not raw
   datapoints.
7. A meal belongs to the calendar day of `eaten_at` in `LOCAL_TIMEZONE`, not
   the UTC day. Timestamps sent to the API must carry a UTC offset.
8. Every Claude API call is logged to `llm_call` with purpose, model, token
   counts and cost.

## Data model

Tables: `food_item`, `meal`, `meal_item`, `favourite_meal`, `health_datapoint`,
`daily_summary`, `goal`, `insight`, `review`, `oauth_token`, `llm_call`.
Columns are listed in section 2 of the spec.

- `meal_item` copies nutrition values at log time and keeps `ai_estimated_grams`
  so recognition accuracy can be measured later.
- `health_datapoint` is unique on (data_type, start_time). Sync upserts.
- `daily_summary` has one row per date and is rebuilt by a job, never edited by hand.
- Every schema change is an Alembic migration.

## API

Endpoints are listed in section 4 of the spec. All require
`Authorization: Bearer <APP_TOKEN>` except the Google OAuth callback.
Return JSON with explicit Pydantic response models.

## Google Health API notes

- Base URL `https://health.googleapis.com/v4`. OAuth 2 with offline access.
- Read-only scopes: activity_and_fitness, health_metrics_and_measurements, sleep.
- Do not add `include_granted_scopes` to the authorization URL.
- Most data types cap a query at 90 days. Backfill in windows of 90 days or less.
- MVP polls hourly for the last 3 days. No webhooks yet.
- Reported by a community project, not yet verified here: most `filter`
  parameters return 400. If confirmed, fetch a range and filter in code.
- Data appears only after the tracker syncs to the phone. Treat today as incomplete.
- Save real API responses as test fixtures (with personal values altered) and
  test field mappings against them.

## AI behaviour rules

**Food recogniser:** one model call. Structured output comes from forcing a
single tool call (`report_food_items`); the prompt and tool schema are in
`app/services/recognition.py`. Items are flagged `needs_review` when the model
was unsure or no food matched, so the app can highlight them. Model output is
validated item by item, and any nutrition numbers the model sends are dropped.

**Insight engine:** fixed checks in code, written to `insight` with the numbers
behind each finding. A comparison is reported only when each side has at least
4 days of data. Days with fewer than 2 meals logged are excluded from nutrition
checks.

**Weekly review agent:** plain tool-calling loop, no agent framework, at most
5 tool calls. Tools: `query_daily_summary`, `get_meals`, `get_goals`. Output is
at most 150 words plus 1 or 2 suggestions, each citing its numbers.

**Guardrails that must be in the review prompt and covered by tests:**

- Habits and trends only. No diagnosis and no medical claims.
- Never suggest eating below the user's calorie range, and never suggest
  lowering that range.
- Use only numbers returned by tools or insights.
- Describe a correlation as a pattern in the data, not a cause.
- Say so when there is too little data to conclude anything.

## Photos

A recognised photo is stored as a draft in `<PHOTO_DIR>/drafts/`. Saving its
meal moves it to `<PHOTO_DIR>/`. Drafts older than 24 hours are deleted. Clean-up
must only ever delete inside `drafts/`, so it can never remove a saved meal's
photo, whatever state the database is in. Clients refer to photos only by
server-generated ids; never build a file path from client input.

## Security and privacy

This repo handles one person's health data.

- Secrets live in `.env`, which is git-ignored. Keep `.env.example` current with
  names only. Never commit keys, tokens or refresh tokens.
- Encrypt the Google refresh token at rest.
- Never commit real health data, food photos or database dumps. Test fixtures
  use altered values.
- Do not log request bodies that contain health data or photos.
- Only food photos, food text and computed weekly numbers may be sent to the
  Claude API. Raw health records stay on the server.

## Working conventions

Setup is in README.md. The Android commands are intended, not yet tested.

```
# from the repo root: start Postgres (also creates the health_test database)
docker compose -f deploy/docker-compose.yml --env-file .env up -d db

# backend, with the virtual environment active
cd backend
alembic upgrade head
uvicorn app.main:app --reload
pytest                           # needs TEST_DATABASE_URL in the environment or .env
ruff check . && ruff format .

# android
cd android
./gradlew assembleDebug
./gradlew test
```

- Work on one milestone at a time, in small steps. Commit after each working step.
- Write tests for services and clients. Mock outside services in tests; never
  call a real API from the test suite.
- Tests run against a real Postgres database built by the Alembic migrations.
  `tests/test_migrations.py` fails if a model changes without a migration.
- No credentials in code or tests, including test-only ones. Read them from the
  environment or generate them at run time.
- Run the tests and the linter before saying a task is done.
- Ask before adding a dependency, changing the stack, or building anything on
  the out-of-scope list.

## Milestones

| Milestone | Scope |
| --- | --- |
| M1 Backend core | Schema, recognise endpoint, nutrition lookup (Open Food Facts, USDA), meal and favourite endpoints, bearer auth. Includes a script to score recognition against about 30 weighed meals. |
| M2 Android app | Camera, barcode, Add sheet, Confirm screen, Today, recent meals. |
| M3 Fitbit data | Google OAuth, backfill, hourly polling, `daily_summary`, History screen. |
| M4 Insights and review | Insight checks, weekly review agent, Review screen, local notification. |

The MVP is done when every meal has been logged for 14 days and two weekly
reviews were useful.

## Out of scope for the MVP

Do not build these unless asked: chat with the agent, daily brief, nudges,
personal experiments, webhooks, recipe builder, micronutrients, water tracking,
writing food logs back to Google Health, offline mode, multiple users or login,
iOS, Play Store release, Firebase push.

## Open questions

- Does the Google Health API charge for use? No pricing page was found.
- Which app-computed scores (sleep score, readiness) does the API return? Check in M3.
- In February 2027: stay on AWS or move to Hetzner?
