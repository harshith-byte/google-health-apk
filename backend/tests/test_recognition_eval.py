"""Scoring the recogniser against weighed meals: file loading, matching and statistics."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.services.recognition_eval import (
    MealScore,
    TruthFileError,
    WeighedItem,
    WeighedMeal,
    load_weighed_meals,
    name_similarity,
    score_meal,
    summarise,
)


def write_csv(folder: Path, text: str, name: str = "truth.csv") -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def meal(*items: tuple[str, float], meal_id: str = "m1") -> WeighedMeal:
    return WeighedMeal(
        meal_id=meal_id,
        photo=None,
        description="a meal",
        items=[WeighedItem(name, grams) for name, grams in items],
    )


# --- loading the CSV -------------------------------------------------------------


def test_load_groups_rows_into_meals(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path,
        "meal_id,photo,description,item,grams\n"
        "breakfast,photos/b.jpg,oats with milk,oat flakes,60\n"
        "breakfast,,,milk,200\n"
        "snack,,2 boiled eggs,boiled egg,100\n",
    )

    meals = load_weighed_meals(path)

    assert [m.meal_id for m in meals] == ["breakfast", "snack"]
    breakfast, snack = meals
    assert breakfast.photo == (tmp_path / "photos" / "b.jpg").resolve()
    assert breakfast.description == "oats with milk"
    assert breakfast.items == [WeighedItem("oat flakes", 60.0), WeighedItem("milk", 200.0)]
    assert breakfast.total_grams == 260.0
    assert snack.photo is None
    assert snack.description == "2 boiled eggs"


def test_load_tolerates_spreadsheet_quirks(tmp_path: Path) -> None:
    """A byte-order mark, padded cells, decimal commas, blank lines and extra columns."""
    path = tmp_path / "truth.csv"
    path.write_bytes(
        "﻿meal_id , photo, description ,item, grams ,notes\r\n"
        ' lunch ,, dal with rice , dal ,"250,5",home made\r\n'
        ",,,,,\r\n"
        "lunch,,,white rice, 180 ,\r\n".encode()
    )

    meals = load_weighed_meals(path)

    assert len(meals) == 1
    assert meals[0].meal_id == "lunch"
    assert meals[0].items == [WeighedItem("dal", 250.5), WeighedItem("white rice", 180.0)]


def test_photo_and_description_may_sit_on_any_row_of_the_meal(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path,
        "meal_id,photo,description,item,grams\n"
        "m,,,rice,100\n"
        "m,p.jpg,rice and dal,dal,200\n",
    )
    loaded = load_weighed_meals(path)[0]
    assert loaded.photo == (tmp_path / "p.jpg").resolve()
    assert loaded.description == "rice and dal"


def test_columns_for_photo_and_description_are_optional_when_unused(tmp_path: Path) -> None:
    path = write_csv(tmp_path, "meal_id,description,item,grams\nm,an egg,egg,50\n")
    assert load_weighed_meals(path)[0].photo is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "missing column"),
        ("meal_id,item\nm,egg\n", "missing column(s): grams"),
        ("meal_id,photo,description,item,grams\n", "contains no meals"),
        ("meal_id,photo,description,item,grams\n,,an egg,egg,50\n", "line 2: meal_id is empty"),
        ("meal_id,photo,description,item,grams\nm,,an egg,,50\n", "line 2: item is empty"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,\n", "line 2: grams is not a number"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,lots\n", "grams is not a number"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,0\n", "grams must be above zero"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,-5\n", "grams must be above zero"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,nan\n", "grams must be above zero"),
        ("meal_id,photo,description,item,grams\nm,,an egg,egg,inf\n", "grams must be above zero"),
        (
            "meal_id,photo,description,item,grams\nm,,ok,egg,50\nn,,ok,rice,x\n",
            "line 3: grams is not a number",
        ),
        ("meal_id,photo,description,item,grams\nm,,,egg,50\n", "neither a photo nor a description"),
        (
            "meal_id,photo,description,item,grams\nm,a.jpg,,egg,50\nm,b.jpg,,rice,80\n",
            "line 3: meal m names two different photos",
        ),
    ],
)
def test_load_reports_what_is_wrong_and_where(tmp_path: Path, text: str, expected: str) -> None:
    path = write_csv(tmp_path, text)
    with pytest.raises(TruthFileError) as error:
        load_weighed_meals(path)
    assert expected in str(error.value)
    assert "truth.csv" in str(error.value)


def test_load_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(TruthFileError, match="Cannot read"):
        load_weighed_meals(tmp_path / "nowhere.csv")


def test_load_reports_a_file_that_is_not_text(tmp_path: Path) -> None:
    path = tmp_path / "truth.csv"
    path.write_bytes(b"\xff\xfe\x00\x01binary\x80\x81")
    with pytest.raises(TruthFileError, match="not a readable UTF-8 CSV"):
        load_weighed_meals(path)


def test_the_example_file_in_the_repo_loads() -> None:
    example = Path(__file__).parent.parent / "eval" / "truth.example.csv"
    meals = load_weighed_meals(example)
    assert [m.meal_id for m in meals] == ["breakfast-01", "lunch-01", "snack-01"]
    assert meals[0].total_grams == 370.0


# --- name similarity ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("rice", "rice"),
        ("boiled egg", "boiled eggs"),
        ("white rice", "Rice, white, cooked"),
        ("rice", "white rice, cooked"),
        ("Oat flakes", "oat flakes (rolled)"),
        ("milk", "Milk 1.5%"),
        ("banana", "bananas"),
    ],
)
def test_names_for_the_same_food_match(first: str, second: str) -> None:
    assert name_similarity(first, second) >= 0.5
    assert name_similarity(second, first) == name_similarity(first, second)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("dal", "lentil soup"),
        ("rice", "chicken curry"),
        ("milk", "banana"),
        ("egg", "bread"),
        ("", "rice"),
        ("???", "rice"),
    ],
)
def test_names_for_different_foods_do_not_match(first: str, second: str) -> None:
    assert name_similarity(first, second) < 0.5


# --- scoring one meal ----------------------------------------------------------------


def test_score_meal_with_a_perfect_answer() -> None:
    score = score_meal(meal(("rice", 180), ("dal", 250)), [("dal", 250), ("rice", 180)])
    assert score.truth_total_grams == 430
    assert score.predicted_total_grams == 430
    assert score.total_error_pct == 0
    assert [(p.truth_name, p.predicted_name, p.error_pct) for p in score.pairs] == [
        ("rice", "rice", 0),
        ("dal", "dal", 0),
    ]
    assert score.missed == []
    assert score.extra == []


def test_score_meal_reports_signed_errors() -> None:
    score = score_meal(
        meal(("white rice", 200), ("dal", 250)),
        [("rice, white, cooked", 150), ("dal", 300)],
    )
    # 450 g estimated against 450 g weighed: item errors cancel in the total.
    assert score.total_error_pct == 0
    assert [round(pair.error_pct) for pair in score.pairs] == [-25, 20]


def test_score_meal_lists_missed_and_extra_items() -> None:
    score = score_meal(
        meal(("rice", 200), ("dal", 250), ("yoghurt", 100)),
        [("rice", 220), ("lentil soup", 240), ("pickle", 15)],
    )
    assert [pair.truth_name for pair in score.pairs] == ["rice"]
    assert score.missed == ["dal", "yoghurt"]
    assert score.extra == ["lentil soup", "pickle"]
    # The total still counts everything the model reported.
    assert score.predicted_total_grams == 475
    assert score.total_error_pct == pytest.approx((475 - 550) / 550 * 100)


def test_score_meal_when_the_model_reports_nothing() -> None:
    score = score_meal(meal(("rice", 200)), [])
    assert score.predicted_total_grams == 0
    assert score.total_error_pct == -100
    assert score.pairs == []
    assert score.missed == ["rice"]


def test_each_item_is_matched_at_most_once_and_the_best_match_wins() -> None:
    score = score_meal(
        meal(("rice", 200), ("fried rice", 300)),
        [("fried rice", 280), ("rice", 190)],
    )
    assert [(p.truth_name, p.predicted_name) for p in score.pairs] == [
        ("rice", "rice"),
        ("fried rice", "fried rice"),
    ]


def test_two_weighed_items_cannot_share_one_reported_item() -> None:
    score = score_meal(meal(("boiled egg", 50), ("fried egg", 60)), [("egg", 110)])
    assert len(score.pairs) == 1
    assert len(score.missed) == 1
    assert score.extra == []


def test_duplicate_item_names_are_paired_one_to_one() -> None:
    score = score_meal(meal(("roti", 40), ("roti", 45)), [("roti", 50), ("roti", 50)])
    assert len(score.pairs) == 2
    assert score.missed == []
    assert score.extra == []


# --- summary ---------------------------------------------------------------------


def scored(meal_id: str, truth: float, predicted: float) -> MealScore:
    return score_meal(meal(("rice", truth), meal_id=meal_id), [("rice", predicted)])


def test_summarise_computes_the_headline_figures() -> None:
    scores = [
        scored("a", 100, 110),  # +10%
        scored("b", 100, 70),  # -30%
        scored("c", 200, 200),  # 0%
        scored("d", 100, 150),  # +50%
    ]

    summary = summarise(
        "some-model",
        scores,
        failures={"e": "The Claude API is overloaded"},
        input_tokens=10_000,
        output_tokens=2_000,
        cost_usd=Decimal("0.002000"),
    )

    assert summary.model == "some-model"
    assert summary.meals_scored == 4
    assert summary.meals_failed == 1
    assert summary.failures == {"e": "The Claude API is overloaded"}
    # Absolute errors 10, 30, 0, 50: median 20, mean 22.5.
    assert summary.median_abs_total_error_pct == pytest.approx(20)
    assert summary.mean_abs_total_error_pct == pytest.approx(22.5)
    # Signed errors +10, -30, 0, +50: the model overestimates by 7.5% on average.
    assert summary.mean_total_error_pct == pytest.approx(7.5)
    # 10% and 0% are within 20%; 30% and 50% are not.
    assert summary.share_within_close_pct == pytest.approx(50)
    assert summary.median_abs_item_error_pct == pytest.approx(20)
    assert (summary.items_matched, summary.items_missed, summary.items_extra) == (4, 0, 0)
    # Five calls were made, including the failed one.
    assert summary.cost_per_meal_usd == Decimal("0.000400")


def test_an_error_of_exactly_twenty_percent_counts_as_close() -> None:
    summary = summarise(
        "m",
        [scored("a", 100, 120), scored("b", 100, 79)],
        failures={},
        input_tokens=0,
        output_tokens=0,
        cost_usd=None,
    )
    assert summary.share_within_close_pct == pytest.approx(50)


def test_summarise_counts_missed_and_extra_items() -> None:
    score = score_meal(meal(("rice", 200), ("dal", 250)), [("rice", 200), ("pickle", 10)])
    summary = summarise(
        "m", [score], failures={}, input_tokens=0, output_tokens=0, cost_usd=Decimal("0")
    )
    assert (summary.items_matched, summary.items_missed, summary.items_extra) == (1, 1, 1)


def test_summarise_with_no_matched_items_has_no_item_error() -> None:
    score = score_meal(meal(("dal", 250)), [("lentil soup", 240)])
    summary = summarise("m", [score], failures={}, input_tokens=0, output_tokens=0, cost_usd=None)
    assert summary.median_abs_item_error_pct is None
    assert summary.median_abs_total_error_pct == pytest.approx(4.0)


def test_summarise_when_every_meal_failed() -> None:
    summary = summarise(
        "m",
        [],
        failures={"a": "x", "b": "y"},
        input_tokens=900,
        output_tokens=15,
        cost_usd=Decimal("0.000100"),
    )
    assert summary.meals_scored == 0
    assert summary.meals_failed == 2
    assert summary.median_abs_total_error_pct is None
    assert summary.share_within_close_pct is None
    assert summary.cost_per_meal_usd == Decimal("0.000050")


def test_summarise_with_nothing_at_all() -> None:
    summary = summarise("m", [], failures={}, input_tokens=0, output_tokens=0, cost_usd=None)
    assert summary.meals_scored == 0
    assert summary.cost_usd is None
    assert summary.cost_per_meal_usd is None


def test_unknown_price_stays_unknown() -> None:
    summary = summarise(
        "m", [scored("a", 100, 100)], failures={}, input_tokens=5, output_tokens=5, cost_usd=None
    )
    assert summary.cost_usd is None
    assert summary.cost_per_meal_usd is None
