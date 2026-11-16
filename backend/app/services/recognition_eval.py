"""Scoring the food recogniser against meals whose items were weighed.

Pure functions: no network, no database. The script in scripts/ supplies the
model's answers and prints the results.

The headline number is the error in a meal's total weight, because it does not
depend on matching item names. Per-item figures rely on matching the model's
item names to yours, which is approximate; unmatched names are listed so you
can judge them yourself.
"""

import csv
import re
import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

REQUIRED_COLUMNS = ("meal_id", "item", "grams")
# Two item names are treated as the same food at or above this similarity.
NAME_MATCH_THRESHOLD = 0.5
# A meal counts as "close" when its total weight is within this many percent.
CLOSE_ENOUGH_PCT = 20.0


class TruthFileError(ValueError):
    """The file of weighed meals is missing something or has a bad value."""


@dataclass(frozen=True)
class WeighedItem:
    name: str
    grams: float


@dataclass(frozen=True)
class WeighedMeal:
    meal_id: str
    # Absolute path of the photo, or None for a meal described by text only.
    photo: Path | None
    description: str | None
    items: list[WeighedItem]

    @property
    def total_grams(self) -> float:
        return sum(item.grams for item in self.items)


@dataclass(frozen=True)
class ItemPair:
    truth_name: str
    predicted_name: str
    truth_grams: float
    predicted_grams: float

    @property
    def error_pct(self) -> float:
        """Signed error: positive when the model estimated too much."""
        return (self.predicted_grams - self.truth_grams) / self.truth_grams * 100


@dataclass(frozen=True)
class MealScore:
    meal_id: str
    truth_total_grams: float
    predicted_total_grams: float
    pairs: list[ItemPair]
    # Your items the model did not report, and items it reported that you did not list.
    missed: list[str]
    extra: list[str]

    @property
    def total_error_pct(self) -> float:
        """Signed error of the meal's total weight, in percent."""
        return (
            (self.predicted_total_grams - self.truth_total_grams) / self.truth_total_grams * 100
        )


@dataclass
class ModelSummary:
    model: str
    meals_scored: int = 0
    meals_failed: int = 0
    median_abs_total_error_pct: float | None = None
    mean_abs_total_error_pct: float | None = None
    # Mean signed error: positive means the model overestimates on average.
    mean_total_error_pct: float | None = None
    share_within_close_pct: float | None = None
    median_abs_item_error_pct: float | None = None
    items_matched: int = 0
    items_missed: int = 0
    items_extra: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    # None when the model's price is not known.
    cost_usd: Decimal | None = None
    cost_per_meal_usd: Decimal | None = None
    failures: dict[str, str] = field(default_factory=dict)


# --- reading the weighed meals -----------------------------------------------


def load_weighed_meals(csv_path: Path) -> list[WeighedMeal]:
    """Read the CSV of weighed meals: one row per item, grouped by meal_id.

    Columns: meal_id, photo, description, item, grams. photo and description
    need to be filled on only one row of each meal. A photo path is relative to
    the CSV file's folder.
    """
    try:
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            columns = [name.strip() for name in (reader.fieldnames or [])]
            missing = [name for name in REQUIRED_COLUMNS if name not in columns]
            if missing:
                raise TruthFileError(f"{csv_path.name}: missing column(s): {', '.join(missing)}")
            reader.fieldnames = columns
            rows = list(reader)
    except OSError as exc:
        raise TruthFileError(f"Cannot read {csv_path}: {exc.strerror or exc}") from exc
    except (UnicodeDecodeError, csv.Error) as exc:
        raise TruthFileError(f"{csv_path.name} is not a readable UTF-8 CSV file: {exc}") from exc

    items: dict[str, list[WeighedItem]] = {}
    photos: dict[str, Path] = {}
    descriptions: dict[str, str] = {}
    # Row 1 is the header, so data starts at line 2.
    for line, row in enumerate(rows, start=2):
        meal_id = (row.get("meal_id") or "").strip()
        name = (row.get("item") or "").strip()
        if not meal_id and not name and not (row.get("grams") or "").strip():
            continue  # blank line
        if not meal_id:
            raise TruthFileError(f"{csv_path.name} line {line}: meal_id is empty")
        if not name:
            raise TruthFileError(f"{csv_path.name} line {line}: item is empty")
        grams = _parse_grams(row.get("grams"), csv_path.name, line)
        items.setdefault(meal_id, []).append(WeighedItem(name=name, grams=grams))

        photo = (row.get("photo") or "").strip()
        if photo:
            photo_path = (csv_path.parent / photo).resolve()
            if photos.setdefault(meal_id, photo_path) != photo_path:
                raise TruthFileError(
                    f"{csv_path.name} line {line}: meal {meal_id} names two different photos"
                )
        description = (row.get("description") or "").strip()
        if description:
            descriptions.setdefault(meal_id, description)

    if not items:
        raise TruthFileError(f"{csv_path.name} contains no meals")

    meals = []
    for meal_id, meal_items in items.items():
        if meal_id not in photos and meal_id not in descriptions:
            raise TruthFileError(
                f"{csv_path.name}: meal {meal_id} has neither a photo nor a description"
            )
        meals.append(
            WeighedMeal(
                meal_id=meal_id,
                photo=photos.get(meal_id),
                description=descriptions.get(meal_id),
                items=meal_items,
            )
        )
    return meals


