"""Score the food recogniser against meals you weighed.

Run from the backend/ folder with the virtual environment active:

    python -m scripts.score_recognition eval/truth.csv
    python -m scripts.score_recognition eval/truth.csv --models claude-haiku-5-5
    python -m scripts.score_recognition eval/truth.csv --input both

Each meal costs one Claude API call per model. Nothing is written to the
database. See eval/README.md for the layout of truth.csv.
"""

import argparse
import dataclasses
import json
import sys
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import httpx
from pydantic import ValidationError

from app.clients.base import UpstreamError
from app.clients.claude import ClaudeClient, Usage
from app.config import get_settings
from app.services import llm_log
from app.services.photos import InvalidPhotoError, validate_photo
from app.services.recognition import ImageInput, extract_items
from app.services.recognition_eval import (
    CLOSE_ENOUGH_PCT,
    MealScore,
    ModelSummary,
    TruthFileError,
    WeighedMeal,
    load_weighed_meals,
    score_meal,
    summarise,
)

INPUT_MODES = ("photo", "text", "both")
Progress = Callable[[str], None]


class MealInputError(Exception):
    """A meal cannot be sent to the model, for example because its photo is unreadable."""


def build_input(meal: WeighedMeal, input_mode: str) -> tuple[ImageInput | None, str | None]:
    """Choose what to send for a meal.

    photo: the photo alone, or the description when the meal has no photo.
    text:  the description alone.
    both:  the photo and the description together.
    """
    use_photo = input_mode in ("photo", "both") and meal.photo is not None
    use_text = input_mode in ("text", "both") or (input_mode == "photo" and meal.photo is None)

    image: ImageInput | None = None
    if use_photo:
        try:
            data = meal.photo.read_bytes()
        except OSError as exc:
            raise MealInputError(f"cannot read photo {meal.photo.name}: {exc.strerror}") from exc
        try:
            image = ImageInput(media_type=validate_photo(data), data=data)
        except InvalidPhotoError as exc:
            raise MealInputError(f"{meal.photo.name}: {exc}") from exc

    text = meal.description if use_text else None
    if image is None and not text:
        missing = "description" if input_mode == "text" else "photo or description"
        raise MealInputError(f"no {missing}")
    return image, text


def evaluate_model(
    claude: ClaudeClient,
    model: str,
    meals: list[WeighedMeal],
    input_mode: str,
    progress: Progress,
) -> tuple[ModelSummary, list[MealScore]]:
    """Run every meal through one model. A meal that fails is recorded and skipped."""
    scores: list[MealScore] = []
    failures: dict[str, str] = {}
    input_tokens = output_tokens = 0

    for number, meal in enumerate(meals, start=1):
        label = f"[{model}] {number}/{len(meals)} {meal.meal_id}"
        try:
            image, text = build_input(meal, input_mode)
            items, usage = extract_items(claude, model, image=image, text=text)
        except MealInputError as exc:
            failures[meal.meal_id] = str(exc)
            progress(f"{label}: skipped, {exc}")
            continue
        except UpstreamError as exc:
            # A response error still spent tokens; a plain failure did not.
            spent = getattr(exc, "usage", None)
            if isinstance(spent, Usage):
                input_tokens += spent.input_tokens
                output_tokens += spent.output_tokens
            failures[meal.meal_id] = str(exc)
            progress(f"{label}: failed, {exc}")
            continue

        input_tokens += usage.input_tokens
        output_tokens += usage.output_tokens
        score = score_meal(meal, [(item.name, item.estimated_grams) for item in items])
        scores.append(score)
        progress(
            f"{label}: estimated {score.predicted_total_grams:.0f} g, "
            f"weighed {score.truth_total_grams:.0f} g ({score.total_error_pct:+.0f}%)"
        )

    summary = summarise(
        model,
        scores,
        failures=failures,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=llm_log.cost_usd(model, Usage(input_tokens, output_tokens)),
    )
    return summary, scores


def compare_models(
    claude: ClaudeClient,
    meals: list[WeighedMeal],
    models: list[str],
    input_mode: str,
    progress: Progress = print,
) -> tuple[list[ModelSummary], dict]:
    """Evaluate each model and return the summaries plus a JSON-ready record of every meal."""
    summaries: list[ModelSummary] = []
    record: dict = {"input": input_mode, "meals": len(meals), "models": []}
    for model in models:
        summary, scores = evaluate_model(claude, model, meals, input_mode, progress)
        summaries.append(summary)
        record["models"].append(
            {
                "summary": dataclasses.asdict(summary),
                "meals": [
                    {**dataclasses.asdict(score), "total_error_pct": score.total_error_pct}
                    for score in scores
                ],
            }
        )
    return summaries, record


def _percent_text(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.0f}%" if signed else f"{value:.0f}%"


