# Recognition accuracy test

This folder holds your own test of the food recogniser: about 30 meals whose
items you weighed on a kitchen scale. The script compares the models' gram
estimates with your weights, so you can pick the cheaper model if it is close
enough.

Everything here except this file and `truth.example.csv` is git-ignored. Your
photos, weights and results stay on your machine.

## 1. Collect the meals

For each meal:

1. Weigh every item as you serve it, in grams.
2. Take the photo the way you would in the app: the whole plate, from above or
   at an angle, in normal light.
3. Save the photo in `eval/photos/`, resized to about 1024 px on the long side.
   JPEG, PNG or WebP, at most 5 MB.

Aim for the meals you really eat, including home-cooked dishes, mixed plates
and at least a few drinks and snacks. A test made only of easy meals will
flatter the model.

## 2. Write `truth.csv`

Copy `truth.example.csv` to `truth.csv` and replace its rows. One row per item:

| Column | Meaning |
| --- | --- |
| `meal_id` | Any name for the meal. Rows with the same `meal_id` form one meal. |
| `photo` | Path of the photo, relative to this folder. Fill it on one row per meal. |
| `description` | What you would type for this meal, such as "dal with rice". Optional if there is a photo. |
| `item` | A plain name for the item, such as "white rice". |
| `grams` | The weight you measured. |

Name items plainly, the way you would say them. The script matches the model's
item names to yours by their words, so "white rice" matches "rice, white,
cooked", but "dal" does not match "lentil soup".

## 3. Run it

From `backend/`, with the virtual environment active and `ANTHROPIC_API_KEY` set
in `.env`:

```
python -m scripts.score_recognition eval/truth.csv
```

By default this compares `RECOGNISER_MODEL` and `REVIEW_MODEL` from `.env` and
sends each meal's photo. Options:

| Option | Effect |
| --- | --- |
| `--models A B` | Compare these models instead. |
| `--input text` | Send the description instead of the photo. |
| `--input both` | Send the photo and the description together. |
| `--out file.json` | Where to write the detailed results. |

Each meal is one API call per model, so 30 meals on two models is 60 calls.
The script prints the token count and cost when it finishes.

## 4. Read the results

| Figure | What it tells you |
| --- | --- |
| Total weight error, median | The typical error in a meal's total weight. This is the main figure: it does not depend on matching item names. |
| Bias | Whether the model tends to estimate too much (+) or too little (-). |
| Meals within 20% | How often the total was close enough to be useful as a first draft. |
| Item weight error | The typical error per matched item. |
| Items missed | Items you weighed that the model did not report, or named too differently to match. |
| Items reported but not weighed | Items the model reported that you did not list. |

Open the JSON results file to see every meal, including the unmatched names.
Check those by eye before blaming the model: a missed item is sometimes only a
naming difference.

The test measures weight estimates, not calories. Calories come from the food
database once you confirm an item, so the weight is the part the model
controls.