def _parse_grams(value: str | None, file_name: str, line: int) -> float:
    text = (value or "").strip().replace(",", ".")
    try:
        grams = float(text)
    except ValueError:
        raise TruthFileError(f"{file_name} line {line}: grams is not a number: {value!r}") from None
    if not grams > 0 or grams == float("inf"):
        raise TruthFileError(f"{file_name} line {line}: grams must be above zero: {value!r}")
    return grams


# --- matching and scoring ----------------------------------------------------


def _tokens(name: str) -> set[str]:
    """Lower-case words of a name, with a plural "s" removed ("eggs" matches "egg")."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    return {word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words}


def _similarity_parts(first: str, second: str) -> tuple[float, float]:
    """(word containment, character similarity) of two names, each from 0 to 1."""
    first_tokens, second_tokens = _tokens(first), _tokens(second)
    if not first_tokens or not second_tokens:
        return 0.0, 0.0
    shared = len(first_tokens & second_tokens)
    containment = shared / min(len(first_tokens), len(second_tokens))
    characters = SequenceMatcher(
        None, " ".join(sorted(first_tokens)), " ".join(sorted(second_tokens))
    ).ratio()
    return containment, characters


def name_similarity(first: str, second: str) -> float:
    """How alike two food names are, from 0 to 1.

    1.0 when every word of the shorter name appears in the longer one ("rice"
    and "white rice, cooked"); otherwise the larger of word overlap and
    character similarity.
    """
    return max(_similarity_parts(first, second))


def score_meal(meal: WeighedMeal, predicted: list[tuple[str, float]]) -> MealScore:
    """Compare the model's (name, grams) items with the weighed items of one meal."""
    candidates = []
    for truth_index, truth in enumerate(meal.items):
        for predicted_index, (name, _) in enumerate(predicted):
            containment, characters = _similarity_parts(truth.name, name)
            candidates.append(
                (max(containment, characters), characters, truth_index, predicted_index)
            )
    # Best-scoring pairs first. Character similarity breaks ties, so "rice"
    # pairs with "rice" before it pairs with "fried rice".
    candidates.sort(key=lambda c: (-c[0], -c[1], c[2], c[3]))

    used_truth: set[int] = set()
    used_predicted: set[int] = set()
    pairs: list[ItemPair] = []
    # Each item is used at most once.
    for similarity, _, truth_index, predicted_index in candidates:
        if similarity < NAME_MATCH_THRESHOLD:
            break
        if truth_index in used_truth or predicted_index in used_predicted:
            continue
        used_truth.add(truth_index)
        used_predicted.add(predicted_index)
        truth = meal.items[truth_index]
        name, grams = predicted[predicted_index]
        pairs.append(
            ItemPair(
                truth_name=truth.name,
                predicted_name=name,
                truth_grams=truth.grams,
                predicted_grams=grams,
            )
        )
    truth_order = [item.name for item in meal.items]
    pairs.sort(key=lambda pair: truth_order.index(pair.truth_name))
    return MealScore(
        meal_id=meal.meal_id,
        truth_total_grams=meal.total_grams,
        predicted_total_grams=sum(grams for _, grams in predicted),
        pairs=pairs,
        missed=[item.name for index, item in enumerate(meal.items) if index not in used_truth],
        extra=[name for index, (name, _) in enumerate(predicted) if index not in used_predicted],
    )


def summarise(
    model: str,
    scores: list[MealScore],
    *,
    failures: dict[str, str],
    input_tokens: int,
    output_tokens: int,
    cost_usd: Decimal | None,
) -> ModelSummary:
    """Roll the per-meal scores of one model up into the figures to compare."""
    summary = ModelSummary(
        model=model,
        meals_scored=len(scores),
        meals_failed=len(failures),
        failures=dict(failures),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )
    calls = len(scores) + len(failures)
    if cost_usd is not None and calls:
        summary.cost_per_meal_usd = (cost_usd / calls).quantize(Decimal("0.000001"))
    if not scores:
        return summary

    total_errors = [score.total_error_pct for score in scores]
    abs_total_errors = [abs(error) for error in total_errors]
    summary.median_abs_total_error_pct = statistics.median(abs_total_errors)
    summary.mean_abs_total_error_pct = statistics.fmean(abs_total_errors)
    summary.mean_total_error_pct = statistics.fmean(total_errors)
    close = sum(1 for error in abs_total_errors if error <= CLOSE_ENOUGH_PCT)
    summary.share_within_close_pct = close / len(scores) * 100

    item_errors = [abs(pair.error_pct) for score in scores for pair in score.pairs]
    if item_errors:
        summary.median_abs_item_error_pct = statistics.median(item_errors)
    summary.items_matched = len(item_errors)
    summary.items_missed = sum(len(score.missed) for score in scores)
    summary.items_extra = sum(len(score.extra) for score in scores)
    return summary