def _dollar_text(value: Decimal | None, places: int) -> str:
    return "unknown" if value is None else f"${value:.{places}f}"


def render_table(summaries: list[ModelSummary]) -> str:
    """A plain-text comparison of the models, one row per figure."""
    def cells(render: Callable[[ModelSummary], str]) -> list[str]:
        return [render(summary) for summary in summaries]

    rows: list[tuple[str, list[str]]] = [
        ("Meals scored", cells(lambda s: str(s.meals_scored))),
        ("Meals failed", cells(lambda s: str(s.meals_failed))),
        (
            "Total weight error, median",
            cells(lambda s: _percent_text(s.median_abs_total_error_pct)),
        ),
        (
            "Total weight error, mean",
            cells(lambda s: _percent_text(s.mean_abs_total_error_pct)),
        ),
        (
            "Bias (+ = estimates too much)",
            cells(lambda s: _percent_text(s.mean_total_error_pct, signed=True)),
        ),
        (
            f"Meals within {CLOSE_ENOUGH_PCT:.0f}% of weighed total",
            cells(lambda s: _percent_text(s.share_within_close_pct)),
        ),
        (
            "Item weight error, median",
            cells(lambda s: _percent_text(s.median_abs_item_error_pct)),
        ),
        ("Items matched", cells(lambda s: str(s.items_matched))),
        ("Items missed", cells(lambda s: str(s.items_missed))),
        ("Items reported but not weighed", cells(lambda s: str(s.items_extra))),
        ("Tokens in / out", cells(lambda s: f"{s.input_tokens} / {s.output_tokens}")),
        ("Cost of this run", cells(lambda s: _dollar_text(s.cost_usd, 4))),
        ("Cost per meal", cells(lambda s: _dollar_text(s.cost_per_meal_usd, 5))),
    ]
    header = ("", [s.model for s in summaries])
    label_width = max(len(label) for label, _ in rows)
    widths = [
        max(len(cells[column]) for _, cells in [header, *rows]) for column in range(len(summaries))
    ]
    lines = []
    for label, cells in [header, *rows]:
        padded = "  ".join(cell.rjust(width) for cell, width in zip(cells, widths, strict=True))
        lines.append(f"{label.ljust(label_width)}  {padded}")
    return "\n".join(lines)


def _json_default(value: object) -> str:
    if isinstance(value, Decimal | Path):
        return str(value)
    raise TypeError(f"Cannot serialise {type(value).__name__}")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.score_recognition",
        description="Score the food recogniser against meals you weighed.",
    )
    parser.add_argument("truth", type=Path, help="CSV of weighed meals, e.g. eval/truth.csv")
    parser.add_argument(
        "--models",
        nargs="+",
        metavar="MODEL",
        help="models to compare (default: RECOGNISER_MODEL and REVIEW_MODEL from .env)",
    )
    parser.add_argument(
        "--input",
        choices=INPUT_MODES,
        default="photo",
        dest="input_mode",
        help="what to send for each meal (default: photo, or the description if there is none)",
    )
    parser.add_argument("--out", type=Path, help="where to write the detailed JSON results")
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    claude_factory: Callable[[str], ClaudeClient] | None = None,
) -> int:
    """Run the comparison. Returns a process exit code."""
    args = parse_args(argv)

    try:
        meals = load_weighed_meals(args.truth)
    except TruthFileError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    try:
        settings = get_settings()
    except ValidationError:
        print(
            "Error: settings are incomplete. Fill in .env as described in README.md.",
            file=sys.stderr,
        )
        return 2
    if settings.anthropic_api_key is None:
        print("Error: set ANTHROPIC_API_KEY in .env to run this script.", file=sys.stderr)
        return 2

    models = args.models or list(dict.fromkeys([settings.recogniser_model, settings.review_model]))
    print(
        f"{len(meals)} meal(s) x {len(models)} model(s) = up to {len(meals) * len(models)} "
        f"Claude API call(s), input: {args.input_mode}\n"
    )

    with httpx.Client() as http:
        if claude_factory is not None:
            claude = claude_factory(settings.anthropic_api_key)
        else:
            claude = ClaudeClient(http, api_key=settings.anthropic_api_key)
        summaries, record = compare_models(claude, meals, models, args.input_mode)

    print("\n" + render_table(summaries))

    out_path = args.out or args.truth.with_name(f"results-{datetime.now():%Y%m%d-%H%M%S}.json")
    try:
        out_path.write_text(json.dumps(record, indent=2, default=_json_default), encoding="utf-8")
    except OSError as exc:
        print(f"\nWarning: could not write {out_path}: {exc.strerror}", file=sys.stderr)
        return 1
    print(f"\nPer-meal details, including unmatched item names: {out_path}")

    # Non-zero when nothing could be scored, so a broken run is not mistaken for a result.
    return 0 if any(summary.meals_scored for summary in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
