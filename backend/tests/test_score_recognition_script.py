"""The accuracy script, run end to end with the Claude API faked."""

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.clients.claude import ClaudeClient
from app.config import Settings
from app.services.recognition_eval import WeighedItem, WeighedMeal
from scripts import score_recognition
from scripts.score_recognition import (
    MealInputError,
    build_input,
    compare_models,
    main,
    render_table,
)
from tests.fakes import (
    JPEG_BYTES,
    claude_error,
    claude_text_response,
    claude_tool_response,
    http_client,
    recognised,
)

Handler = Callable[[httpx.Request], httpx.Response]
HAIKU = ["claude-haiku-5-5"]


def silent(line: str) -> None:
    """A progress callback that prints nothing."""

TRUTH = (
    "meal_id,photo,description,item,grams\n"
    "breakfast,photos/breakfast.jpg,oats with milk,oat flakes,60\n"
    "breakfast,,,milk,200\n"
    "snack,,2 boiled eggs,boiled egg,100\n"
)


@pytest.fixture
def eval_dir(tmp_path: Path) -> Path:
    """A folder laid out like backend/eval/, with one photo meal and one text meal."""
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "breakfast.jpg").write_bytes(JPEG_BYTES)
    (tmp_path / "truth.csv").write_text(TRUTH, encoding="utf-8")
    return tmp_path


