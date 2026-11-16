# Health Tracker Android App: MVP Spec

Build-relevant extract of the spec written on 12 Nov 2026. The cost estimate,
the sources and the longer roadmap notes live in the original Claude doc. If you
export that doc as Markdown, you can replace this file with it; the section
numbers match.

The MVP is a personal Android app that logs food by barcode, photo or text,
pulls Fitbit Air data through the Google Health API, and delivers one weekly
review written by an AI agent.

It is built for one user. There are no accounts, no Play Store release and no
iOS version. A Python backend holds all data and logic, and the app is a thin
client.

The MVP is done when every meal has been logged for 14 days and two weekly
reviews were useful.

## 1. Features

| Feature | What it does |
| --- | --- |
| Barcode log | Scan a packaged food, get the product from Open Food Facts, pick the portion, save. |
| Photo log | Take a photo, get a draft list of items with gram estimates, correct it, save. |
| Text log | Type "2 eggs and toast" and get the same draft list. |
| Recent and favourite meals | Repeat a past meal in one tap. |
| Today screen | Calories and protein, carbs and fat against your goal, plus steps, last night's sleep and resting heart rate. |
| History | 7-day and 30-day trends for weight, sleep, steps, calories and protein. |
| Goals | A daily calorie range, a protein target and a step goal, set by hand. |
| Fitbit sync | Pulls new data from Google Health every hour. |
| Weekly review | A notification on Sunday evening with a short summary and one or two suggestions. You rate each suggestion. |

**Deferred until after the MVP:** chat with the agent, a daily brief, proactive
nudges, a recipe builder, micronutrients, water tracking, writing food logs back
to Google Health, offline mode, multiple users, iOS, and a Play Store release.

## 2. Data

All data lives in one Postgres database on the backend. The phone stores only
the backend URL, an access token and display settings.

| Table | Key columns | Purpose |
| --- | --- | --- |
| `food_item` | source (off, usda, custom), source_ref, name, kcal, protein, carbs and fat per 100 g, default_serving_g | Local cache of every food looked up. |
| `meal` | eaten_at, meal_type, input_method (barcode, photo, text, repeat), photo_path | One row per meal. |
| `meal_item` | meal_id, food_item_id, grams, kcal, protein_g, carbs_g, fat_g, ai_estimated_grams | Nutrition values are copied in at log time. The AI's original gram estimate is kept to measure accuracy. |
| `favourite_meal` | name, items (JSON) | One-tap repeats. |
| `health_datapoint` | data_type, start_time, end_time, value (JSON) | Raw records from Google Health, unique on type and start time. |
| `daily_summary` | date, steps, active_minutes, sleep_minutes, sleep_start, resting_hr, hrv, weight_kg, kcal_in, protein_g, carbs_g, fat_g, meals_logged | One row per day, rebuilt by a job. The app, the insight engine and the agent all read this table. |
| `goal` | metric, min, max, valid_from | Targets, with history. |
| `insight` | week_start, check_name, payload (JSON) | Findings computed by code, with the numbers behind them. |
| `review` | week_start, text, suggestions (JSON), feedback (JSON) | The weekly review and the rating of each suggestion. |
| `oauth_token` | provider, refresh_token (encrypted) | Google Health access. |
| `llm_call` | purpose, model, input_tokens, output_tokens, cost | Tracks what the AI costs. |

- **Photos** are resized to about 1024 px on the phone, uploaded, and kept on
  the server disk for accuracy checks.
- **What leaves the server:** food photos and text go to the Claude API for
  recognition, and computed weekly numbers go to it for the review. Raw health
  records stay on the server.

## 3. Design

The app has three tabs and one add button, built with Kotlin, Jetpack Compose
and Material 3.

| Screen | Contents |
| --- | --- |
| Today (home) | Calorie and protein progress bars, carbs and fat totals, today's meals, a fitness strip (steps, sleep, resting heart rate), and the add button. |
| Add (bottom sheet) | Four choices: scan barcode, take photo, type it, recent meals. |
| Confirm | One shared screen for every input method. Lists each item with its name, grams and calories. You can change grams, swap an item through search, add or remove items, set the meal type, and save. |
| History | A metric picker, a 7-day or 30-day chart, and a list of days. |
| Review | The latest weekly review, thumbs up or down per suggestion, and past reviews. |
| Settings | Goals, Google Health connection status, and last sync time. |

The food-logging flow:

1. Tap the add button and choose an input method.
2. The backend returns a draft list of items.
3. The Confirm screen shows the draft. Items the model was unsure about are highlighted.
4. You correct grams or items and tap save.
5. Today updates with the new totals.

Three design rules:

- Repeating a recent meal takes at most three taps.
- Nothing from the AI is saved without passing the Confirm screen.
- Photo-estimated values show a "~" so they don't look more exact than they are.

## 4. Integration

The phone talks only to the backend, and the backend talks to four outside services.

```
Fitbit Air --(Fitbit app)--> Google Health API --hourly poll--+
                                                             v
Android app <----HTTPS + bearer token----> Backend (FastAPI, jobs, AI layer, Postgres)
                                                             |
                              Open Food Facts, USDA  <-------+-------> Claude API
```

| Service | Used for | Access |
| --- | --- | --- |
| Google Health API v4 | Steps, activity, sleep, heart rate, weight from the Fitbit Air | OAuth 2 with read-only scopes |
| Open Food Facts | Packaged food by barcode | Public API, no key |
| USDA FoodData Central | Generic foods for photo and text items | Free API key |
| Claude API | Food recognition and the weekly review | API key, billed per token |