def fake_claude(handler: Handler) -> tuple[ClaudeClient, list[dict]]:
    """A Claude client answered by handler, plus the request bodies it received."""
    bodies: list[dict] = []

    def recording(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return handler(request)

    return ClaudeClient(http_client(recording), api_key="not-a-real-key"), bodies


def answer_by_meal(request: httpx.Request) -> httpx.Response:
    """Breakfast (sent as a photo) and the snack (sent as text) get different answers."""
    content = json.loads(request.content)["messages"][0]["content"]
    if content[0]["type"] == "image":
        items = [recognised("oat flakes", 66), recognised("milk", 220)]
    else:
        items = [recognised("boiled eggs", 90)]
    return httpx.Response(
        200, json=claude_tool_response(*items, input_tokens=2000, output_tokens=500)
    )


def reject_the_key(request: httpx.Request) -> httpx.Response:
    return httpx.Response(401, json=claude_error("authentication_error"))


def photo_meal(tmp_path: Path, **overrides: object) -> WeighedMeal:
    photo = tmp_path / "meal.jpg"
    photo.write_bytes(JPEG_BYTES)
    values: dict = {
        "meal_id": "m",
        "photo": photo,
        "description": "dal with rice",
        "items": [WeighedItem("dal", 250)],
    }
    values.update(overrides)
    return WeighedMeal(**values)


def use_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> None:
    values: dict = {
        "database_url": "postgresql+psycopg://unused/unused",
        "app_token": "a" * 32,
        "anthropic_api_key": "not-a-real-key",
        "recogniser_model": "claude-haiku-5-5",
        "review_model": "claude-sonnet-5-5",
    }
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    monkeypatch.setattr(score_recognition, "get_settings", lambda: settings)


# --- choosing what to send -----------------------------------------------------------


def test_photo_mode_sends_the_photo_alone(tmp_path: Path) -> None:
    image, text = build_input(photo_meal(tmp_path), "photo")
    assert image is not None
    assert image.media_type == "image/jpeg"
    assert image.data == JPEG_BYTES
    # The description would give the answer away, so it is held back.
    assert text is None


def test_photo_mode_falls_back_to_the_description_when_there_is_no_photo(tmp_path: Path) -> None:
    image, text = build_input(photo_meal(tmp_path, photo=None), "photo")
    assert image is None
    assert text == "dal with rice"


def test_text_mode_sends_the_description_alone(tmp_path: Path) -> None:
    image, text = build_input(photo_meal(tmp_path), "text")
    assert image is None
    assert text == "dal with rice"


def test_both_mode_sends_photo_and_description(tmp_path: Path) -> None:
    image, text = build_input(photo_meal(tmp_path), "both")
    assert image is not None
    assert text == "dal with rice"


def test_both_mode_works_with_only_one_of_them(tmp_path: Path) -> None:
    assert build_input(photo_meal(tmp_path, description=None), "both")[1] is None
    assert build_input(photo_meal(tmp_path, photo=None), "both")[0] is None


def test_text_mode_without_a_description_is_an_input_error(tmp_path: Path) -> None:
    with pytest.raises(MealInputError, match="no description"):
        build_input(photo_meal(tmp_path, description=None), "text")


def test_a_missing_photo_file_is_an_input_error(tmp_path: Path) -> None:
    meal = photo_meal(tmp_path, photo=tmp_path / "not-there.jpg")
    with pytest.raises(MealInputError, match="cannot read photo not-there.jpg"):
        build_input(meal, "photo")


def test_a_photo_that_is_not_an_image_is_an_input_error(tmp_path: Path) -> None:
    fake = tmp_path / "notes.jpg"
    fake.write_text("not an image")
    with pytest.raises(MealInputError, match="notes.jpg: The photo must be a JPEG"):
        build_input(photo_meal(tmp_path, photo=fake), "photo")


# --- compare_models() ---------------------------------------------------------------------------


def test_run_scores_every_meal_for_every_model(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, bodies = fake_claude(answer_by_meal)
    lines: list[str] = []

    summaries, record = compare_models(
        claude, meals, ["claude-haiku-5-5", "claude-sonnet-5-5"], "photo", progress=lines.append
    )

    # Two meals on two models: four calls, each with the right model name.
    assert [body["model"] for body in bodies] == ["claude-haiku-5-5"] * 2 + [
        "claude-sonnet-5-5"
    ] * 2
    haiku, sonnet = summaries
    assert haiku.model == "claude-haiku-5-5"
    assert haiku.meals_scored == 2
    assert haiku.meals_failed == 0
    # Breakfast: 286 g against 260 g weighed, +10%. Snack: 90 g against 100 g, -10%.
    assert haiku.median_abs_total_error_pct == pytest.approx(10)
    assert haiku.mean_total_error_pct == pytest.approx(0)
    assert haiku.share_within_close_pct == pytest.approx(100)
    assert (haiku.items_matched, haiku.items_missed, haiku.items_extra) == (3, 0, 0)
    assert (haiku.input_tokens, haiku.output_tokens) == (4000, 1000)
    # The same tokens cost twenty times as much on the larger model.
    assert haiku.cost_usd == Decimal("0.000900")
    assert sonnet.cost_usd == Decimal("0.018000")
    assert haiku.cost_per_meal_usd == Decimal("0.000450")

    assert record["input"] == "photo"
    assert record["meals"] == 2
    breakfast = record["models"][0]["meals"][0]
    assert breakfast["meal_id"] == "breakfast"
    assert breakfast["predicted_total_grams"] == 286
    assert breakfast["total_error_pct"] == pytest.approx(10)
    assert len(lines) == 4
    assert "breakfast: estimated 286 g, weighed 260 g (+10%)" in lines[0]


def test_run_keeps_going_when_one_meal_fails(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    answers = iter(
        [
            httpx.Response(529, json=claude_error("overloaded_error")),
            httpx.Response(200, json=claude_tool_response(recognised("boiled egg", 100))),
        ]
    )
    claude, _ = fake_claude(lambda request: next(answers))
    lines: list[str] = []

    summaries, record = compare_models(claude, meals, HAIKU, "photo", progress=lines.append)

    summary = summaries[0]
    assert summary.meals_scored == 1
    assert summary.meals_failed == 1
    assert summary.failures == {"breakfast": "The Claude API is overloaded"}
    assert "breakfast: failed, The Claude API is overloaded" in lines[0]
    assert record["models"][0]["summary"]["failures"] == {
        "breakfast": "The Claude API is overloaded"
    }


def test_tokens_spent_on_an_unusable_answer_are_still_counted(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, _ = fake_claude(lambda request: httpx.Response(200, json=claude_text_response()))

    summaries, _ = compare_models(claude, meals, HAIKU, "photo", progress=silent)

    summary = summaries[0]
    assert summary.meals_scored == 0
    assert summary.meals_failed == 2
    # Each unusable answer cost 900 tokens in and 15 out.
    assert (summary.input_tokens, summary.output_tokens) == (1800, 30)


def test_a_meal_with_an_unreadable_photo_is_skipped_without_calling_the_model(
    eval_dir: Path,
) -> None:
    (eval_dir / "photos" / "breakfast.jpg").unlink()
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, bodies = fake_claude(answer_by_meal)

    summaries, _ = compare_models(claude, meals, HAIKU, "photo", progress=silent)

    assert len(bodies) == 1  # only the snack was sent
    assert summaries[0].meals_scored == 1
    assert "cannot read photo breakfast.jpg" in summaries[0].failures["breakfast"]


def test_the_model_reporting_no_items_is_scored_not_failed(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, _ = fake_claude(lambda request: httpx.Response(200, json=claude_tool_response()))

    summaries, _ = compare_models(claude, meals, HAIKU, "photo", progress=silent)

    summary = summaries[0]
    assert summary.meals_scored == 2
    assert summary.median_abs_total_error_pct == pytest.approx(100)
    assert summary.items_missed == 3


# --- the table -----------------------------------------------------------------------


def test_render_table_lines_up_one_column_per_model(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, _ = fake_claude(answer_by_meal)
    summaries, _ = compare_models(
        claude, meals, ["claude-haiku-5-5", "some-future-model"], "photo", progress=lambda x: None
    )

    table = render_table(summaries)
    lines = table.splitlines()

    assert "claude-haiku-5-5" in lines[0]
    assert "some-future-model" in lines[0]
    assert len({len(line) for line in lines}) == 1  # every row is the same width
    rows = {line[:34].strip(): line[34:].split() for line in lines[1:]}
    assert rows["Total weight error, median"] == ["10%", "10%"]
    assert rows["Bias (+ = estimates too much)"] == ["+0%", "+0%"]
    assert rows["Meals within 20% of weighed total"] == ["100%", "100%"]
    # A model with no known price shows "unknown", never a made-up zero.
    assert rows["Cost of this run"] == ["$0.0009", "unknown"]
    assert rows["Cost per meal"] == ["$0.00045", "unknown"]


def test_render_table_shows_a_dash_when_nothing_was_scored(eval_dir: Path) -> None:
    meals = score_recognition.load_weighed_meals(eval_dir / "truth.csv")
    claude, _ = fake_claude(reject_the_key)
    summaries, _ = compare_models(claude, meals, HAIKU, "photo", progress=silent)

    table = render_table(summaries)

    assert "Total weight error, median" in table
    row = next(line for line in table.splitlines() if line.startswith("Total weight error, median"))
    assert row.split()[-1] == "-"


# --- main() --------------------------------------------------------------------------


def test_main_runs_the_comparison_and_writes_the_results(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_settings(monkeypatch)
    claude, bodies = fake_claude(answer_by_meal)
    out = eval_dir / "results.json"

    code = main([str(eval_dir / "truth.csv"), "--out", str(out)], claude_factory=lambda key: claude)

    assert code == 0
    # No --models given: both configured models are compared.
    assert {body["model"] for body in bodies} == {"claude-haiku-5-5", "claude-sonnet-5-5"}
    printed = capsys.readouterr().out
    assert "2 meal(s) x 2 model(s) = up to 4 Claude API call(s), input: photo" in printed
    assert "Total weight error, median" in printed
    assert str(out) in printed

    record = json.loads(out.read_text(encoding="utf-8"))
    assert [m["summary"]["model"] for m in record["models"]] == [
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
    ]
    assert record["models"][0]["summary"]["cost_usd"] == "0.000900"
    # The API key is in neither the results nor the output.
    assert "not-a-real-key" not in out.read_text(encoding="utf-8")
    assert "not-a-real-key" not in printed


def test_main_uses_the_models_and_input_mode_given(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_settings(monkeypatch)
    claude, bodies = fake_claude(answer_by_meal)

    code = main(
        [str(eval_dir / "truth.csv"), "--models", "model-x", "--input", "text"],
        claude_factory=lambda key: claude,
    )

    assert code == 0
    assert [body["model"] for body in bodies] == ["model-x", "model-x"]
    # In text mode even the meal with a photo is sent as text.
    assert all(body["messages"][0]["content"][0]["type"] == "text" for body in bodies)


def test_main_compares_one_model_once_when_both_settings_name_it(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_settings(monkeypatch, review_model="claude-haiku-5-5")
    claude, bodies = fake_claude(answer_by_meal)
    main([str(eval_dir / "truth.csv")], claude_factory=lambda key: claude)
    assert len(bodies) == 2


def test_main_writes_results_next_to_the_truth_file_by_default(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_settings(monkeypatch)
    claude, _ = fake_claude(answer_by_meal)
    main([str(eval_dir / "truth.csv"), "--models", "m"], claude_factory=lambda key: claude)
    assert len(list(eval_dir.glob("results-*.json"))) == 1


def test_main_stops_before_any_call_when_the_truth_file_is_bad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_settings(monkeypatch)
    claude, bodies = fake_claude(answer_by_meal)
    bad = tmp_path / "truth.csv"
    bad.write_text("meal_id,photo,description,item,grams\nm,,an egg,egg,lots\n")

    code = main([str(bad)], claude_factory=lambda key: claude)

    assert code == 2
    assert bodies == []
    assert "line 2: grams is not a number" in capsys.readouterr().err


def test_main_stops_when_there_is_no_api_key(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_settings(monkeypatch, anthropic_api_key="<your-anthropic-key>")
    claude, bodies = fake_claude(answer_by_meal)

    code = main([str(eval_dir / "truth.csv")], claude_factory=lambda key: claude)

    assert code == 2
    assert bodies == []
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_main_reports_failure_when_no_meal_could_be_scored(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_settings(monkeypatch)
    claude, _ = fake_claude(reject_the_key)

    code = main([str(eval_dir / "truth.csv"), "--models", "m"], claude_factory=lambda key: claude)

    assert code == 1
    assert "failed, The Claude API rejected the API key" in capsys.readouterr().out


def test_main_reports_when_the_results_cannot_be_written(
    eval_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_settings(monkeypatch)
    claude, _ = fake_claude(answer_by_meal)
    unwritable = eval_dir / "no-such-folder" / "results.json"

    code = main(
        [str(eval_dir / "truth.csv"), "--models", "m", "--out", str(unwritable)],
        claude_factory=lambda key: claude,
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "could not write" in captured.err
    # The table was still printed, so the paid-for run is not lost.
    assert "Total weight error, median" in captured.out


@pytest.mark.parametrize("argv", [[], ["truth.csv", "--input", "video"], ["truth.csv", "--models"]])
def test_main_rejects_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    assert exit_info.value.code == 2