On the phone, CameraX takes the photo and Google ML Kit reads barcodes on-device.

**Google Health setup**

- Create a Google Cloud project, enable the Health API, and create a Web application OAuth client.
- Request three read-only scopes: activity and fitness, health metrics and measurements, and sleep.
- Publish the consent screen to production. In testing mode the refresh token
  expires after 7 days. Every Health API scope is classed as Restricted, so
  expect an unverified-app warning at consent. Unverified apps are capped at
  100 users, which is fine for one.
- Backfill history in windows of 90 days or less.
- Poll every hour for the last three days and upsert. Switch to webhooks after the MVP.
- Treat today's numbers as incomplete. New data only appears after the tracker syncs to the phone.
- A community server reports that most v4 `filter` parameters return 400, so
  plan to fetch a range and filter in code. Verify this when building.

**Backend endpoints**

| Endpoint | Purpose |
| --- | --- |
| `POST /meals/recognize` | Photo or text in, draft items out. Saves nothing. |
| `GET /foods/barcode/{code}` | Product lookup, cached in `food_item`. |
| `GET /foods/search?q=` | Search for swapping or adding an item. |
| `POST /meals`, `GET /meals?date=`, `DELETE /meals/{id}` | Save, list and remove meals. |
| `GET /favourites`, `POST /favourites` | Recent and favourite meals. |
| `GET /summary/today`, `GET /summary/range` | Data for Today and History. |
| `GET /reviews/latest`, `POST /reviews/{id}/feedback` | Weekly review and ratings. |
| `GET /goals`, `PUT /goals` | Read and change goals. |
| `GET /auth/google/start`, `GET /auth/google/callback` | One-time Google Health connection. |

Every request carries one static bearer token over HTTPS.

For the review notification, the app checks `/reviews/latest` once a day with
WorkManager and shows a local notification. This avoids Firebase push.

## 5. AI agents

The MVP has three AI parts, and only the third is an agent.

**Food recogniser (one model call)**

- Input: a photo or a line of text.
- Output: structured JSON, one entry per item with name, estimated grams, confidence and search terms.
- The backend matches each item to a food in USDA FoodData Central or the
  `food_item` cache. Calories and macros always come from the database. The
  model never outputs them.
- Start with Claude Haiku 5.5. Before building the app, weigh about 30 real
  meals and compare Haiku and Sonnet 5.5 against them.

**Insight engine (code, no model)**

A weekly job runs fixed checks on `daily_summary` and writes each finding, with
its numbers, to `insight`:

- This week's average sleep, steps, resting heart rate, calories and protein against the previous four weeks.
- Days on which each goal was met.
- Protein on workout days against rest days.
- Sleep duration after dinners later than 21:00 against earlier dinners.
- Logging completeness. Days with fewer than two meals logged are excluded from nutrition checks.

A comparison is only reported when each side has at least four days of data.

**Weekly review agent**

- Runs on Sunday evening on Claude Sonnet 5.5, as a plain tool-calling loop with no framework and at most five tool calls.
- Receives the goals, this week's insights, and the last four reviews with ratings.
- Tools: `query_daily_summary(from, to, metrics)`, `get_meals(date)`, `get_goals()`.
- Writes a summary of at most 150 words and one or two suggestions, each citing the numbers it rests on.
- Skips suggestions similar to ones rated down.

**Guardrails in the prompt**

- Talk about habits and trends. Give no diagnosis and no medical claims.
- Never suggest eating below the user's calorie range, and never suggest lowering that range.
- Use only numbers returned by tools or insights.
- Describe a correlation as a pattern in the data, not as a cause.
- Say so when a week has too little data to conclude anything.

## 6. Deployment

Develop on a laptop, then run the backend on AWS (one EC2 instance in Frankfurt,
eu-central-1) until March 2027. Decide in February whether to stay on AWS or
move to a cheaper host such as a Hetzner CAX11.

- One Docker Compose file with three containers: `api` (FastAPI, with
  APScheduler running the hourly sync, the nightly summary rebuild and the
  weekly review), `db` (Postgres 16) and `caddy` (automatic HTTPS on a free
  dynamic-DNS subdomain).
- If the instance is a free-tier micro with about 1 GB of RAM, add a swap file.
  Set an AWS billing alarm at $1.
- Secrets in a `.env` file that is not committed to git.
- A nightly `pg_dump`, copied off the server once a week.
- Google OAuth: set the redirect URI to `https://<your-subdomain>/auth/google/callback`.
- Use a personal AWS account, since the server holds health data.
- App distribution: install the APK on your own phone from Android Studio.

## 7. Milestones

| Milestone | Scope |
| --- | --- |
| M1 Backend core | Schema, recognise endpoint, nutrition lookup, meal endpoints. Includes the 30-meal accuracy test. |
| M2 Android app | Camera, barcode, Add sheet, Confirm, Today, recent meals. |
| M3 Fitbit data | Google OAuth, backfill, hourly polling, `daily_summary`, History screen. |
| M4 Insights and review | Insight checks, weekly review agent, Review screen, notification. |

## 8. After the MVP

Version 2, started only once the MVP's done criterion is met: personal
experiments, timed nudges, and an ask-anything chat. Experiments stay on
low-risk habits (caffeine timing, meal timing, bedtime, steps, protein), with no
fasting or calorie-restriction experiments. The app stays a coach for habits,
not a medical tool.

## Open questions

- Does the Google Health API charge for use? No pricing page was found.
- Which app-computed scores (sleep score, readiness) does the API return? Check during M3.
- In February 2027: stay on AWS or move to Hetzner?
